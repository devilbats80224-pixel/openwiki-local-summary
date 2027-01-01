"""Synthetic-only verification of full prompt context budgeting."""
import hashlib
import io
from contextlib import redirect_stdout,redirect_stderr
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_summary


class TestAdaptiveContext(unittest.TestCase):
    def setUp(self):
        test_summary.TestLocalPipeline.setUp(self)
        self.globals = self.gen["infer"].__globals__
        self.sample = "合成測試保留逐字來源。\nSynthetic example, no personal notes."
        self.gate = self.gen["LocalSessionGuard"](seconds=120, probe=lambda:(1,0))
        self.gate.adaptive_context = True
        self.gate.context_proof = SimpleNamespace(current=lambda: True)
        self.sent = []
        fixture = self
        class Local:
            def open(self, req, timeout):
                fixture.sent.append(json.loads(req.data))
                return io.StringIO(json.dumps({"model":"qwen3:1.7b","done":True,
                    "message":{"content":"{\"items\":[]}"}}))
        self.local = Local()

    def call(self, chunk, mode=0):
        with patch.dict(self.globals, {"LOCAL":self.local,"ACTIVE_GATE":self.gate}):
            return self.gen["infer"](chunk, mode)

    def test_exact_existing_synthetic_prompt_budgets(self):
        self.assertEqual(self.call(self.sample,0), [])
        self.assertEqual(self.call(self.sample,1), [])
        self.assertEqual([x["options"]["num_ctx"] for x in self.sent],[2048,2048])
        self.assertEqual([x["options"]["num_predict"] for x in self.sent],[430,430])
        self.assertEqual([x["options"].get("num_batch") for x in self.sent],[128,128])
        plan=self.gen["adaptive_context_plan"]
        for request, length, digest in zip(self.sent,(592,515),(
            "18d414ada015ff4cd9f678b065edb60b87655d1b96aa63db28f85dc86c923fa4",
            "3759ee565cd72488a4cb67e9df88fb38453e021c4c1a3c417dcd8ed03343896f")):
            request["options"].pop("num_batch",None)
            request["options"]["num_ctx"]=4096
            rendered=self.gen["render_pinned_context_prompt"](request)
            self.assertEqual(len(rendered),length)
            self.assertEqual(hashlib.sha256(rendered).hexdigest(),digest)
            self.assertEqual(plan(request,self.gate.context_proof)["token_upper"],length+2)

    def test_multibyte_and_exact_budget_boundaries(self):
        self.call(self.sample)
        request=self.sent[0]
        request["options"].pop("num_batch",None)
        request["options"]["num_ctx"]=4096
        request["messages"][0]["content"]="s"
        request["messages"][1]["content"]=""
        plan=self.gen["adaptive_context_plan"]
        proof=self.gate.context_proof
        overhead=len(self.gen["render_pinned_context_prompt"](request))
        for limit,next_limit in ((1024,2048),(2048,4096),(4096,None)):
            size=limit-overhead-2-430-32
            self.assertGreater(size,0)
            request["messages"][1]["content"]="x"*size
            self.assertEqual(plan(request,proof)["context"],limit)
            request["messages"][1]["content"]+="x"
            self.assertEqual(plan(request,proof)["context"],next_limit)
        request["messages"][1]["content"]="中文🙂<|im_start|>\r\n"
        raw=self.gen["render_pinned_context_prompt"](request)
        self.assertIn(request["messages"][1]["content"].encode(),raw)
        self.assertEqual(plan(request,proof)["token_upper"],len(raw)+2)

    def test_unverified_identity_or_role_preserves_existing_context(self):
        self.gate.context_proof=None
        self.assertEqual(self.call(self.sample),[])
        self.assertEqual(self.sent[-1]["options"],{"num_ctx":4096,"num_predict":430,"temperature":0})
        self.gate.context_proof=SimpleNamespace(current=lambda:False)
        self.assertEqual(self.call(self.sample),[])
        self.assertNotIn("num_batch",self.sent[-1]["options"])
        request=self.sent[-1]
        proof=SimpleNamespace(current=lambda:False)
        self.assertEqual(self.gen["adaptive_context_plan"](request,proof)["context"],4096)
        request["messages"][1]["role"]="assistant"
        self.assertEqual(self.gen["adaptive_context_plan"](request,SimpleNamespace(current=lambda:True))["context"],4096)
        self.assertIsNone(self.gen["prove_adaptive_context_backend"]({"ollama":self.root/"absent","model_dir":self.root/"absent"}))

    def test_invalid_utf8_and_excess_context_fail_before_transport(self):
        for chunk in ("中"*2000,"invalid\ud800"):
            self.gate=self.gen["LocalSessionGuard"](seconds=120, probe=lambda:(1,0))
            self.gate.adaptive_context=True
            self.gate.context_proof=SimpleNamespace(current=lambda:True)
            self.sent.clear()
            with self.assertRaises(self.gen["LocalSessionPaused"]):
                self.call(chunk)
            self.assertEqual(self.gate.reason,"context_budget")
            self.assertEqual(self.sent,[])
            self.assertNotIn(chunk,json.dumps(self.gate.details(),ensure_ascii=False))

    def test_batch_changes_only_proven_runtime_capacity_not_source_or_evidence(self):
        for mode in (0,1):
            original,candidates=self.gen["summary_request"](self.sample,mode)
            self.call(self.sample,mode)
            actual=self.sent[-1]
            self.assertEqual(actual["options"]["num_batch"],128)
            self.assertIn(actual["options"]["num_ctx"],(1024,2048,4096))
            self.assertEqual(actual["options"]["num_predict"],430)
            without_capacity={**actual,"options":{**actual["options"]}}
            without_capacity["options"].pop("num_batch")
            without_capacity["options"]["num_ctx"]=4096
            self.assertEqual(without_capacity,original)
            # An unsupported prompt role is not a proven fit.
            original["messages"][1]["role"]="assistant"
            fresh=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
            fresh.adaptive_context=True;fresh.context_proof=self.gate.context_proof
            self.gen["apply_adaptive_context"](original,fresh)
            self.assertEqual(original["options"],{"num_ctx":4096,"num_predict":430,"temperature":0 if mode==0 else .1})
            self.assertEqual(candidates,self.gen["summary_request"](self.sample,mode)[1])

    def test_stable_context_refuses_larger_or_stale_before_transport(self):
        self.assertEqual(self.call(self.sample,1),[])
        self.assertEqual(self.sent[-1]["options"]["num_ctx"],1024)
        for change in ("larger","stale","unsupported"):
            gate=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
            gate.adaptive_context=True
            gate.context_proof=SimpleNamespace(current=lambda:True)
            self.gate=gate; self.sent.clear()
            self.call(self.sample,1)
            original=len(self.sent)
            if change=="stale":gate.context_proof=SimpleNamespace(current=lambda:False)
            with self.assertRaises(self.gen["LocalSessionPaused"]):
                if change=="unsupported":
                    request,_=self.gen["summary_request"](self.sample,1)
                    request["messages"][1]["role"]="assistant"
                    self.gen["apply_adaptive_context"](request,gate)
                elif change=="larger":self.call(self.sample,0)
                else:self.call(self.sample,1)
            self.assertEqual(len(self.sent),original)
            self.assertEqual(gate.reason,"context_budget")

    def test_preflight_locks_initial_capacity_before_model(self):
        request,_=self.gen["summary_request"](self.sample,1)
        original=json.loads(json.dumps(request))
        self.gen["apply_adaptive_context"](request,self.gate,preflight=True)
        self.assertEqual(request,original)
        self.call(self.sample,1)
        self.assertEqual(self.sent[-1]["options"]["num_ctx"],1024)
        with self.assertRaises(self.gen["LocalSessionPaused"]):
            self.call(self.sample,0)
        self.assertEqual(len(self.sent),1)

    def test_default_request_unchanged(self):
        self.gate.adaptive_context=False
        self.assertEqual(self.call(self.sample), [])
        self.assertEqual(self.sent[-1]["options"],{"num_ctx":4096,"num_predict":430,"temperature":0})


    def test_current_backend_file_witness_detects_changes(self):
        file=self.root/"synthetic-pinned.bin";file.write_bytes(b"synthetic")
        witness=self.gen["_context_pinned_file"](file,9,hashlib.sha256(b"synthetic").hexdigest())
        self.assertIsNotNone(witness)
        absent=self.root/"alternate-backend"
        proof=self.gen["AdaptiveContextProof"]((witness,),(absent,))
        self.assertTrue(proof.current())
        absent.mkdir();self.assertFalse(proof.current());absent.rmdir()
        file.write_bytes(b"changed!!");self.assertFalse(proof.current())
        self.assertIsNone(self.gen["_context_pinned_file"](file,9,hashlib.sha256(b"synthetic").hexdigest()))

    def test_overbudget_first_fragment_never_starts_server_or_ready(self):
        raw=("## 合成長段\n"+"中"*2000).encode()
        item=dict(self.note,sha256=hashlib.sha256(raw).hexdigest())
        (self.src/item["path"]).write_bytes(raw)
        (self.mirror/item["source"]).write_bytes(raw)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:item}))
        main=self.gen["main"]
        def no_model(*a,**kw):self.fail("overbudget must hold before server spawn")
        with patch.dict(main.__globals__,{"model":no_model,
                    "prove_adaptive_context_backend":lambda setting: self.gate.context_proof,
                    "host_pressure":lambda: (1,0)}):
            with patch("sys.argv",["generate.py","--guard-local-session","--max-new-chunks","1","--adaptive-context"]),redirect_stdout(io.StringIO()):
                main()
        status=json.loads((self.state/"generation-status.json").read_bytes())
        self.assertEqual(status["resource_pause"],"context_budget")
        self.assertEqual(status["failed"],0);self.assertEqual(status["calls"],0);self.assertEqual(status["pending_after"],1)
        self.assertFalse((self.state/"ready"/(self.slug+".json")).exists())
        self.assertFalse((self.state/"fragment-progress"/(self.slug+".json")).exists())
        self.assertFalse((self.state/"summary-retry.json").exists())

    def test_context_hold_preserves_existing_exact_prefix(self):
        first="## 合成一\n原始來源仍保持不變。\n"
        long="## 合成二\n"+"中"*2000
        text=first+long
        item=dict(self.note,sha256=hashlib.sha256(text.encode()).hexdigest())
        directory=self.state/"fragment-progress";directory.mkdir()
        resume=self.gen["collect_verified_fragments"]
        def compute(chunk,trace):
            if chunk==first:return [{"summary":"這段已完成測試。","evidence":"原始來源仍保持不變。"}]
            self.call(chunk)
            self.fail("overbudget may not complete")
        with self.assertRaises(self.gen["LocalSessionPaused"]):
            resume(directory,self.slug,item,text,{},compute=compute)
        saved=json.loads((directory/(self.slug+".json")).read_bytes())
        self.assertEqual(len(saved["fragments"]),1)
        self.assertEqual(saved["fragments"][0]["hash"],hashlib.sha256(first.encode()).hexdigest())
        self.assertEqual(self.sent,[])
        self.assertFalse((self.state/"ready"/(self.slug+".json")).exists())

    def test_larger_tier_pause_preserves_exact_prefix_and_order(self):
        first="## 合成一\n原始來源保持不變。\n"
        second="## 合成二\n"+"中"*280
        text=first+second
        item=dict(self.note,sha256=hashlib.sha256(text.encode()).hexdigest())
        directory=self.state/"fragment-progress";directory.mkdir()
        seen=[]
        def compute(chunk,trace):
            seen.append(chunk)
            request,_=self.gen["summary_request"](chunk,1)
            self.gen["apply_adaptive_context"](request,self.gate)
            self.assertEqual(request["options"]["num_ctx"],1024)
            return [{"summary":"合成測試已完成。","evidence":"原始來源保持不變。"}]
        with self.assertRaises(self.gen["LocalSessionPaused"]):
            self.gen["collect_verified_fragments"](directory,self.slug,item,text,{},compute=compute)
        saved=json.loads((directory/(self.slug+".json")).read_bytes())
        self.assertEqual(seen,[first,second])
        self.assertEqual(len(saved["fragments"]),1)
        self.assertEqual(saved["fragments"][0]["hash"],hashlib.sha256(first.encode()).hexdigest())
        self.assertFalse((self.state/"ready"/(self.slug+".json")).exists())

    def split_case(self,count):
        n,offset={2:(1200,0),3:(2100,-95),4:(2300,0)}[count]
        cut=n//2+offset
        return "甲"*cut+"\n"+"乙"*(n-cut)

    def test_bounded_split_exact_two_three_four_children_full_source(self):
        for count in (2,3,4):
            with self.subTest(count=count):
                self.gate=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
                self.gate.adaptive_context=True
                self.gate.context_proof=SimpleNamespace(current=lambda:True)
                chunk=self.split_case(count)
                plan=self.gen["adaptive_split_plan"](chunk,self.gate.context_proof)
                self.assertEqual(len(plan),count)
                self.assertEqual("".join(p for p,_ in plan),chunk)
                self.assertEqual(b"".join(p.encode() for p,_ in plan),chunk.encode())
                self.assertEqual(max(n for _,n in plan),4096)
                sent=[]
                def exact(piece,mode):
                    request,_=self.gen["summary_request"](piece,mode)
                    original=json.loads(json.dumps(request))
                    self.gen["apply_adaptive_context"](request,self.gate)
                    self.assertEqual(request["messages"],original["messages"])
                    self.assertEqual(request["format"],original["format"])
                    self.assertEqual(request["options"]["num_predict"],430)
                    self.assertEqual(request["options"]["num_ctx"],4096)
                    self.assertEqual(request["options"]["num_batch"],128)
                    sent.append(piece)
                    return [{"summary":"合成測試內容。","evidence":piece.strip()[:8]}]
                trace={"calls":0}
                with patch.dict(self.globals,{"infer":exact}):
                    result=self.gen["summarize_adaptive_split"](chunk,plan,trace,self.gate,current=lambda:True)
                self.assertEqual(sent,[p for p,_ in plan])
                self.assertEqual(len(result),len({p.strip()[:8] for p,_ in plan}))
                self.assertEqual(trace["calls"],count)
                self.assertTrue(self.gen["verified_fragment_items"](result,chunk))

    def test_split_failure_stale_and_conflicting_evidence_never_persist_parent(self):
        for failure in ("middle","stale","conflict","bad_plan"):
            with self.subTest(failure=failure):
                self.gate=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
                self.gate.adaptive_context=True
                self.gate.context_proof=SimpleNamespace(current=lambda:True)
                first="## 合成一\n原始來源保持不變。\n"
                chunk="## 合成二\n"+self.split_case(4)
                text=first+chunk
                item=dict(self.note,sha256=hashlib.sha256(text.encode()).hexdigest())
                directory=self.state/("fragments-"+failure);directory.mkdir()
                plan=self.gen["adaptive_split_plan"](chunk,self.gate.context_proof)
                self.assertEqual(len(plan),4)
                seen=[]
                def fake(piece,mode):
                    seen.append((piece,mode))
                    if failure=="middle" and piece==plan[1][0]:return []
                    rows=[{"summary":"合成測試內容。","evidence":piece.strip()[:8]}]
                    if failure=="conflict":rows.append(dict(rows[0],summary="不同且衝突的陳述。"))
                    return rows
                def current():return failure!="stale" or len(seen)<2
                def compute(piece,trace):
                    if piece==first:return [{"summary":"第一段已核對。","evidence":"原始來源保持不變。"}]
                    self.assertEqual(piece,chunk)
                    proposed=plan if failure!="bad_plan" else tuple(reversed(plan))
                    return self.gen["summarize_adaptive_split"](piece,proposed,trace,self.gate,current=current)
                with patch.dict(self.globals,{"infer":fake}),self.assertRaises(self.gen["LocalSessionPaused"]):
                    self.gen["collect_verified_fragments"](directory,self.slug,item,text,{"calls":0},compute=compute)
                saved=json.loads((directory/(self.slug+".json")).read_bytes())
                self.assertEqual(len(saved["fragments"]),1)
                self.assertEqual(saved["fragments"][0]["hash"],hashlib.sha256(first.encode()).hexdigest())
                self.assertFalse((self.state/"ready"/(self.slug+".json")).exists())
                self.assertEqual(self.gate.reason,"context_budget")
                if failure=="bad_plan":self.assertEqual(seen,[])
                if failure=="stale":self.assertEqual(len(seen),2)
                if failure=="conflict":self.assertEqual(len(seen),4)
                if failure=="middle":self.assertEqual(len(seen),3)

    def test_split_preflight_never_reserves_unverified_legacy_capacity(self):
        chunk=self.split_case(2)
        plan=self.gen["adaptive_split_plan"](chunk,self.gate.context_proof)
        calls=[]
        counting=SimpleNamespace(current=lambda:(calls.append(True) or True))
        self.assertEqual(self.gen["adaptive_split_plan"](chunk,counting),plan)
        replanning=len(calls)
        for change in ("selection","apply","after_apply"):
            with self.subTest(change=change):
                gate=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
                gate.adaptive_context=True
                budget=replanning+{"selection":0,"apply":1,"after_apply":2}[change]
                probes=[]
                gate.context_proof=SimpleNamespace(current=lambda:(probes.append(True) or len(probes)<=budget))
                with self.assertRaises(self.gen["LocalSessionPaused"]):
                    self.gen["prepare_adaptive_split"](chunk,plan,gate)
                self.assertEqual(gate.reason,"context_budget")
                self.assertGreater(len(probes),budget)

    def test_split_main_stale_preflight_refuses_model_start(self):
        chunk=self.split_case(2);raw=chunk.encode()
        item=dict(self.note,sha256=hashlib.sha256(raw).hexdigest())
        (self.src/item["path"]).write_bytes(raw)
        (self.mirror/item["source"]).write_bytes(raw)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:item}))
        count=[]
        self.assertIsNotNone(self.gen["adaptive_split_plan"](chunk,SimpleNamespace(current=lambda:(count.append(True) or True))))
        for selection_calls in (0,1,2):
            probes=[];budget=2*len(count)+selection_calls
            proof=SimpleNamespace(current=lambda:(probes.append(True) or len(probes)<=budget))
            def no_model():self.fail("stale split proof started model")
            with patch.dict(self.globals,{"model":no_model,
                    "prove_adaptive_context_backend":lambda setting:proof,
                    "host_pressure":lambda:(1,0)}):
                with patch("sys.argv",["generate.py","--guard-local-session","--max-new-chunks","1","--adaptive-context","--adaptive-split"]),redirect_stdout(io.StringIO()):
                    self.gen["main"]()
            result=json.loads((self.state/"generation-status.json").read_bytes())
            self.assertEqual(result["resource_pause"],"context_budget")
            self.assertEqual(result["calls"],0);self.assertEqual(result["failed"],0)
            self.assertFalse((self.state/"ready"/(self.slug+".json")).exists())
            self.assertFalse((self.state/"fragment-progress"/(self.slug+".json")).exists())

    def test_opt_in_split_main_preflight_before_start_and_atomic_original_parent(self):
        from contextlib import contextmanager
        raw=self.split_case(2).encode()
        item=dict(self.note,sha256=hashlib.sha256(raw).hexdigest())
        (self.src/item["path"]).write_bytes(raw)
        (self.mirror/item["source"]).write_bytes(raw)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:item}))
        events=[]
        @contextmanager
        def fake_model():
            gate=self.globals["ACTIVE_GATE"]
            self.assertEqual(gate.session_capacity,(4096,128))
            events.append("start")
            yield
            events.append("stop")
        def fake_infer(piece,mode):
            gate=self.globals["ACTIVE_GATE"]
            request,_=self.gen["summary_request"](piece,mode)
            self.gen["apply_adaptive_context"](request,gate)
            self.assertEqual(request["options"]["num_ctx"],4096)
            self.assertEqual(request["options"]["num_batch"],128)
            events.append("child")
            self.assertFalse((self.state/"fragment-progress"/(self.slug+".json")).exists())
            return [{"summary":"合成測試內容。","evidence":piece.strip()[:8]}]
        with patch.dict(self.globals,{"model":fake_model,"infer":fake_infer,
                "prove_adaptive_context_backend":lambda setting:self.gate.context_proof,
                "host_pressure":lambda:(1,0)}):
            with patch("sys.argv",["generate.py","--guard-local-session","--max-new-chunks","1","--adaptive-context","--adaptive-split"]),redirect_stdout(io.StringIO()):
                self.gen["main"]()
        self.assertEqual(events,["start","child","child","stop"])
        status=json.loads((self.state/"generation-status.json").read_bytes())
        self.assertEqual(status["updated"],1);self.assertEqual(status["calls"],2)
        self.assertEqual(status["failed"],0);self.assertEqual(status["pending_after"],0)
        self.assertEqual(status["fragments_checked"],1)
        saved=json.loads((self.state/"fragment-progress"/(self.slug+".json")).read_bytes())
        self.assertEqual(len(saved["fragments"]),1)
        self.assertEqual(saved["fragments"][0]["hash"],hashlib.sha256(raw).hexdigest())
        self.assertEqual(len(saved["fragments"][0]["items"]),2)
        ready=json.loads((self.state/"ready"/(self.slug+".json")).read_bytes())
        self.assertEqual(ready["source_sha"],item["sha256"])
        self.assertEqual((self.src/item["path"]).read_bytes(),raw)

    def test_split_requires_explicit_adaptive_and_guard(self):
        for args in (["generate.py","--adaptive-split"],["generate.py","--source-extractive","--adaptive-split"],
                     ["generate.py","--adaptive-split-2048"],["generate.py","--source-extractive","--adaptive-split-2048"],
                     ["generate.py","--guard-local-session","--max-new-chunks","1","--adaptive-context","--adaptive-split-2048"]):
            with patch("sys.argv",args),redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                self.gen["main"]()
        p=self.gate.context_proof
        self.assertIsNone(self.gen["adaptive_split_plan"](self.split_case(2),None))
        self.assertIsNone(self.gen["adaptive_split_plan"]("中"*5000,p))
        self.assertIsNone(self.gen["adaptive_split_plan"]("invalid\ud800",p))

    def test_strict_2048_split_two_and_four_children_and_refuse_oversize(self):
        for count,chunk in ((2,"甲"*300+"\n"+"乙"*300),(4,self.split_case(2))):
            gate=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
            gate.adaptive_context=True;gate.context_limit=2048
            gate.context_proof=SimpleNamespace(current=lambda:True)
            plan=self.gen["adaptive_split_plan"](chunk,gate.context_proof,limit=2048)
            self.assertEqual(len(plan),count)
            self.assertEqual("".join(p for p,_ in plan),chunk)
            self.assertEqual(max(n for _,n in plan),2048)
            sent=[]
            def fake(piece,mode):
                request,_=self.gen["summary_request"](piece,mode)
                before=json.loads(json.dumps(request))
                self.gen["apply_adaptive_context"](request,gate)
                self.assertEqual(request["messages"],before["messages"])
                self.assertEqual(request["format"],before["format"])
                self.assertEqual(request["options"],{"num_ctx":2048,"num_batch":128,"num_predict":430,"temperature":0 if mode==0 else .1})
                sent.append(piece)
                return [{"summary":"合成測試內容。","evidence":piece.strip()[:8]}]
            with patch.dict(self.globals,{"infer":fake}):
                results=self.gen["summarize_adaptive_split"](chunk,plan,{"calls":0},gate,current=lambda:True)
            self.assertEqual(sent,[p for p,_ in plan]);self.assertEqual(len(results),len({p.strip()[:8] for p,_ in plan}))
        self.assertIsNone(self.gen["adaptive_split_plan"](self.split_case(4),gate.context_proof,limit=2048))
        # Existing broader and default routes are not changed.
        self.assertEqual(len(self.gen["adaptive_split_plan"](self.split_case(4),gate.context_proof)),4)

    def test_strict_2048_denies_unknown_stale_larger_or_legacy_before_transport(self):
        for mode in ("unknown","stale","large","held4096","legacy"):
            gate=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
            gate.adaptive_context=True;gate.context_limit=2048
            gate.context_proof=None if mode=="unknown" else SimpleNamespace(current=lambda:mode!="stale")
            if mode=="held4096":gate.session_capacity=(4096,128)
            if mode=="legacy":gate.session_capacity=(2048,None)
            request,_=self.gen["summary_request"](self.split_case(2) if mode=="large" else self.sample,0)
            before=json.loads(json.dumps(request))
            with self.assertRaises(self.gen["LocalSessionPaused"]):
                self.gen["apply_adaptive_context"](request,gate)
            self.assertEqual(request,before)
            self.assertEqual(gate.reason,"context_budget")

    def test_strict_2048_both_modes_and_stable_capacity(self):
        gate=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
        gate.adaptive_context=True;gate.context_limit=2048
        gate.context_proof=SimpleNamespace(current=lambda:True)
        # Format-1 can exceed the cap even when full source mode fits.
        chunk="\n".join("item %03d"%i for i in range(100))
        plans=[self.gen["adaptive_context_plan"](self.gen["summary_request"](chunk,m)[0],gate.context_proof) for m in (0,1)]
        self.assertEqual([p["context"] for p in plans],[2048,4096])
        split=self.gen["prepare_strict_parent"](chunk,gate)
        self.assertEqual(len(split),2);self.assertEqual("".join(p for p,_ in split),chunk)
        for piece,_ in split:
            for mode in (0,1):
                request,_=self.gen["summary_request"](piece,mode)
                self.gen["apply_adaptive_context"](request,gate)
                self.assertEqual(request["options"]["num_ctx"],2048)
                self.assertEqual(request["options"]["num_batch"],128)
        self.assertIsNone(self.gen["prepare_strict_parent"](self.sample,gate))
        request,_=self.gen["summary_request"](self.sample,1)
        self.gen["apply_adaptive_context"](request,gate)
        self.assertEqual(request["options"]["num_ctx"],2048)
        gate.context_proof=SimpleNamespace(current=lambda:False)
        with self.assertRaises(self.gen["LocalSessionPaused"]):
            self.gen["prepare_strict_parent"](self.sample,gate)

    def test_strict_2048_main_atomic_original_parent(self):
        from contextlib import contextmanager
        raw=("甲"*300+"\n"+"乙"*300).encode()
        item=dict(self.note,sha256=hashlib.sha256(raw).hexdigest())
        (self.src/item["path"]).write_bytes(raw)
        (self.mirror/item["source"]).write_bytes(raw)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:item}))
        events=[]
        @contextmanager
        def fake_model():
            gate=self.globals["ACTIVE_GATE"]
            self.assertEqual(gate.session_capacity,(2048,128))
            events.append("start");yield;events.append("stop")
        def fake_infer(piece,mode):
            gate=self.globals["ACTIVE_GATE"];request,_=self.gen["summary_request"](piece,mode)
            self.gen["apply_adaptive_context"](request,gate)
            self.assertEqual(request["options"]["num_ctx"],2048)
            self.assertEqual(request["options"]["num_batch"],128)
            events.append("child")
            self.assertFalse((self.state/"fragment-progress"/(self.slug+".json")).exists())
            return [{"summary":"合成測試內容。","evidence":piece.strip()[:8]}]
        with patch.dict(self.globals,{"model":fake_model,"infer":fake_infer,"prove_adaptive_context_backend":lambda setting:self.gate.context_proof,"host_pressure":lambda:(1,0)}):
            with patch("sys.argv",["generate.py","--guard-local-session","--max-new-chunks","1","--adaptive-context","--adaptive-split","--adaptive-split-2048"]),redirect_stdout(io.StringIO()):
                self.gen["main"]()
        self.assertEqual(events,["start","child","child","stop"])
        status=json.loads((self.state/"generation-status.json").read_bytes())
        self.assertEqual((status["updated"],status["calls"],status["fragments_checked"]),(1,2,1))
        self.assertEqual(status["failed"],0);self.assertEqual(status["pending_after"],0)
        saved=json.loads((self.state/"fragment-progress"/(self.slug+".json")).read_bytes())
        self.assertEqual(len(saved["fragments"]),1);self.assertEqual(saved["fragments"][0]["hash"],item["sha256"])
        self.assertEqual((self.src/item["path"]).read_bytes(),raw)

    def test_strict_2048_no_partial_parent_on_conflicting_evidence_or_mid_failure(self):
        for mode in ("conflict","middle"):
            gate=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
            gate.adaptive_context=True;gate.context_limit=2048
            gate.context_proof=SimpleNamespace(current=lambda:True)
            first="## 第一段\n原始來源保持不變。\n"
            parent="## 第二段\n"+"甲"*600+"\n"+"乙"*600
            text=first+parent;item=dict(self.note,sha256=hashlib.sha256(text.encode()).hexdigest())
            directory=self.state/("cap-"+mode);directory.mkdir()
            plan=self.gen["adaptive_split_plan"](parent,gate.context_proof,limit=2048)
            self.assertEqual(len(plan),4);seen=[]
            def fake(piece,m):
                seen.append(piece)
                if mode=="middle" and piece==plan[1][0]:return []
                row={"summary":"合成測試內容。","evidence":piece.strip()[:8]}
                return [row,dict(row,summary="不同且衝突的陳述。")] if mode=="conflict" else [row]
            def compute(chunk,trace):
                if chunk==first:return [{"summary":"第一段已核對。","evidence":"原始來源保持不變。"}]
                self.assertEqual(chunk,parent)
                return self.gen["summarize_adaptive_split"](chunk,plan,trace,gate,current=lambda:True)
            with patch.dict(self.globals,{"infer":fake}),self.assertRaises(self.gen["LocalSessionPaused"]):
                self.gen["collect_verified_fragments"](directory,self.slug,item,text,{"calls":0},compute=compute)
            saved=json.loads((directory/(self.slug+".json")).read_bytes())
            self.assertEqual(len(saved["fragments"]),1)
            self.assertEqual(saved["fragments"][0]["hash"],hashlib.sha256(first.encode()).hexdigest())
            self.assertFalse((self.state/"ready"/(self.slug+".json")).exists())

    def test_actual_strict_model_spawn_environment_and_stale_reservation(self):
        modeldir=self.root/"model"
        manifest=modeldir/"manifests/registry.ollama.ai/library/qwen3/1.7b"
        manifest.parent.mkdir(parents=True);(modeldir/"blobs").mkdir()
        digest="sha256:"+"a"*64
        (modeldir/"blobs"/digest.replace(":","-")).write_bytes(b"synthetic")
        manifest.write_text(json.dumps({"layers":[{"digest":digest}],"config":{"digest":digest}}))
        pin=self.gen["h"](manifest.read_bytes())
        class Binder:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def bind(self,addr):pass
        for limit,capacity in ((None,None),(2048,(1024,128)),(2048,(2048,128))):
            gate=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
            gate.adaptive_context=limit is not None;gate.context_limit=limit;gate.session_capacity=capacity
            gate.context_proof=SimpleNamespace(current=lambda:True)
            def captured(*args,**kw):
                expected="4096" if capacity is None else str(capacity[0])
                self.assertEqual(kw["env"]["OLLAMA_CONTEXT_LENGTH"],expected)
                self.assertEqual(kw["env"]["OLLAMA_NUM_PARALLEL"],"1")
                self.assertTrue(kw["start_new_session"])
                raise OSError("synthetic stop before spawn")
            with patch.dict(self.globals,{"ACTIVE_GATE":gate,"PIN":pin}),patch("socket.socket",return_value=Binder()),patch("subprocess.Popen",side_effect=captured) as spawn:
                with self.assertRaises(OSError):
                    with self.gen["model"]():self.fail("native model invoked")
                spawn.assert_called_once()
        for mode in ("missing","unknown","stale","larger","wrong_batch","transition","reservation_drift","cap_drift","adaptive_drift"):
            gate=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0))
            gate.adaptive_context=True;gate.context_limit=2048
            gate.session_capacity=None if mode=="missing" else (4096,128) if mode=="larger" else (2048,None) if mode=="wrong_batch" else (2048,128)
            probes=[]
            def proof():
                probes.append(True)
                if mode=="reservation_drift" and len(probes)>=2:gate.session_capacity=(1024,128)
                if mode=="cap_drift" and len(probes)>=2:gate.context_limit=None
                if mode=="adaptive_drift" and len(probes)>=2:gate.adaptive_context=False
                return mode!="stale" and (mode!="transition" or len(probes)==1)
            gate.context_proof=None if mode=="unknown" else SimpleNamespace(current=proof)
            with patch.dict(self.globals,{"ACTIVE_GATE":gate,"PIN":pin}),patch("socket.socket",return_value=Binder()),patch("subprocess.Popen") as spawn:
                with self.assertRaises(self.gen["LocalSessionPaused"]):
                    with self.gen["model"]():self.fail("invalid strict spawn")
                spawn.assert_not_called()
            self.assertEqual(gate.reason,"context_budget")

    def test_strict_2048_main_rechecks_proof_before_native_start(self):
        raw=self.sample.encode();item=dict(self.note,sha256=hashlib.sha256(raw).hexdigest())
        (self.src/item["path"]).write_bytes(raw)
        (self.mirror/item["source"]).write_bytes(raw)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:item}))
        original=self.gen["prepare_strict_parent"]
        def lose_after_reserve(chunk,gate):
            result=original(chunk,gate)
            self.assertIsNone(result);self.assertEqual(gate.session_capacity,(2048,128))
            gate.context_proof=SimpleNamespace(current=lambda:False)
            return result
        def no_model():self.fail("last pre-spawn proof was stale")
        with patch.dict(self.globals,{"model":no_model,"prepare_strict_parent":lose_after_reserve,
                "prove_adaptive_context_backend":lambda setting:self.gate.context_proof,"host_pressure":lambda:(1,0)}):
            with patch("sys.argv",["generate.py","--guard-local-session","--max-new-chunks","1","--adaptive-context","--adaptive-split","--adaptive-split-2048"]),redirect_stdout(io.StringIO()):
                self.gen["main"]()
        status=json.loads((self.state/"generation-status.json").read_bytes())
        self.assertEqual(status["resource_pause"],"context_budget")
        self.assertEqual(status["calls"],0);self.assertEqual(status["failed"],0)
        self.assertFalse((self.state/"ready"/(self.slug+".json")).exists())

    def test_strict_2048_main_no_start_on_over_cap_or_unknown(self):
        for unknown in (False,True):
            raw=(self.sample if unknown else self.split_case(4)).encode()
            item=dict(self.note,sha256=hashlib.sha256(raw).hexdigest())
            (self.src/item["path"]).write_bytes(raw)
            (self.mirror/item["source"]).write_bytes(raw)
            (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:item}))
            def no_model():self.fail("strict cap held source started model")
            with patch.dict(self.globals,{"model":no_model,"prove_adaptive_context_backend":lambda setting:None if unknown else self.gate.context_proof,"host_pressure":lambda:(1,0)}):
                with patch("sys.argv",["generate.py","--guard-local-session","--max-new-chunks","1","--adaptive-context","--adaptive-split","--adaptive-split-2048"]),redirect_stdout(io.StringIO()):
                    self.gen["main"]()
            status=json.loads((self.state/"generation-status.json").read_bytes())
            self.assertEqual(status["resource_pause"],"context_budget")
            self.assertEqual(status["calls"],0);self.assertEqual(status["failed"],0)
            self.assertFalse((self.state/"ready"/(self.slug+".json")).exists())
            self.assertFalse((self.state/"fragment-progress"/(self.slug+".json")).exists())

    def test_adaptive_context_requires_explicit_guard(self):
        for args in (["generate.py","--adaptive-context"],["generate.py","--source-extractive","--adaptive-context"]):
            with patch("sys.argv",args),redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                self.gen["main"]()

    def test_strict_byte_split_actual_shape_and_separate_durable_children(self):
        # Synthetic multibyte parent exceeds four proven 2048 child budgets.
        raw=("甲"*945+"\n"+"乙"*945).encode()
        chunk=raw.decode()
        item=dict(self.note,sha256=hashlib.sha256(raw).hexdigest())
        plan=self.gen["adaptive_split_plan"](chunk,self.gate.context_proof,limit=2048)
        self.assertEqual(len(plan),6)
        self.assertEqual("".join(p for p,_ in plan).encode(),raw)
        for piece,n in plan:
            self.assertLessEqual(n,2048)
            for mode in (0,1):
                request,_=self.gen["summary_request"](piece,mode)
                self.assertEqual(self.gen["adaptive_context_plan"](request,self.gate.context_proof)["context"],2048)
        (self.src/item["path"]).write_bytes(raw)
        (self.mirror/item["source"]).write_bytes(raw)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:item}))
        from contextlib import contextmanager
        events=[]
        @contextmanager
        def fake_model():
            events.append("start")
            try:yield
            finally:events.append("stop")
        def fake_infer(piece,mode):
            self.assertEqual(mode,0)
            events.append(hashlib.sha256(piece.encode()).hexdigest())
            request,_=self.gen["summary_request"](piece,mode)
            gate=self.globals["ACTIVE_GATE"]
            self.gen["apply_adaptive_context"](request,gate)
            self.assertLessEqual(request["options"]["num_ctx"],2048)
            return [{"summary":"合成測試內容。","evidence":piece.strip()[:8]}]
        cli=["generate.py","--guard-local-session","--max-new-chunks","1","--adaptive-context","--adaptive-split","--adaptive-split-2048"]
        with patch.dict(self.globals,{"model":fake_model,"infer":fake_infer,
            "prove_adaptive_context_backend":lambda setting:self.gate.context_proof,"host_pressure":lambda:(1,0)}):
            with patch("sys.argv",cli),redirect_stdout(io.StringIO()):
                for i in range(6):
                    self.gen["main"]()
                    status=json.loads((self.state/"generation-status.json").read_bytes())
                    self.assertEqual(status["calls"],1)
                    self.assertEqual(status["split_children_checked"],1)
                    self.assertEqual(status.get("resource_pause"),"split_child_checkpoint" if i<5 else None)
                    self.assertEqual(status["updated"],int(i==5))
                    self.assertEqual(len(self.pub["canonical_ready"]({self.slug:item})),int(i==5))
                self.gen["main"]()
        self.assertEqual(events,[v for piece,_ in plan for v in ("start",hashlib.sha256(piece.encode()).hexdigest(),"stop")])
        self.assertEqual((self.src/item["path"]).read_bytes(),raw)
        result=json.loads((self.state/"fragment-progress"/(self.slug+".json")).read_bytes())
        self.assertEqual(len(result["fragments"]),1)
        self.assertEqual(result["fragments"][0]["hash"],item["sha256"])

    def test_strict_final_child_latches_session_across_parents_and_notes(self):
        from contextlib import contextmanager
        strict="## 合成一\n"+"甲"*945+"\n"+"乙"*945+"\n"
        tail="## 合成二\n普通合成證據。\n"
        plan=self.gen["adaptive_split_plan"](strict,self.gate.context_proof,limit=2048)
        self.assertEqual(len(plan),6)
        @contextmanager
        def fake_model():
            yield
        seen=[]
        def fake_infer(piece,mode):
            seen.append(piece)
            return [{"summary":"合成測試內容。","evidence":piece.strip()[:8]}]
        cli=["generate.py","--guard-local-session","--max-new-chunks","4","--max-notes","2","--adaptive-context","--adaptive-split","--adaptive-split-2048"]
        for same_note in (True,False):
            with self.subTest(same_note=same_note):
                # Separate synthetic state, same real CLI path. The initial
                # strict note is smaller than the distinct second note.
                raw=(strict+tail if same_note else strict).encode()
                self.assertEqual(list(self.gen["batches"](raw.decode())),[strict,tail] if same_note else [strict])
                item=dict(self.note,sha256=hashlib.sha256(raw).hexdigest())
                other_raw=(strict+tail).encode()
                other_slug="abcdef1234567890"
                other=dict(path="second.md",title="第二份合成測試",source=f"sources/{other_slug}.md",sha256=hashlib.sha256(other_raw).hexdigest())
                (self.src/item["path"]).write_bytes(raw)
                (self.mirror/item["source"]).write_bytes(raw)
                (self.src/other["path"]).write_bytes(other_raw)
                (self.mirror/other["source"]).write_bytes(other_raw)
                entries={self.slug:item} if same_note else {self.slug:item,other_slug:other}
                (self.mirror/"sources/index.json").write_text(json.dumps(entries))
                # Both test cases use different note SHA; no current prefix is
                # reused across scenarios.
                seen.clear()
                with patch.dict(self.globals,{"model":fake_model,"infer":fake_infer,
                    "prove_adaptive_context_backend":lambda setting:self.gate.context_proof,"host_pressure":lambda:(1,0)}):
                    with patch("sys.argv",cli),redirect_stdout(io.StringIO()):
                        for _ in range(6):
                            count=len(seen)
                            self.gen["main"]()
                            self.assertEqual(len(seen)-count,1)
                        status=json.loads((self.state/"generation-status.json").read_bytes())
                        self.assertEqual(status["calls"],1)
                        self.assertEqual(status.get("resource_pause"),"split_child_checkpoint")
                        self.assertEqual(status["updated"],0 if same_note else 1)
                        self.assertEqual(seen,[piece for piece,_ in plan])
                        if same_note:
                            self.gen["main"]()
                            self.assertEqual(seen[-1],tail)
                            self.assertEqual(len(seen),7)

    def test_strict_child_pending_mutation_before_rename_holds_old_prefix(self):
        chunk="甲"*945+"\n"+"乙"*945
        item=dict(self.note,sha256=hashlib.sha256(chunk.encode()).hexdigest())
        directory=self.state/"tamper";directory.mkdir(mode=0o700)
        plan=self.gen["adaptive_split_plan"](chunk,self.gate.context_proof,limit=2048)
        self.assertEqual(len(plan),6)
        def gate():
            x=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0));x.adaptive_context=True;x.context_limit=2048;x.context_proof=self.gate.context_proof
            return x
        def invoke(current):
            return self.gen["strict_child_progress"](directory,self.slug,item,0,chunk,plan,{"calls":0},gate(),current=current,start_model=lambda:None)
        def fake(piece,mode):return [{"summary":"合成測試內容。","evidence":piece.strip()[:8]}]
        with patch.dict(self.globals,{"infer":fake}):
            with self.assertRaises(self.gen["LocalSessionPaused"]):invoke(lambda:True)
            folder=directory/"strict-2048-children"
            receipt=next(folder.glob("*.json"));before=receipt.read_bytes()
            def mutate():
                for pending in folder.glob("*.pending"):
                    pending.write_bytes(b"{}")
                return True
            with self.assertRaises(self.gen["LocalSessionPaused"]):invoke(mutate)
            self.assertEqual(receipt.read_bytes(),before)
            self.assertEqual(next(folder.glob("*.pending")).read_bytes(),b"{}")

    def test_strict_child_pending_recovery_drift_and_parent_dedup_no_replay(self):
        import os
        chunk="甲"*945+"\n"+"乙"*945
        item=dict(self.note,sha256=hashlib.sha256(chunk.encode()).hexdigest())
        directory=self.state/"checkpoint";directory.mkdir(mode=0o700)
        plan=self.gen["adaptive_split_plan"](chunk,self.gate.context_proof,limit=2048)
        self.assertEqual(len(plan),6);seen=[];starts=[]
        def gate():
            x=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0));x.adaptive_context=True;x.context_limit=2048;x.context_proof=self.gate.context_proof
            return x
        def fake(piece,mode):
            seen.append(piece);row={"summary":"合成測試內容。","evidence":piece.strip()[:8]}
            return [row]*3
        def invoke(g,trace,current=lambda:True):
            return self.gen["strict_child_progress"](directory,self.slug,item,0,chunk,plan,trace,g,current=current,start_model=lambda:starts.append(True))
        real_replace=os.replace
        def interrupted(src,dst):
            if str(src).endswith(".pending") and "strict-2048-children" in str(src):
                raise self.gen["LocalSessionPaused"]("synthetic_interrupt")
            return real_replace(src,dst)
        with patch.dict(self.globals,{"infer":fake}):
            with patch("os.replace",interrupted),self.assertRaises(self.gen["LocalSessionPaused"]):invoke(gate(),{"calls":0})
            folder=directory/"strict-2048-children";self.assertEqual(len(list(folder.glob("*.pending"))),1)
            trace={"calls":0}
            with self.assertRaises(self.gen["LocalSessionPaused"]):invoke(gate(),trace)
            self.assertEqual(trace["split_children_recovered"],1)
            self.assertEqual(seen,[plan[0][0],plan[1][0]])
            files=list(folder.glob("*.json"));self.assertEqual(len(files),1);before=files[0].read_bytes()
            with self.assertRaises(self.gen["LocalSessionPaused"]):invoke(gate(),{"calls":0},current=lambda:False)
            self.assertEqual(files[0].read_bytes(),before);self.assertEqual(len(seen),2)
            # Identical claim/evidence duplicates from validated children are
            # coalesced, not an arbitrary total-six rejection. Each incomplete
            # strict invocation still saves one exact child before pausing.
            for n in (3,4,5):
                with self.assertRaises(self.gen["LocalSessionPaused"]):invoke(gate(),{"calls":0})
                self.assertEqual(len(seen),n)
                self.assertEqual(len(json.loads(files[0].read_bytes())["prefix"]),n)
            result=invoke(gate(),{"calls":0});self.assertEqual(len(seen),6)
            self.assertEqual(len(result),len({piece.strip()[:8] for piece,_ in plan}))
            self.assertEqual(invoke(gate(),{"calls":0}),result);self.assertEqual(len(seen),6)
            self.assertFalse((directory/(self.slug+".json")).exists())
            self.assertEqual(self.pub["canonical_ready"]({self.slug:item}),{})

    def test_adaptive_split_resume_preserves_distinct_verified_facts_beyond_six(self):
        chunk=self.split_case(4);item=dict(self.note,sha256=hashlib.sha256(chunk.encode()).hexdigest())
        directory=self.state/"adaptive-resume";directory.mkdir(mode=0o700)
        plan=self.gen["adaptive_split_plan"](chunk,self.gate.context_proof);self.assertEqual(len(plan),4)
        seen=[];start=[];interrupt=True
        def new_gate():
            x=self.gen["LocalSessionGuard"](seconds=120,probe=lambda:(1,0));x.adaptive_context=True;x.context_proof=self.gate.context_proof
            return x
        def fake(piece,mode):
            nonlocal interrupt
            i=len(seen)
            if interrupt and i==2:raise self.gen["LocalSessionPaused"]("synthetic_interrupt")
            seen.append(piece)
            return [{"summary":f"合成測試事實{i}:{n}。","evidence":piece.strip()[:5+i*3+n]} for n in range(3)]
        def invoke(trace,current=lambda:True):
            return self.gen["checkpointed_split_progress"](directory,self.slug,item,0,chunk,plan,trace,new_gate(),current=current,start_model=lambda:start.append(True),strict=False)
        with patch.dict(self.globals,{"infer":fake}):
            with self.assertRaises(self.gen["LocalSessionPaused"]):invoke({"calls":0})
            path=next((directory/"adaptive-source-children").glob("*.json"));before=path.read_bytes()
            self.assertEqual(len(json.loads(before)["prefix"]),2);self.assertEqual(seen,[p for p,_ in plan[:2]])
            with self.assertRaises(self.gen["LocalSessionPaused"]):invoke({"calls":0},current=lambda:False)
            self.assertEqual(path.read_bytes(),before)
            interrupt=False;trace={"calls":0};result=invoke(trace)
            self.assertEqual(len(result),12);self.assertEqual(trace["calls"],2);self.assertEqual(trace["split_children_reused"],2)
            self.assertEqual(seen,[p for p,_ in plan]);self.assertTrue(self.gen["verified_fragment_items"](result,chunk))
            trace={"calls":0};start_before=len(start);self.assertEqual(invoke(trace),result);self.assertEqual(trace["calls"],0);self.assertEqual(len(start),start_before)
        assemble=self.gen["assemble_verified_split_facts"]
        children=[result[i*3:i*3+3] for i in range(4)]
        self.assertEqual(assemble(children,plan,chunk),result)
        wrong=json.loads(json.dumps(children));wrong[0][0]["evidence"]="不存在的原文證據"
        self.assertIsNone(assemble(wrong,plan,chunk))
        self.assertIsNone(assemble(children[:-1],plan,chunk))
        self.assertIsNone(assemble(children,plan,chunk+"其他原文"))
        conflict=json.loads(json.dumps(children));conflict[0].append(dict(conflict[0][0],summary="相同證據卻有矛盾陳述。"))
        self.assertIsNone(assemble(conflict,plan,chunk))
        duplicates=json.loads(json.dumps(children));duplicates[0].append(duplicates[0][0])
        self.assertEqual(assemble(duplicates,plan,chunk),result)

    def test_existing_adaptive_assembly_retains_twelve_distinct_verified_claims(self):
        chunk=self.split_case(4)
        plan=self.gen["adaptive_split_plan"](chunk,self.gate.context_proof)
        self.assertEqual(len(plan),4)
        seen=[]
        def fake(piece,mode):
            i=len(seen);seen.append(piece)
            return [{"summary":f"合成的不同事實{i}:{n}。","evidence":piece.strip()[:5+i*3+n]} for n in range(3)]
        with patch.dict(self.globals,{"infer":fake}):
            rows=self.gen["summarize_adaptive_split"](chunk,plan,{"calls":0},self.gate,current=lambda:True)
        self.assertEqual(len(rows),12);self.assertEqual(seen,[piece for piece,_ in plan])
        self.assertTrue(self.gen["verified_fragment_items"](rows,chunk))
