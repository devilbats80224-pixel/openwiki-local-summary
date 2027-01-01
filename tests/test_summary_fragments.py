import json
from contextlib import nullcontext
import unittest
from unittest.mock import patch

import test_summary


class TestSummaryFragments(unittest.TestCase):
    def setUp(self):
        test_summary.TestLocalPipeline.setUp(self)
    def prepare(self):
        self.first = "## 第一段\n舊項目維持唯讀，沒有新權限。\n"
        self.second = "## 第二段\n新項目已完成整體的模擬檢查。\n"
        self.parts = [self.first, self.second]
        self.text = "".join(self.parts)
        self.item = dict(self.note, sha256=self.gen["h"](self.text.encode()))
        self.draft = self.state / "fragment-progress"
        self.draft.mkdir()
        def fact(chunk):
            return [{"summary": "這段有一項已驗證狀態。", "evidence":chunk.splitlines()[1]}]
        self.fact = fact
        self.assertIn("collect_verified_fragments", self.gen, "INTERRUPTION_MUST_PRESERVE_VALIDATED_PROGRESS")
        self.resume = self.gen["collect_verified_fragments"]

    def check_partial(self):
        g = self.resume.__globals__
        def compute(chunk, trace):
            if chunk == self.second:
                raise KeyboardInterrupt
            return self.fact(chunk)
        with patch.dict(g, {"summarize_chunk": compute}):
            with self.assertRaises(KeyboardInterrupt):
                self.resume(self.draft, self.slug, self.item, self.text, {})
        self.assertEqual(self.pub["canonical_ready"]({self.slug:self.item}),{})

    def test_resume_keeps_verified_fragment_after_interrupt(self):
        self.prepare()
        self.check_partial()
        with patch.dict(self.resume.__globals__, {"summarize_chunk": lambda chunk, tr: (
            self.assertEqual(chunk, self.second) or self.fact(chunk)
        )}):
            self.assertEqual(self.resume(self.draft, self.slug, self.item, self.text, {}),
                             self.fact(self.first)+self.fact(self.second))

    def test_cache_rejects_wrong_recipe_source_and_cross_fragment_evidence(self):
        self.prepare()
        for reason in ("recipe", "source_sha", "evidence"):
            with self.subTest(reason=reason):
                self.check_partial()
                file = self.draft / (self.slug+".json")
                d = json.loads(file.read_bytes())
                if reason == "evidence":
                    d["fragments"][0]["items"] = self.fact(self.second)
                else:
                    d[reason] = "f"*64
                file.write_text(json.dumps(d))
                calls=[]
                def compute(chunk, trace):
                    calls.append(chunk)
                    return self.fact(chunk)
                with patch.dict(self.resume.__globals__, {"summarize_chunk": compute}):
                    self.resume(self.draft, self.slug, self.item, self.text, {})
                self.assertEqual(calls, self.parts, reason)
                file.unlink()


    def test_bounded_main_never_marks_partial_note_ready(self):
        self.prepare()
        (self.src/self.item["path"]).write_text(self.text)
        (self.mirror/self.item["source"]).write_text(self.text)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:self.item}))
        calls=[]
        def compute(chunk, trace):
            calls.append(chunk)
            return self.fact(chunk)
        main=self.gen["main"]
        with patch.dict(main.__globals__, {"model":nullcontext, "summarize_chunk":compute}):
            with patch("sys.argv", ["generate.py", "--max-new-chunks", "1"]):
                main()
                self.assertEqual(calls, [self.first])
                self.assertEqual(self.pub["canonical_ready"]({self.slug:self.item}),{})
                main()
                self.assertEqual(calls, self.parts)
        self.assertEqual(set(self.pub["canonical_ready"]({self.slug:self.item})), {self.slug})
        self.assertEqual((self.src/self.item["path"]).read_text(), self.text)


    def test_restart_after_final_fragment_before_ready_write_reuses_both_fragments(self):
        self.prepare()
        (self.src/self.item["path"]).write_text(self.text)
        (self.mirror/self.item["source"]).write_text(self.text)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:self.item}))
        main = self.gen["main"]
        actual_write = main.__globals__["write_json"]
        calls = []
        def compute(chunk, trace):
            calls.append(chunk)
            return self.fact(chunk)
        def stop_before_ready(path, value):
            if path.parent.name == "ready" and path.name == self.slug+".json":
                raise KeyboardInterrupt
            return actual_write(path, value)
        with patch.dict(main.__globals__, {"model":nullcontext, "summarize_chunk":compute, "write_json":stop_before_ready}):
            with patch("sys.argv", ["generate.py"]):
                with self.assertRaises(KeyboardInterrupt):
                    main()
        self.assertEqual(calls, self.parts)
        cached = json.loads((self.draft/(self.slug+".json")).read_bytes())
        self.assertEqual(len(cached["fragments"]), 2)
        self.assertEqual(self.pub["canonical_ready"]({self.slug:self.item}), {})
        def fail_if_recomputed(*args):
            self.fail("Already verified fragments must not be regenerated after a ready-write interruption")
        with patch.dict(main.__globals__, {"model":fail_if_recomputed, "summarize_chunk":fail_if_recomputed}):
            with patch("sys.argv", ["generate.py", "--max-new-chunks", "1"]):
                main()
        self.assertEqual(set(self.pub["canonical_ready"]({self.slug:self.item})), {self.slug})
        self.assertEqual((self.src/self.item["path"]).read_text(), self.text)

    def test_guarded_fallback_stops_before_second_request_and_no_text_in_stage_trace(self):
        self.prepare()
        g=self.gen["summarize_chunk"].__globals__
        attempts=[]
        gates=[]
        def probe():
            return 1 if len(gates)==0 else 2, 0
        class Guard:
            def run(self, phase, action):
                gates.append(phase)
                if probe()[0]==2 and len(gates)>1:
                    raise RuntimeError("PAUSED_BY_PRESSURE")
                return action()
        def infer(chunk, mode):
            attempts.append(mode)
            return []
        with patch.dict(g, {"infer":infer,"ACTIVE_GATE":Guard()}):
            with self.assertRaisesRegex(RuntimeError,"PAUSED_BY_PRESSURE"):
                self.gen["summarize_chunk"](self.first,{"calls":0})
        self.assertEqual(attempts,[0])
        self.assertEqual(gates,["first_inference","id_fallback"])

    def test_guard_can_batch_two_fragments_with_one_start_in_existing_main(self):
        self.prepare()
        (self.src/self.item["path"]).write_text(self.text)
        (self.mirror/self.item["source"]).write_text(self.text)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:self.item}))
        main=self.gen["main"]
        started=[]
        checks=[]
        from contextlib import contextmanager
        @contextmanager
        def model():
            started.append(1)
            yield
        class Guard:
            def __init__(self, **kwargs):pass
            def run(self, phase, action):
                checks.append(phase)
                return action()
            def check(self, phase):
                checks.append(phase)
            def details(self):return {}
        def compute(chunk, trace):
            return self.fact(chunk)
        with patch.dict(main.__globals__, {"model":model,"summarize_chunk":compute,"LocalSessionGuard":Guard}):
            with patch("sys.argv", ["generate.py","--guard-local-session","--max-new-chunks","2"]):
                main()
        self.assertEqual(started,[1])
        self.assertEqual(checks.count("chunk"),2)
        self.assertEqual(set(self.pub["canonical_ready"]({self.slug:self.item})),{self.slug})

    def test_guard_watchdog_stops_only_its_callback_on_pressure(self):
        import signal
        import threading
        Guard=self.gen["LocalSessionGuard"]
        state=[(1,100)]
        guard=Guard(seconds=120,probe=lambda:state[0])
        guard.check("server_ready")
        seen=[]
        released=threading.Event()
        def owned(sig):
            seen.append(sig)
            released.set()
        with guard.watch(owned):
            guard.last_stage="first_inference"
            state[0]=(2,100)
            self.assertTrue(released.wait(3))
            with self.assertRaisesRegex(self.gen["LocalSessionPaused"],"memory_pressure"):
                guard.check("first_inference")
        self.assertEqual(seen,[signal.SIGTERM])
        trace=guard.details()
        self.assertEqual(trace["resource_pause"],"memory_pressure")
        self.assertEqual(trace["stages"][0]["phase"],"first_inference")

    def test_guard_deadline_prevents_future_request_and_emits_only_stage(self):
        Guard=self.gen["LocalSessionGuard"]
        fake_time=[0.]
        guard=Guard(seconds=15,probe=lambda:(1,0),now=lambda:fake_time[0])
        never=[]
        self.assertEqual(guard.run("first_inference",lambda:1),1)
        fake_time[0]=15.
        with self.assertRaisesRegex(self.gen["LocalSessionPaused"],"wallclock"):
            guard.run("id_fallback",lambda:never.append(1))
        self.assertEqual(never,[])
        self.assertEqual(guard.details()["stages"][-1],{
            "phase":"id_fallback","event":"paused","reason":"wallclock","elapsed_ms":15000})

    def test_previous_sealed_fragment_recipe_is_reused(self):
        self.prepare()
        recipe=self.gen["h"]((
            "f322d96e26729937f8ae4e835ae5221f2e7fde764bea40c75bf6008f002e0e46"
            +self.gen["MODEL"]+self.gen["PIN"]).encode())
        path=self.draft/(self.slug+".json")
        path.write_text(json.dumps(dict(recipe=recipe,source_sha=self.item["sha256"],
            slug=self.slug,source_path=self.item["path"],fragments=[
                dict(hash=self.gen["h"](self.first.encode()),items=self.fact(self.first))])))
        chunks=[]
        def compute(chunk, trace):
            chunks.append(chunk);return self.fact(chunk)
        items=self.resume(self.draft,self.slug,self.item,self.text,{},max_new=1,compute=compute)
        self.assertEqual(chunks,[self.second])
        self.assertEqual(items,self.fact(self.first)+self.fact(self.second))

    def test_exact_pending_selection_never_reads_held_unrelated_source_or_changes_its_retry(self):
        self.prepare()
        (self.src/self.item["path"]).write_text(self.text)
        (self.mirror/self.item["source"]).write_text(self.text)
        other_slug="abcdef1234567890";other=dict(path="missing-held.md",title="其他待核對",source=f"sources/{other_slug}.md",sha256="0"*64)
        entries={other_slug:other,self.slug:self.item}
        (self.mirror/"sources/index.json").write_text(json.dumps(entries))
        retry={other_slug:{"source_sha":"0"*64,"held_at":12,"reason":"CONTEXT_BUDGET"}}
        (self.state/"summary-retry.json").write_text(json.dumps(retry))
        main=self.gen["main"];seen=[]
        def compute(chunk,trace):seen.append(chunk);return self.fact(chunk)
        cli=["generate.py","--max-notes","1","--max-new-chunks","4","--guard-local-session","--note-slug",self.slug,"--note-source-sha",self.item["sha256"]]
        with patch.dict(main.__globals__,{"model":nullcontext,"summarize_chunk":compute,"host_pressure":lambda:(1,0)}):
            with patch("sys.argv",cli):main()
            self.assertEqual(seen,self.parts)
            status=json.loads((self.state/"generation-status.json").read_bytes())
            self.assertEqual(status["pending_before"],1);self.assertEqual(status["updated"],1);self.assertTrue(status["selected_scope"]);self.assertEqual(status["sources"],2)
            self.assertEqual(json.loads((self.state/"summary-retry.json").read_bytes()),retry)
            with patch("sys.argv",cli[:-1]+["f"*64]),self.assertRaisesRegex(ValueError,"OPENWIKI_SUMMARY_SELECTION_STALE"):main()
            self.assertEqual(seen,self.parts)
        self.assertEqual(set(self.pub["canonical_ready"]({self.slug:self.item})),{self.slug})
        self.assertFalse((self.state/"ready"/(other_slug+".json")).exists())
