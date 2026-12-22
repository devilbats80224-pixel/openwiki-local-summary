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
