"""Synthetic source coverage: no real note, model, network, or service."""
import hashlib,json,os,runpy,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
CODE=Path(__file__).resolve().parents[1]
H=lambda b:hashlib.sha256(b).hexdigest()

class ExtractiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=CODE);self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);self.source=root/'source';self.live=root/'live';self.state=root/'state'
        self.repo=self.live/'obsidian-mirror-wiki'
        for d in (self.source,self.repo/'sources',self.state/'ready',self.state/'ready-extractive'):d.mkdir(parents=True)
        cfg=root/'settings.json';cfg.write_text(json.dumps({k:str(v) for k,v in dict(source=self.source,serving=self.live,state=self.state,model_dir=root/'model',ollama=root/'ollama',node=root/'node').items()}))
        with patch.dict(os.environ,{'OPENWIKI_SUMMARY_SETTINGS':str(cfg)}):
            self.g=runpy.run_path(str(CODE/'generate.py'));self.p=runpy.run_path(str(CODE/'publish.py'))
        self.slug='1234567890abcdef'
    def set_source(self,text):
        raw=text.encode();item=dict(path='synthetic.md',source=f'sources/{self.slug}.md',title='合成測試',sha256=H(raw))
        (self.source/item['path']).write_bytes(raw);(self.repo/item['source']).write_bytes(raw)
        (self.repo/'sources/index.json').write_text(json.dumps({self.slug:item}));return item
    def test_complete_units_and_safe_literal_or_reference(self):
        text='## 合成狀態\n\n**現行狀態｜項目**：完成核對，尚未部署。\n\n- 保留舊版。\n- 不發送資料。\n\n'+('長句' * 100)+'。\n\n| A | B |\n|---|---|\n| x | y |\n\n\x60\x60\x60text\n# code\n<danger>\n\x60\x60\x60\n\n[other](https://example.org/)\n<!-- hidden -->\n'
        item=self.set_source(text)
        got=self.g['extractive_record'](self.slug,item,text)
        self.assertEqual(got['producer'],'source-extractive-v1')
        self.assertIsNone(got['model'])
        self.assertTrue(self.g['validate_extractive_record'](got,self.slug,item,text))
        blocks=got['units'];self.assertEqual(''.join(text[u['start']:u['end']] for u in blocks),text)
        self.assertTrue(all(H(text[u['start']:u['end']].encode())==u['sha256'] for u in blocks))
        raw=text.encode('utf-8');self.assertEqual(b''.join(raw[u['byte_start']:u['byte_end']] for u in blocks),raw)
        self.assertTrue(all(H(raw[u['byte_start']:u['byte_end']])==u['sha256'] for u in blocks))
        self.assertTrue(any(u['byte_end']!=u['end'] for u in blocks))
        self.assertTrue(any(u['kind']=='reference' for u in blocks))
        self.assertTrue(any(u.get('text')=='**現行狀態｜項目**：完成核對，尚未部署。' for u in blocks))
        rendered=self.p['render'](self.slug,got).decode()
        self.assertIn('非模型生成',rendered);self.assertNotIn('qwen3',rendered);self.assertNotIn('<danger>',rendered);self.assertNotIn('https://example.org/',rendered)
        self.assertIn('尚未部署',rendered);self.assertIn('原文區段',rendered)
    def test_current_source_only_and_no_partial_or_mutated_ready(self):
        text='## 合成\n\n尚待核對。\n';item=self.set_source(text)
        got=self.g['extractive_record'](self.slug,item,text)
        fn=self.state/'ready-extractive'/(self.slug+'.json');fn.write_text(json.dumps(got))
        self.assertEqual(self.p['canonical_extractive_ready']({self.slug:item})[self.slug],got)
        altered=dict(got,units=got['units'][:-1]);fn.write_text(json.dumps(altered))
        with self.assertRaises(ValueError):self.p['canonical_extractive_ready']({self.slug:item})
        fn.write_text(json.dumps(got));new=self.set_source(text+'新內容。\n')
        self.assertEqual(self.p['canonical_extractive_ready']({self.slug:new}),{})
    def test_model_preferred_and_original_record_not_rewritten(self):
        text='原文已核對。\n';item=self.set_source(text)
        ex=self.g['extractive_record'](self.slug,item,text)
        (self.state/'ready-extractive'/(self.slug+'.json')).write_text(json.dumps(ex))
        old=dict(version=1,slug=self.slug,title=item['title'],source_sha=item['sha256'],model='qwen3:1.7b',items=[dict(summary='已核對。',evidence='原文已核對。')])
        mp=self.state/'ready'/(self.slug+'.json');mp.write_text(json.dumps(old));before=mp.read_bytes()
        self.assertEqual(self.p['canonical_ready']({self.slug:item})[self.slug],old)
        self.assertEqual(mp.read_bytes(),before)
    def test_actual_generator_no_model_and_current_receipt_gate(self):
        text='## 合成\n\n**現行狀態｜合成**：完成核對，尚未部署。\n\n另一個沒有採用的原文單元。\n\nGitHub Actions 123456789，尚待確認。\n'
        item=self.set_source(text)
        gen=self.g['generate_source_extractive']
        def never(*a,**k):self.fail('model must not start')
        with patch.dict(gen.__globals__,{'model':never,'infer':never}):
            self.assertEqual(gen(1)['updated'],1);self.assertEqual(gen(1)['updated'],0)
        fn=self.state/'ready-extractive'/(self.slug+'.json')
        got=json.loads(fn.read_bytes());out=self.p['render'](self.slug,got)
        self.assertNotIn('另一個沒有採用的原文單元'.encode(),out)
        self.assertIn('其餘'.encode(),out);self.assertIn(b'123456789',out)
        self.assertIn('不代表已成功'.encode(),out)
        self.assertEqual(got['action_references'][0]['number'],'123456789')
        (self.repo/'openwiki').mkdir();(self.repo/'.git').mkdir()
        page=self.repo/'openwiki'/f'source-extract-{self.slug}.md';page.write_bytes(out)
        receipt=self.repo/'.git/openwiki-source-extract-receipt.json'
        receipt.write_text(json.dumps({self.slug:dict(render_sha=H(out),page_sha=H(out))}))
        # A separate current marker is required as well as page/receipt.
        self.assertEqual(self.p['current_summary_pages'](),set())
        marker_dir=self.repo/'source_extract_inputs';marker_dir.mkdir()
        marker=marker_dir/(self.slug+'.json');marker.write_bytes(self.p['marker_bytes'](self.slug,got))
        self.assertEqual(self.p['current_summary_pages'](),{f'openwiki/source-extract-{self.slug}.md'})
        marker.write_bytes(b'wrong');self.assertEqual(self.p['current_summary_pages'](),set())
        marker.write_bytes(self.p['marker_bytes'](self.slug,got))
        page.write_bytes(out+b'x');self.assertEqual(self.p['current_summary_pages'](),set())
        page.write_bytes(out);self.set_source(text+'後續更新。\n')
        self.assertEqual(self.p['current_summary_pages'](),set())
    def test_extractive_publication_never_replaces_old_model_namespace(self):
        old_text='合成舊模型原文。\n';old=self.set_source(old_text)
        model=dict(version=1,slug=self.slug,title=old['title'],source_sha=old['sha256'],model='qwen3:1.7b',items=[dict(summary='舊模型已核對。',evidence='合成舊模型原文。')])
        model_record=self.state/'ready'/(self.slug+'.json');model_record.write_text(json.dumps(model))
        (self.repo/'openwiki').mkdir();(self.repo/'summary_inputs').mkdir();(self.repo/'.git').mkdir()
        model_page=self.repo/'openwiki'/f'summary-{self.slug}.md'
        model_marker=self.repo/'summary_inputs'/(self.slug+'.json')
        model_receipt=self.repo/'.git/openwiki-summary-receipt.json'
        model_bytes=self.p['render'](self.slug,model)
        model_page.write_bytes(model_bytes);model_marker.write_text('old-model-marker')
        model_receipt.write_text(json.dumps({self.slug:dict(render_sha=H(model_bytes),page_sha=H(model_bytes))}))
        protected={p:H(p.read_bytes()) for p in (model_record,model_page,model_marker,model_receipt)}
        new_text='## 合成新來源\n\n**現行狀態｜項目**：尚待核對。\n';item=self.set_source(new_text)
        ex=self.g['extractive_record'](self.slug,item,new_text)
        (self.state/'ready-extractive'/(self.slug+'.json')).write_text(json.dumps(ex))
        plans=[];commands=[];jobs=[]
        class Native:
            def terminate(self):pass
            def wait(self,timeout):return 0
        def fake_git(*args):
            commands.append(args);return ''
        def fake_call(proc,name,**args):
            if name=='begin':return {'status':'update','runId':'synthetic'}
            if name=='submit_plan':
                plans.append(args);jobs.extend(args['pages']);return {'status':'accepted'}
            if name=='next_page':
                return {'status':'complete'} if not jobs else {'status':'ready','job':{**jobs.pop(0),'id':'job'}}
            if name in ('submit_page','finish'):return {'status':'complete'}
            raise AssertionError(name)
        pub=self.p['publish']
        with patch.dict(pub.__globals__,{'git':fake_git,'send':lambda *a,**k:None,'c':fake_call}),patch.object(pub.__globals__['subprocess'],'Popen',return_value=Native()):
            # Exercise the exact historical fallback when the separate
            # producer does not yet exist, so RED proves the overwrite.
            import inspect
            flags={'producer':'extractive'} if 'producer' in inspect.signature(pub).parameters else {}
            result=pub(preserve_existing=True,**flags)
            self.assertEqual(result['written'],1)
            self.assertEqual(pub(preserve_existing=True,**flags)['written'],0)
        self.assertEqual({p:H(p.read_bytes()) for p in protected},protected)
        self.assertTrue(plans and plans[0]['pages'][0]['path']==f'/openwiki/source-extract-{self.slug}.md')
        self.assertEqual(plans[0]['pages'][0]['seedPaths'],[item['source'],f'source_extract_inputs/{self.slug}.json'])
        self.assertFalse(any('summary_inputs' in ' '.join(c) for c in commands))
        self.assertEqual(self.p['current_summary_pages'](),{f'openwiki/source-extract-{self.slug}.md'})
        # Stale fallback must not be served, while all old model bytes remain.
        self.set_source(new_text+'後續變更。\n')
        self.assertEqual(self.p['current_summary_pages'](),set())
        self.assertEqual({p:H(p.read_bytes()) for p in protected},protected)

    def test_reader_prefers_current_model_and_rejects_stale_or_aliased_extractive(self):
        text='合成原文已核對。\n';item=self.set_source(text)
        (self.repo/'openwiki').mkdir();(self.repo/'.git').mkdir()
        model=dict(version=1,slug=self.slug,title=item['title'],source_sha=item['sha256'],model='qwen3:1.7b',items=[dict(summary='已核對。',evidence='合成原文已核對。')])
        ex=self.g['extractive_record'](self.slug,item,text)
        record=self.state/'ready'/(self.slug+'.json');record.write_text(json.dumps(model))
        (self.state/'ready-extractive'/(self.slug+'.json')).write_text(json.dumps(ex))
        def stage(prefix,receipt,data):
            rendered=self.p['render'](self.slug,data)
            page=self.repo/'openwiki'/f'{prefix}-{self.slug}.md';page.write_bytes(rendered)
            (self.repo/'.git'/receipt).write_text(json.dumps({self.slug:dict(render_sha=H(rendered),page_sha=H(rendered))}))
            return page
        mp=stage('summary','openwiki-summary-receipt.json',model)
        ep=stage('source-extract','openwiki-source-extract-receipt.json',ex)
        self.assertEqual(self.p['canonical_extractive_ready']({self.slug:item}),{})
        model_pages={f'openwiki/summary-{self.slug}.md'}
        self.assertEqual(self.p['current_summary_pages'](),model_pages)
        # Malformed fallback proof cannot hide a valid model-current result.
        (self.repo/'.git/openwiki-source-extract-receipt.json').write_text('bad-json')
        self.assertEqual(self.p['current_summary_pages'](),model_pages)
        # An aliased source-extract marker directory is refused, before any
        # native request and without touching the model marker.
        (self.repo/'summary_inputs').mkdir()
        old_marker=self.repo/'summary_inputs'/(self.slug+'.json');old_marker.write_text('model-marker')
        alias=self.repo/'source_extract_inputs';alias.symlink_to(self.repo/'summary_inputs',target_is_directory=True)
        pub=self.p['publish'];before=H(old_marker.read_bytes())
        with patch.dict(pub.__globals__,{'git':lambda *a:''}):
            with self.assertRaises(ValueError):pub(producer='extractive',preserve_existing=True)
        self.assertEqual(H(old_marker.read_bytes()),before)
        self.assertTrue(ep.is_file());self.assertTrue(mp.is_file())
        # Current source changes, both old leaves retained but not served.
        self.set_source(text+'新修訂。\n');self.assertEqual(self.p['current_summary_pages'](),set())

    def test_historical_explicit_fragment_reuse_and_old_cache_preserved(self):
        first='## 第一\n第一段已保留。\n'
        oldmid='## 第二\n原版尚待確認。\n'
        newmid='## 第二\n新版已重新核對。\n'
        last='## 第三\n第三段維持不變。\n'
        old=first+oldmid+last;new=first+newmid+last
        item=self.set_source(new);root=self.state/'fragment-progress';root.mkdir()
        g=self.g
        fact=lambda c:[dict(summary=c.splitlines()[-1],evidence=c.splitlines()[-1])]
        key=dict(recipe=H((g['FRAGMENT_RECIPE_SOURCE']+g['MODEL']+g['PIN']).encode()),source_sha=H(old.encode()),slug=self.slug,source_path=item['path'])
        f=root/(self.slug+'.json');data=dict(key,fragments=[dict(hash=H(c.encode()),items=fact(c)) for c in (first,oldmid,last)]);f.write_text(json.dumps(data));before=f.read_bytes()
        calls=[];trace={}
        result=g['collect_verified_fragments'](root,self.slug,item,new,trace,1,compute=lambda c,t:(calls.append(c) or fact(c)),history_lookup=lambda sha:old if sha==key['source_sha'] else None)
        self.assertEqual(calls,[newmid]);self.assertEqual(trace['historical_fragments_reused'],2)
        self.assertEqual(result,fact(first)+fact(newmid)+fact(last));self.assertEqual(f.read_bytes(),before)
        # Wrong prior source cannot create current claims, and a duplicate
        # old/current chunk is not independently attributable.
        current_key=dict(key,source_sha=item['sha256'])
        self.assertEqual(g['prior_fragment_matches'](data,current_key,list(g['batches'](new)),lambda _:old+'x'),{})
        duplicate=list(g['batches'](first+first+newmid))
        self.assertEqual(g['prior_fragment_matches'](data,current_key,duplicate,lambda _:old),{})
    def test_no_shared_or_unavailable_historic_source_preserves_old_checkpoint(self):
        g=self.g;old='## 舊段\n舊內容保留。\n';first='## 新甲\n新甲已核對。\n';second='## 新乙\n新乙尚待確認。\n'
        new=first+second;item=self.set_source(new);root=self.state/'fragment-progress';root.mkdir()
        fact=lambda c:[dict(summary=c.splitlines()[-1],evidence=c.splitlines()[-1])]
        key=dict(recipe=H((g['FRAGMENT_RECIPE_SOURCE']+g['MODEL']+g['PIN']).encode()),source_sha=H(old.encode()),slug=self.slug,source_path=item['path'])
        original=root/(self.slug+'.json');original.write_text(json.dumps(dict(key,fragments=[dict(hash=H(old.encode()),items=fact(old))])))
        before=original.read_bytes();calls=[]
        generate=lambda lookup:g['collect_verified_fragments'](root,self.slug,item,new,{},1,compute=lambda c,t:(calls.append(c) or fact(c)),history_lookup=lookup)
        self.assertIsNone(generate(lambda _:None));self.assertEqual(calls,[first]);self.assertEqual(original.read_bytes(),before)
        self.assertTrue((root/'revisions'/self.slug/(item['sha256']+'.json')).is_file())
        self.assertEqual(generate(lambda _:old),fact(first)+fact(second));self.assertEqual(calls,[first,second]);self.assertEqual(original.read_bytes(),before)
