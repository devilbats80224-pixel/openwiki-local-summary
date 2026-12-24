import errno
import json
import socket
import unittest
from unittest.mock import Mock,patch
from urllib.error import URLError

import test_summary_fragments


class TestSummaryBindPreflight(unittest.TestCase):
    def setUp(self):
        test_summary_fragments.TestSummaryFragments.setUp(self)

    def guard(self):
        return self.gen["LocalSessionGuard"](seconds=15,probe=lambda:(1,0))

    def test_native_transient_loopback_busy_releases_without_model_or_reuse(self):
        gate=self.guard()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            listener.listen()
            port=listener.getsockname()[1]
            pauses=[]
            def release(delay):
                pauses.append(delay)
                listener.close()
            self.gen["wait_for_loopback_bind"](port,gate,sleep=release)
        self.assertEqual(len(pauses),1)
        self.assertTrue(any(e["phase"]=="model_bind" and e["event"]=="busy" and
                            e["errno"]==errno.EADDRINUSE for e in gate.details()["stages"]))
        self.assertIsNone(gate.details()["resource_pause"])

    def test_busy_foreign_listener_is_never_closed_or_used(self):
        gate=self.guard()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            listener.listen()
            port=listener.getsockname()[1]
            with self.assertRaisesRegex(self.gen["LocalSessionPaused"],"local_port_busy"):
                self.gen["wait_for_loopback_bind"](port,gate,sleep=lambda _:None)
            self.assertEqual(listener.getsockname()[1],port)
            listener.setblocking(False)
            with self.assertRaises(BlockingIOError):
                listener.accept()  # no client connected during preflight
            listener.settimeout(.5)
            with socket.create_connection(("127.0.0.1",port),timeout=.5):
                accepted,_=listener.accept()
                accepted.close()
        detail=gate.details()
        self.assertEqual(detail["resource_pause"],"local_port_busy")
        self.assertEqual(detail["stages"][-1]["phase"],"model_bind")
        self.assertEqual(detail["stages"][-1]["event"],"paused")

    def test_non_eaddrinuse_never_retries_and_only_typed_errno_logged(self):
        gate=self.guard()
        failure=OSError(errno.EACCES,"synthetic path must not appear")
        class Binder:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def bind(self,addr):raise failure
        with patch.object(socket,"socket",return_value=Binder()) as sockets:
            with self.assertRaises(OSError) as why:
                self.gen["wait_for_loopback_bind"](12345,gate,sleep=lambda _:self.fail("unexpected wait"))
        self.assertIs(why.exception,failure)
        self.assertEqual(sockets.call_count,1)
        failures=[e for e in gate.details()["stages"] if e["phase"]=="model_bind" and e["event"]=="failure"]
        self.assertEqual(failures[0]["errno"],errno.EACCES)
        self.assertNotIn("synthetic path",json.dumps(gate.details()))

    def synthetic_manifest(self):
        modeldir=self.root/"model"
        manifest=modeldir/"manifests/registry.ollama.ai/library/qwen3/1.7b"
        manifest.parent.mkdir(parents=True)
        (modeldir/"blobs").mkdir()
        digest="sha256:"+"a"*64
        (modeldir/"blobs"/digest.replace(":","-")).write_bytes(b"synthetic")
        manifest.write_text(json.dumps({"layers":[{"digest":digest}],"config":{"digest":digest}}))
        return self.gen["h"](manifest.read_bytes())

    def test_actual_model_startup_manifest_spawn_and_readiness_diagnostics(self):
        model=self.gen["model"]
        g=model.__wrapped__.__globals__
        gate=self.guard()
        with patch.dict(g,{"ACTIVE_GATE":gate}):
            with self.assertRaises(FileNotFoundError):
                with model():self.fail("missing manifest admitted")
        self.assertTrue(any(e["phase"]=="model_manifest" and e["event"]=="failure" and e["errno"]==errno.ENOENT
                            for e in gate.details()["stages"]))
        self.assertNotIn(str(self.root),json.dumps(gate.details()))
        pin=self.synthetic_manifest()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1",0))
            port=probe.getsockname()[1]
        probes=[]
        gate=self.gen["LocalSessionGuard"](seconds=15,probe=lambda:(probes.append(1) or 1,0))
        original_wait=self.gen["wait_for_loopback_bind"]
        after_bind=[]
        def waited(p,g):
            original_wait(p,g)
            after_bind.append(len(probes))
        def denied_spawn(*args,**kw):
            self.assertEqual(after_bind,[len(probes)],"no resource probe between exact bind and spawn")
            self.assertTrue((self.state/"model-home").is_dir())
            raise OSError(errno.EIO,"private synthetic path")
        with patch.dict(g,{"ACTIVE_GATE":gate,"PIN":pin,"PORT":port,"wait_for_loopback_bind":waited}):
            with patch("subprocess.Popen",side_effect=denied_spawn) as spawn:
                with self.assertRaises(OSError):
                    with model():self.fail("failed spawn admitted")
            spawn.assert_called_once()
        self.assertTrue(any(e["phase"]=="model_spawn" and e["event"]=="failure" and e["errno"]==errno.EIO
                            for e in gate.details()["stages"]))
        self.assertNotIn("private synthetic path",json.dumps(gate.details()))
        gate=self.guard()
        proc=Mock();proc.poll.return_value=1
        local=Mock();local.open.side_effect=URLError(ConnectionRefusedError(errno.ECONNREFUSED,"private response"))
        with patch.dict(g,{"ACTIVE_GATE":gate,"PIN":pin,"PORT":port,"LOCAL":local}):
            with patch("subprocess.Popen",return_value=proc):
                with self.assertRaisesRegex(ValueError,"OPENWIKI_SUMMARY_LOCAL_ENGINE_EXIT") as why:
                    with model():self.fail("failed readiness admitted")
        self.assertEqual(self.gen["safe_failure_code"](why.exception),"OPENWIKI_SUMMARY_LOCAL_ENGINE_EXIT")
        self.assertTrue(any(e["phase"]=="model_readiness" and e["event"]=="pending" and e["errno"]==errno.ECONNREFUSED
                            for e in gate.details()["stages"]))
        self.assertTrue(any(e["phase"]=="model_readiness" and e["event"]=="failure" for e in gate.details()["stages"]))
        self.assertNotIn("private response",json.dumps(gate.details()))
        proc.wait.assert_called_once()

    def test_guard_wallclock_and_pressure_prevent_retry(self):
        for reason in ("wallclock","memory_pressure"):
            with self.subTest(reason=reason),socket.socket() as listener:
                listener.bind(("127.0.0.1",0));listener.listen()
                clock=[0.];pressure=[1]
                gate=self.gen["LocalSessionGuard"](seconds=.3 if reason=="wallclock" else 15,
                                                    probe=lambda:(pressure[0],0),now=lambda:clock[0])
                def sleep(delay):
                    clock[0]+=delay
                    if reason=="memory_pressure":pressure[0]=2
                with self.assertRaisesRegex(self.gen["LocalSessionPaused"],reason):
                    self.gen["wait_for_loopback_bind"](listener.getsockname()[1],gate,sleep=sleep)
                busy=[e for e in gate.details()["stages"] if e["event"]=="busy"]
                self.assertEqual(len(busy),1)

    def test_real_busy_preflight_pauses_existing_main_without_held_note_or_lost_prefix(self):
        test_summary_fragments.TestSummaryFragments.prepare(self)
        (self.src/self.item["path"]).write_text(self.text)
        (self.mirror/self.item["source"]).write_text(self.text)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:self.item}))
        main=self.gen["main"]
        g=main.__globals__
        real_wait=self.gen["wait_for_loopback_bind"]
        base_guard=self.gen["LocalSessionGuard"]
        pin=self.synthetic_manifest()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0));listener.listen()
            port=listener.getsockname()[1]
            with patch.dict(g,{"PORT":port,"PIN":pin,
                               "wait_for_loopback_bind":lambda p,gate:real_wait(p,gate,sleep=lambda _:None),
                               "LocalSessionGuard":lambda **kw:base_guard(probe=lambda:(1,0),**kw),
                               "summarize_chunk":lambda *args:self.fail("model inference should not run")}):
                self.resume(self.draft,self.slug,self.item,self.text,{},max_new=1,compute=lambda chunk,trace:self.fact(chunk))
                fragment=self.draft/(self.slug+".json")
                prefix=fragment.read_bytes()
                with patch("subprocess.Popen",side_effect=AssertionError("model process must not start")) as spawn:
                    with patch("sys.argv",["generate.py","--guard-local-session","--max-new-chunks","2"]):
                        main()
                spawn.assert_not_called()
        status=json.loads((self.state/"generation-status.json").read_bytes())
        self.assertEqual((status["calls"],status["updated"],status["failed"]),(0,0,0))
        self.assertEqual(status["fragments_reused"],1)
        self.assertEqual(status["resource_pause"],"local_port_busy")
        self.assertEqual(fragment.read_bytes(),prefix)
        self.assertFalse((self.state/"summary-retry.json").exists())

if __name__=="__main__":
    unittest.main()
