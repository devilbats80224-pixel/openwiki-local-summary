import hashlib
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

CODE=Path(__file__).resolve().parents[1]


class TestLocalPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.src=self.root/"original"
        self.svc=self.root/"service"
        self.state=self.root/"private-state"
        self.mirror=self.svc/"obsidian-mirror-wiki"
        for q in (self.src,self.mirror/"sources",self.state/"ready"):
            q.mkdir(parents=True)
        self.cfg=self.root/"settings.json"
        values=dict(source=self.src,serving=self.svc,state=self.state,model_dir=self.root/"model",
                    ollama=self.root/"fake-ollama",node=self.root/"fake-node")
        self.cfg.write_text(json.dumps({k:str(v) for k,v in values.items()}))
        with patch.dict(os.environ,{"OPENWIKI_SUMMARY_SETTINGS":str(self.cfg)}):
            self.gen=runpy.run_path(str(CODE/"generate.py"))
            self.pub=runpy.run_path(str(CODE/"publish.py"))
        self.slug="1234567890abcdef"
        self.body="這是合成的測試文字，原始檔案不會被更動。"
        self.raw=self.body.encode()
        self.note=dict(path="synthetic.md",title="合成測試",source=f"sources/{self.slug}.md",
                       sha256=hashlib.sha256(self.raw).hexdigest())
        (self.src/self.note["path"]).write_bytes(self.raw)
        (self.mirror/self.note["source"]).write_bytes(self.raw)

    def test_checked_snapshot_and_changed_source(self):
        self.assertEqual(self.raw,self.gen["safe_source"](self.slug,self.note))
        (self.src/self.note["path"]).write_text("新版本")
        with self.assertRaisesRegex(ValueError,"OPENWIKI_SUMMARY_SOURCE_CHANGED"):
            self.gen["safe_source"](self.slug,self.note)

    def test_evidence_and_stale_page_guards(self):
        f=self.state/"ready"/(self.slug+".json")
        item=dict(version=1,slug=self.slug,title=self.note["title"],model="qwen3:1.7b",
                  source_sha=self.note["sha256"],items=[dict(summary="原始資料保持不變。",evidence=self.body)])
        f.write_text(json.dumps(item))
        self.assertTrue(self.gen["valid_cache"](f,self.note))
        self.assertEqual(set(self.pub["canonical_ready"]({self.slug:self.note})),{self.slug})
        item["items"][0]["evidence"]="不存在的新證據"
        f.write_text(json.dumps(item))
        with self.assertRaises(ValueError):
            self.pub["canonical_ready"]({self.slug:self.note})
        self.assertEqual(self.pub["canonical_ready"]({self.slug:{**self.note,"sha256":"f"*64}}),{})

    def test_identical_summary_cannot_drop_distinct_evidence(self):
        older = {"summary": "停止重送。", "evidence": "上週第一個案明確停止重送。"}
        newer = {"summary": "停止重送。", "evidence": "今天另一個案也明確停止重送。"}
        self.assertEqual(self.gen["unique_claim_evidence"]([older, newer, dict(older)]),
                         [older, newer], "SAME_WORDS_DISTINCT_SOURCE_MUST_SURVIVE")

    def test_distinct_markdown_sections_are_independent_model_inputs(self):
        old = "## 早期事項\n舊工作仍待確認。\n"
        new = "### 今日更新\n獨立測試已取得新的執行結果。\n"
        self.assertEqual(list(self.gen["batches"](old+new)), [old,new],
                         "A_NEW_SECTION_MUST_NOT_COMPETE_WITH_OLDER_EVIDENCE")

    def test_fenced_heading_and_empty_parent_do_not_create_empty_tasks(self):
        source = "## 記錄細節\n### 實測結果\n已完成以下核對。\n```text\n# 模擬檔案標頭\n```\n"
        separate = "### 下一項\n另一段完整的待辦資訊。\n"
        self.assertEqual(list(self.gen["batches"](source+separate)), [source,separate])

    def test_selected_sentence_retains_omitted_adjacent_pending_status(self):
        # Actual synthetic native run selected only the red-box evidence.
        raw=("## 合成一\n紅色盒子包含三個方塊，藍色盒子尚未檢查。\n"
             "## B\n黃盒已檢查。\n另一項尚未確認。\n")
        selected=[{"summary":"紅色盒子包含三個方塊","evidence":"紅色盒子包含三個方塊"},
                  {"summary":"黃盒已檢查。","evidence":"黃盒已檢查。"}]
        expected={"summary":"原文同句：紅色盒子包含三個方塊，藍色盒子尚未檢查。",
                  "evidence":"紅色盒子包含三個方塊，藍色盒子尚未檢查。"}
        anchored=self.gen["append_source_anchors"](selected,raw)
        self.assertEqual(anchored,[expected,*selected])
        self.assertEqual(self.gen["append_source_anchors"](anchored,raw),anchored)
        self.assertNotIn("另一項尚未確認。",[x["evidence"] for x in anchored])
        # Same current SHA upgrades the retained fact without another model.
        note=dict(self.note,sha256=hashlib.sha256(raw.encode()).hexdigest())
        path=self.state/"ready"/(self.slug+".json")
        record={"version":1,"slug":self.slug,"title":note["title"],"source_sha":note["sha256"],
                "model":"qwen3:1.7b","items":selected}
        path.write_text(json.dumps(record))
        self.assertFalse(self.gen["valid_cache"](path,note,raw))
        upgraded=self.gen["checked_cache_upgrade"](path,self.slug,note,raw)
        self.assertEqual(upgraded["items"],anchored)
        self.assertEqual(json.loads(path.read_bytes()),record)
        self.assertIsNone(self.gen["checked_cache_upgrade"](path,self.slug,note,raw+"變更"))

    def test_selected_pending_anchor_refuses_ambiguous_incomplete_or_unsafe_source(self):
        fact={"summary":"紅色盒子包含三個方塊","evidence":"紅色盒子包含三個方塊"}
        sentence="紅色盒子包含三個方塊，藍色盒子尚未檢查。"
        variants=[
           sentence+"\n"+sentence, "紅色盒子包含三個方塊，藍色盒子尚未檢查",
           "紅色盒子包含三個方塊。藍色盒子尚未檢查。",
           "紅色盒子包含三個方塊，藍色盒子已檢查。",
           chr(96)*3+"text\n"+sentence+"\n"+chr(96)*3,"> "+sentence,"| "+sentence+" |",
           "[連結](https://example.invalid)"+sentence,"<tag>"+sentence,
           sentence.replace("藍色盒子", "藍色盒子"+"字"*140),
           "紅色盒子包含三個方塊，藍色盒子沒有待檢查項目。",
           "紅色盒子包含三個方塊，藍色盒子已完成待檢查項目的核對。",
           "例句：「紅色盒子包含三個方塊，藍色盒子尚未檢查。」",
           "紅色盒子包含三個方塊，藍色盒子沒有尚未檢查項目。",
           "紅色盒子包含三個方塊，藍色盒子已完成尚未檢查項目的核對。",
           "紅色盒子包含三個方塊，藍色盒子尚未檢查？",
           "範例：紅色盒子包含三個方塊，藍色盒子尚未檢查。",
           "紅色盒子包含三個方塊，藍色盒子並非尚未檢查。",
           "紅色盒子包含三個方塊，藍色盒子不待檢查。",
           "紅色盒子包含三個方塊，若藍色盒子尚未檢查。",
           "紅色盒子包含三個方塊，藍色盒子可能尚未檢查。",
           "紅色盒子包含三個方塊，這不代表藍色盒子尚未檢查。",
           "紅色盒子包含三個方塊，目前無法確認藍色盒子是否尚未檢查。",
           "紅色盒子包含三個方塊，尚不能斷定藍色盒子尚未檢查。",
           "紅色盒子包含三個方塊，這只是對藍色盒子尚未檢查的推測。",
           "紅色盒子包含三個方塊，這證明不了藍色盒子尚未檢查。",
           "紅色盒子包含三個方塊，請想像藍色盒子尚未檢查。",
           "紅色盒子包含三個方塊，無人知道藍色盒子尚未檢查。",
           "例：紅色盒子包含三個方塊，藍色盒子尚未檢查。",
        ]
        for raw in variants:
            with self.subTest(case=variants.index(raw)):
                self.assertEqual(self.gen["append_source_anchors"]([fact],raw),[fact])
        complete={"summary":"已保留原文狀態","evidence":sentence}
        self.assertEqual(self.gen["append_source_anchors"]([complete],sentence),[complete])
        whole={"summary":sentence,"evidence":sentence}
        self.assertEqual(self.gen["append_source_anchors"]([fact,whole],sentence),[fact,whole])
        repeated={"summary":"合成文字測試","evidence":"甲甲甲甲甲"}
        self.assertEqual(self.gen["append_source_anchors"]([repeated],"甲甲甲甲甲甲，藍盒尚未檢查。"),[repeated])
        for clause in ("藍色盒子尚未檢查","設備仍未驗證","第二個案例尚待確認","原始文件未經核對","A1 模組尚未測試"):
            subject="紅色盒子包含三個方塊，"+clause+"。"
            self.assertEqual(self.gen["append_source_anchors"]([fact],subject)[0],
                             {"summary":"原文同句："+subject,"evidence":subject})
        before="藍色盒子尚未檢查，紅色盒子包含三個方塊。"
        self.assertEqual(self.gen["append_source_anchors"]([fact],before)[0],
                         {"summary":"原文同句："+before,"evidence":before})

    def test_missing_explicit_action_reference_needs_selective_refresh(self):
        raw = "一般數字 66666666。 GitHub Actions 9876543210，全部通過。"
        note = dict(self.note, sha256=hashlib.sha256(raw.encode()).hexdigest())
        f = self.state/"ready"/(self.slug+".json")
        body = dict(version=1, source_sha=note["sha256"], model="qwen3:1.7b",
                    items=[dict(summary="測試已通過。", evidence="全部通過。")])
        f.write_text(json.dumps(body))
        self.assertFalse(self.gen["valid_cache"](f,note,raw))
        anchors=self.gen["append_action_references"](body["items"],raw)
        self.assertEqual(anchors[-1],dict(summary="GitHub Actions 執行編號：9876543210",
                                         evidence="Actions 9876543210"))
        self.assertEqual(len(anchors),2)
        self.assertEqual(self.gen["append_action_references"](anchors,raw),anchors)
        f.write_text(json.dumps(dict(body,items=anchors)))
        self.assertTrue(self.gen["valid_cache"](f,note,raw))

    def test_public_action_links_are_cited_without_copying_links_or_numbers_outside_context(self):
        raw = "只有時間 9876543210。 [原記錄](https://github.com/example/repo/actions/runs/1122334455)"
        result = self.gen["append_action_references"]([],raw)
        self.assertEqual([i["summary"] for i in result], ["GitHub Actions 執行編號：1122334455"])
        self.assertTrue(all(i["evidence"] in raw for i in result))

    def test_verified_current_marker_missing_from_same_sha_cache(self):
        raw = ("## 狀態\n"
               "**現行狀態｜2026-12-06 04:01 台北核對**："
               "[#233](https://github.com/example/repo/pull/233) 已在純模擬接手。"
               "14／14 送交原策略，沒有進場訊號。\n"
               "```md\n**現行狀態｜假的**：這是程式內的舊例，不可當現況。\n```\n")
        note = dict(self.note, sha256=hashlib.sha256(raw.encode()).hexdigest())
        path=self.state/"ready"/(self.slug+".json")
        body=dict(version=1,source_sha=note["sha256"],model="qwen3:1.7b",
                  items=[dict(summary="舊例不可當現況。",evidence="不可當現況。")])
        path.write_text(json.dumps(body))
        self.assertFalse(self.gen["valid_cache"](path,note,raw),
                         "SAME_SHA_WITHOUT_MARKED_CURRENT_STATUS_IS_STALE")
        facts=self.gen["append_source_anchors"](body["items"],raw)
        self.assertEqual(len(facts),3)
        self.assertIn("04:01",facts[0]["summary"])
        self.assertIn("#233",facts[0]["summary"])
        self.assertIn("14／14",facts[1]["summary"])
        self.assertTrue(all(x["evidence"] in raw and "https://" not in x["summary"]
                            for x in facts))
        self.assertEqual(self.gen["append_source_anchors"](facts,raw),facts)
        path.write_text(json.dumps(dict(body,items=facts)))
        self.assertTrue(self.gen["valid_cache"](path,note,raw))

    def test_latest_dated_status_bullets_repair_same_sha_without_model(self):
        raw = ("### 2025-01-01 Earlier test\n"
               "- **舊狀態：** 保留早期紀錄，不是最新狀態。\n\n"
               "- **復原注意：** 原本每 30 秒執行一次。\n\n"
               "### 2025-03-02 Latest test\n"
               "- **症狀與原因：** 舊程序每 30 秒啟動一次。新程序每 90 秒執行。\n"
               "- **處理：** 已停用舊程序，但保留原始設定。\n"
               "- **驗證：** 已核對 7 個來源，未重建原始資料。\n"
               "\n### 2025-02-03 Later in file but older\n"
               "- **狀態：** 不可將此段當成最新。\n"
               "\n```md\n### 2029-01-01 Fake heading\n"
               "- **處理：** 不可將範例當現況。\n```\n")
        note=dict(self.note,sha256=hashlib.sha256(raw.encode()).hexdigest())
        path=self.state/"ready"/(self.slug+".json")
        prior=dict(version=1,slug=self.slug,title=note["title"],model="qwen3:1.7b",
                   source_sha=note["sha256"],items=[dict(summary="保留早期紀錄。",evidence="保留早期紀錄")])
        path.write_text(json.dumps(prior))
        self.assertFalse(self.gen["valid_cache"](path,note,raw),"LATEST_DATED_STATUS_NOT_COVERED")
        upgraded=self.gen["checked_cache_upgrade"](path,self.slug,note,raw)
        self.assertIsNotNone(upgraded)
        facts=upgraded["items"]
        summary="\n".join(x["summary"] for x in facts)
        for term in ("2025-03-02","30 秒","90 秒","停用","7 個來源","復原注意"):
            self.assertIn(term,summary)
        for term in ("2025-02-03","2029-01-01","將範例當現況"):
            self.assertNotIn(term,summary)
        self.assertIn(prior["items"][0],facts)
        self.assertTrue(all(x["evidence"] in raw for x in facts))
        self.assertEqual(facts,self.gen["append_source_anchors"](facts,raw))
        path.write_text(json.dumps(upgraded))
        self.assertTrue(self.gen["valid_cache"](path,note,raw))

    def test_dated_status_rejects_ambiguous_or_incomplete_groups(self):
        one=("### 2025-03-02 Status\n"
             "- **處理：** 舊程序已停用。\n"
             "- **驗證：** 保留原始資料。\n")
        self.assertTrue(self.gen["dated_status_anchors"](one))
        for text in (
            one + one,
            one + "Unlabelled prose cannot be inferred as status.\n",
            one + "```md\n- **狀態：** 範例而非現況。\n```\n",
            one.replace("2025-03-02","2025-02-30"),
            one.replace("- **驗證：** 保留原始資料。\n",""),
            one.replace("處理：","欄位甲").replace("驗證：","欄位乙"),
            one.replace("保留原始資料。","測試值 " + "x"*146+"。"),
            one.replace("保留原始資料。","測試 " + ("sk-"+"x"*24)+"。"),
        ):
            with self.subTest(length=len(text)):
                self.assertEqual(self.gen["dated_status_anchors"](text),[])

    def test_dated_status_requires_real_content_and_date_delimiter(self):
        valid=("### 2025-03-02｜合成狀態\n"
               "- **處理：** 已切換舊程序。\n"
               "- **驗證：** 已讀回 7 個來源。\n")
        self.assertTrue(self.gen["dated_status_anchors"](valid))
        self.assertEqual(self.gen["dated_status_anchors"](
            "### 2025-03-02 Status\n- **處理：**\n- **驗證：**\n"),[])
        self.assertEqual(self.gen["dated_status_anchors"](
            valid.replace("已讀回 7 個來源。","")),[])
        self.assertEqual(self.gen["dated_status_anchors"](
            valid.replace("已讀回 7 個來源。","。")),[])
        self.assertEqual(self.gen["dated_status_anchors"](
            valid.replace("2025-03-02｜","2025-03-02-123 ")),[])
        self.assertTrue(self.gen["dated_status_anchors"](
            valid.replace("2025-03-02｜","2025-03-02–")))

    def test_dated_status_keeps_exact_literal_whole_line_and_never_guesses_adjacent(self):
        raw=("### 2025-01-01 Old\n"
             "- **未確認：** 不應擅自解讀。\n\n"
             "### 2025-03-02 New\n"
             "- **處理：** 設定 [公開指引](https://example.com/manual)；未刪除來源。仍保留原值。\n"
             "- **驗證：** 讀回 7 個來源，沒有新寫入。\n")
        facts=self.gen["dated_status_anchors"](raw)
        self.assertTrue(facts)
        self.assertTrue(all(x["evidence"] in raw for x in facts))
        joined="\n".join(x["summary"] for x in facts)
        self.assertNotIn("不應擅自解讀",joined)
        self.assertNotIn("https://",joined)
        self.assertIn("未刪除來源",joined)
        self.assertIn("仍保留原值",joined)
        self.assertIn("沒有新寫入",joined)
        self.assertEqual(self.gen["append_source_anchors"](facts,raw),facts)

    def test_verified_cache_anchors_do_not_call_local_model_again(self):
        raw = ("**現行狀態｜2026-12-06 04:01 台北核對**：純模擬已驗。"
               "14／14 都送原策略。\nGitHub Actions 9876543210")
        self.note["sha256"]=hashlib.sha256(raw.encode()).hexdigest()
        (self.src/self.note["path"]).write_text(raw)
        (self.mirror/self.note["source"]).write_text(raw)
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:self.note}))
        dest=self.state/"ready"/(self.slug+".json")
        prior=dict(version=1,slug=self.slug,title=self.note["title"],model="qwen3:1.7b",
                   source_sha=self.note["sha256"],
                   items=[dict(summary="模擬已驗。",evidence="純模擬已驗。")])
        dest.write_text(json.dumps(prior))
        main=self.gen["main"]
        with patch.dict(main.__globals__, {"model":lambda:self.fail("VERIFIED_CACHE_MUST_NOT_RERUN_MODEL")}), \
             patch("sys.argv", ["generate.py","--max-notes","1"]):
            main()
        upgraded=json.loads(dest.read_text())
        self.assertEqual(upgraded["items"][-2],prior["items"][0])
        self.assertIn("14／14",upgraded["items"][1]["summary"])
        self.assertIn("9876543210",upgraded["items"][-1]["summary"])
        self.assertEqual(self.pub["canonical_ready"]({self.slug:self.note})[self.slug],upgraded)
        # A current hash is not authority for unrelated evidence or metadata.
        bad=dict(prior,items=[dict(summary="有結果。",evidence="無對應證據")])
        dest.write_text(json.dumps(bad))
        self.assertIsNone(self.gen["checked_cache_upgrade"](dest,self.slug,self.note,raw))
        dest.write_text(json.dumps(dict(prior,title="相似的其他筆記")))
        self.assertIsNone(self.gen["checked_cache_upgrade"](dest,self.slug,self.note,raw))
        dest.write_text(json.dumps(dict(prior,source_sha="a"*64)))
        self.assertIsNone(self.gen["checked_cache_upgrade"](dest,self.slug,self.note,raw))

    def test_long_note_batches_are_lossless(self):
        raw=("測試長句。"*150+"\n")*12
        chunks=list(self.gen["batches"](raw))
        self.assertEqual("".join(chunks),raw)
        self.assertGreater(len(chunks),1)
        self.assertLessEqual(max(map(len,chunks)),2600)

    def test_retry_rotates_behind_new_or_updated_sources(self):
        """Red before fix: two failed small notes must not starve the rest."""
        a,b,c="1"*16,"2"*16,"3"*16
        A,B,C=(dict(sha256=ch*64) for ch in "abc")
        items=[(a,A,b"1",None),(b,B,b"22",None),(c,C,b"333",None)]
        retry={a:dict(source_sha=A["sha256"],held_at=50),b:dict(source_sha="d"*64,held_at=60)}
        ordered=self.gen["retry_order"](items,retry)
        self.assertEqual([x[0] for x in ordered],[b,c,a],
                         "SUMMARY_RETRY_STARVES_UNATTEMPTED_NOTES")

    def test_failure_has_safe_first_code_only(self):
        error=ValueError("OPENWIKI_SUMMARY_NO_VERIFIED_EXCERPT")
        failure=self.gen["safe_failure_code"]
        self.assertEqual(failure(error),"OPENWIKI_SUMMARY_NO_VERIFIED_EXCERPT")
        self.assertNotIn("secret content",failure(ValueError("secret content")))

    def test_model_can_select_exact_evidence_without_reciting_it(self):
        """A formatted/paraphrased quote was held in consecutive real batches."""
        source = "## 合成小節\n- 第一筆測試在下午完成，未變更原始文件。\n- 第二筆仍需查回驗證。"
        candidates = self.gen["source_excerpt_candidates"](source)
        first = next(k for k, v in candidates.items() if "下午完成" in v)
        result = self.gen["validate_selected_items"]([
            dict(summary="測試已完成。", evidence_id=first),
            dict(summary="不存在的憑據。", evidence_id=99999),
            dict(summary="布林值不是證據索引。", evidence_id=True),
            dict(summary="多餘欄位不可帶入。", evidence_id=first, evidence="模型自寫證據"),
        ], candidates)
        self.assertEqual(result, [dict(summary="測試已完成。", evidence=candidates[first])])
        self.assertIn(result[0]["evidence"], source)
        self.assertNotIn("## 合成小節", list(candidates.values()))

    def test_invalid_model_json_uses_exact_evidence_retry(self):
        from contextlib import nullcontext
        (self.mirror/"sources/index.json").write_text(json.dumps({self.slug:self.note}))
        calls=[]
        def fake(chunk, mode=0):
            calls.append(mode)
            if mode==0:
                raise json.JSONDecodeError("sample output clipped", "{", 1)
            self.assertEqual(chunk,self.body)
            candidates=self.gen["source_excerpt_candidates"](chunk)
            return self.gen["validate_selected_items"](
                [dict(summary="原始文字保持不變。", evidence_id=1)],candidates)
        main=self.gen["main"]
        with patch.dict(main.__globals__, {"model":lambda:nullcontext(),"infer":fake}), \
             patch("sys.argv", ["generate.py","--max-notes","1"]):
            main()
        f=self.state/"ready"/(self.slug+".json")
        self.assertEqual(calls,[0,1],"SUMMARY_MALFORMED_JSON_SKIPPED_VERIFIED_RETRY")
        self.assertEqual(json.loads(f.read_text())["items"][0]["evidence"],self.body)
        self.assertEqual((self.src/self.note["path"]).read_bytes(),self.raw)

    def test_bounded_split_must_verify_both_original_halves(self):
        chunk=("甲部原始紀錄。"*65)+"\n"+("乙部原始紀錄。"*65)
        observations=[]
        fn=self.gen["summarize_chunk"]
        def fake(part,mode=0):
            observations.append((part,mode))
            if part==chunk or part.startswith("乙"):
                return []
            exact=self.gen["source_excerpt_candidates"](part)
            return self.gen["validate_selected_items"](
                [dict(summary="此段有原文。",evidence_id=1)],exact)
        trace={"calls":0}
        with patch.dict(fn.__globals__,{"infer":fake}):
            with self.assertRaisesRegex(ValueError,"OPENWIKI_SUMMARY_NO_VERIFIED_EXCERPT"):
                fn(chunk,trace)
        self.assertEqual(trace["calls"],4)
        self.assertEqual("".join(x[0] for x in observations[2:]),chunk)
        self.assertEqual([x[1] for x in observations],[0,1,1,1])

    def test_reader_allows_only_fixed_summary_path(self):
        rules=runpy.run_path(str(CODE/"reader_scope.py"))
        expected=rules["NEW"]
        import re
        for path in ("openwiki/summary-aabbccddeeff0011.md","openwiki/aabbccddeeff0011.md","openwiki/quickstart.md"):
            self.assertTrue(re.fullmatch(expected,path))
        for path in ("../../secrets", "openwiki/summary-../bad.md","openwiki/summary-index.md","other/summary-aabbccddeeff0011.md"):
            self.assertFalse(re.fullmatch(expected,path))
        text=("SAFE = r'"+rules["OLD"]+"'\nOTHER = 1").encode()
        self.assertEqual(rules["adjust"](text),("SAFE = r'"+expected+"'\nOTHER = 1").encode())
