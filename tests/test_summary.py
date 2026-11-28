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

    def test_long_note_batches_are_lossless(self):
        raw=("測試長句。"*150+"\n")*12
        chunks=list(self.gen["batches"](raw))
        self.assertEqual("".join(chunks),raw)
        self.assertGreater(len(chunks),1)
        self.assertLessEqual(max(map(len,chunks)),2600)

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
