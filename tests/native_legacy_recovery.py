"""Native end-to-end fixture: raw source update with a legacy persisted sibling job."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote

package=Path(sys.argv[1]).resolve()
version=json.loads((package/"package.json").read_text())["version"]
assert version=="0.9.0"
code=Path.cwd()
python=sys.executable
node=shutil.which("node")
assert node
with tempfile.TemporaryDirectory() as temp:
    root=Path(temp).resolve()
    source=root/"source"; source.mkdir()
    state=root/"state"; state.mkdir()
    ready=state/"ready"; ready.mkdir()
    live=root/"serving"; live.mkdir()
    for name in ("fake-home","config","cli/node_modules"):(live/name).mkdir(parents=True)
    (live/"cli/node_modules/openwiki").symlink_to(package,target_is_directory=True)
    settings={"source":str(source),"serving":str(live),"state":str(state),"model_dir":str(root),
              "node":node,"ollama":node}
    cfg=root/"settings.json"; cfg.write_text(json.dumps(settings))
    env=dict(os.environ,OPENWIKI_SUMMARY_SETTINGS=str(cfg))
    demo="Synthetic fixture: the apple is blue."
    new="Synthetic fixture: the apple is bright orange."
    f=source/"Example.md"; f.write_text("# Example\n\n"+demo+"\n")
    second=source/"Second.md"; second.write_text("# Second\n\nSynthetic sibling old fact.\n")
    sibling=source/"交易"; sibling.mkdir()
    target=sibling/"驗收.md"
    target.write_text("# 驗收\n\n## 交易檢查｜安全、驗收\n\nSynthetic target.\n\n## 重複｜項目\n\nA.\n\n## 重複、項目\n\nB.\n\n## 重複項目-1！\n\nC.\n\n## L10\n\nD.\n")
    peer=source/"偏好.md"; peer.write_text("# 偏好\n")
    href=quote(peer.name)
    sibling_href="../"+quote(target.relative_to(source).as_posix())+"#"+quote("交易檢查｜安全、驗收")
    sub=source/"規則"; sub.mkdir()
    cross=sub/"橋接.md"; cross.write_text(f"# 橋接\n\n[同層外]({sibling_href})\n\n[[驗收#交易檢查｜安全、驗收|原位]]\n")
    ambiguous=source/"歧義.md"
    ambiguous.write_text(f"# 歧義\n\n[[驗收#重複｜項目|歧義保留]]\n\n[[驗收#缺少｜項目|缺少保留]]\n\n[[驗收#重複項目-1！|後綴保留]]\n\n[[驗收#L10|行號保留]]\n")
    same=source/"連結.md"
    same.write_text(f"# 連結\n\n[同層]({href})\n\n`[原樣]({href})`\n\n```md\n[程式碼]({href})\n```\n\n[外站](https://example.test/{href})\n")
    page_for=lambda rel: live/"obsidian-mirror-wiki"/"openwiki"/(sha256(rel.encode()).hexdigest()[:16]+".md")
    slug=sha256(f.name.encode()).hexdigest()[:16]
    mirror=live/"obsidian-mirror-wiki"
    page=mirror/"openwiki"/f"summary-{slug}.md"
    rawfile=mirror/"openwiki"/f"{slug}.md"
    # Recreate the former transport flags in the test fixture, without copying
    # old user paths or any deployed source data.
    for n in ("settings.py","claim_plan.py"):shutil.copy(code/n,root/n)
    legacy=(code/"raw_sync.py").read_text()
    legacy,n=re.subn(r"    # A one-time actual producer policy.*?(?=    meta=\{\})", "", legacy,flags=re.S)
    assert n==1
    old="ok=call('submit_plan',**claim_plan(rid,mode,'raw',plan,deletes))"
    assert legacy.count(old)==1
    legacy=legacy.replace(old,"ok=call('submit_plan',runId=rid,pages=plan,deletePages=deletes)")
    legacy=legacy.replace("raw=relative_note_links(raw,x['path'],{v['path']:k for k,v in meta.items()},by_heading)", "pass")
    legacy=legacy.replace("normalized-markdown-v4-heading-fragments", "normalized-markdown-v2")
    old_code=root/"legacy.py"; old_code.write_text(legacy)
    def run(path,expected=True,*args):
        result=subprocess.run([python,"-I","-B",str(path),*args],env=env,capture_output=True,text=True,timeout=120)
        if (result.returncode==0)!=expected:
            raise AssertionError(f"{path.name}: expected success={expected}, rc={result.returncode}\n{result.stdout}\n{result.stderr}")
        return result
    second_slug=sha256(second.name.encode()).hexdigest()[:16]
    second_page=mirror/"openwiki"/f"summary-{second_slug}.md"
    def stage(text,*,file=f,key=slug):
        ready_path=ready/f"{key}.json"
        ready_path.write_text(json.dumps({"title":file.stem,"slug":key,"model":"qwen3:1.7b",
            "source_sha":sha256(file.read_bytes()).hexdigest(),"items":[{"summary":text,"evidence":text}]}))
    def source_git(*args, stdin=None):
        return subprocess.check_output(
            ["git","-C",str(source),"-c","user.name=Synthetic Fixture",
             "-c","user.email=fixture@example.invalid","-c","core.hooksPath=/dev/null",*args],
            input=stdin,
        )
    (source/"FencedExample.md").write_text("# Demo\n\n```text\n<<<<<<< left\none\n=======\ntwo\n>>>>>>> right\n```\n")
    source_git("init","-q")
    source_git("add",".")
    source_git("commit","-qm","Synthetic source")
    assert "OPENWIKI_OBSIDIAN_SYNC_PASS" in run(old_code).stdout
    stage(demo)
    stage("Synthetic sibling old fact.",file=second,key=second_slug)
    assert json.loads(run(code/"publish.py").stdout)["written"]==2
    before=page.read_bytes()
    sibling_before=second_page.read_bytes()
    sibling_marker=mirror/"summary_inputs"/f"{second_slug}.json"
    marker_before=sibling_marker.read_bytes()
    receipt_path=mirror/".git/openwiki-summary-receipt.json"
    sibling_receipt=json.loads(receipt_path.read_bytes())[second_slug]
    f.write_text("# Example\n\n"+new+"\n")
    second.write_text("# Second\n\nSynthetic sibling revised fact.\n")
    raw_error=run(old_code,False)
    assert "OPENWIKI_RAW_SCOPE" in raw_error.stderr,raw_error.stderr
    old_lock=mirror/"openwiki/.run.json"
    assert old_lock.is_file()
    assert page.read_bytes()==before
    assert "OPENWIKI_OBSIDIAN_SYNC_PASS" in run(code/"raw_sync.py").stdout
    assert new in rawfile.read_text()
    raw_same=page_for(same.name).read_text()
    assert f"[同層]({page_for(peer.name).name})" in raw_same, "same-directory percent-encoded target was not resolved"
    target_page=page_for(target.relative_to(source).as_posix())
    assert f"[同層外]({target_page.name}#{quote('交易檢查安全驗收')})" in page_for(cross.relative_to(source).as_posix()).read_text(), "relative sibling target or its anchor was lost"
    assert f"`[原樣]({href})`" in raw_same and f"[程式碼]({href})" in raw_same and f"https://example.test/{href}" in raw_same
    assert f"[原位]({target_page.name}#{quote('交易檢查安全驗收')})" in page_for(cross.relative_to(source).as_posix()).read_text()
    assert "broken internal link" not in page_for(cross.relative_to(source).as_posix()).read_text(), "native reader rejected the sibling href or anchor"
    ambiguous_page=page_for(ambiguous.name).read_text()
    assert f"[歧義保留]({target_page.name}#{quote('重複｜項目')})" in ambiguous_page
    assert f"[缺少保留]({target_page.name}#{quote('缺少｜項目')})" in ambiguous_page
    assert f"[後綴保留]({target_page.name}#{quote('重複項目-1！')})" in ambiguous_page
    assert f"[行號保留]({target_page.name}#L10)" in ambiguous_page
    assert "broken internal link" in ambiguous_page
    index=next(i for i,line in enumerate(raw_same.splitlines()) if line.startswith("[同層]"))
    assert "broken internal link" not in raw_same.splitlines()[index-1]
    target.unlink()
    assert "OPENWIKI_OBSIDIAN_SYNC_PASS" in run(code/"raw_sync.py").stdout
    assert f"[同層外]({sibling_href})" in page_for(cross.relative_to(source).as_posix()).read_text()
    assert not target_page.exists()
    assert b"apple is blue" in page.read_bytes(), "raw sync must not overwrite a generated summary"
    assert not old_lock.exists()
    assert "OPENWIKI_OBSIDIAN_NO_CHANGE" in run(code/"raw_sync.py").stdout
    stage(new)
    status=json.loads(run(code/"publish.py",True,"--preserve-existing").stdout)
    assert status["written"]==1 and status["removed"]==0 and status["retained_stale"]==1
    assert second_page.read_bytes()==sibling_before and sibling_marker.read_bytes()==marker_before
    assert json.loads(receipt_path.read_bytes())[second_slug]==sibling_receipt
    assert new in page.read_text() and sha256(f.read_bytes()).hexdigest() in page.read_text()
    assert new in f.read_text() and not old_lock.exists()
    assert json.loads(run(code/"publish.py",True,"--preserve-existing").stdout)["written"]==0
    os.environ["OPENWIKI_SUMMARY_SETTINGS"]=str(cfg)
    pub=runpy.run_path(str(code/"publish.py"))
    scope=runpy.run_path(str(code/"reader_scope.py"))
    gl=pub["publish"].__globals__
    native=subprocess.Popen([node, str(gl["CLI"]),"mcp","--host","local-reader"],
        cwd=mirror,env=gl["ENV"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        pub["send"](native,"initialize",{"protocolVersion":"2024-11-05","capabilities":{},
          "clientInfo":{"name":"freshness-fixture","version":"1"}})
        pub["send"](native,"notifications/initialized",{},False)
        def call(name,args):
            return pub["c"](native,name,root=str(mirror),**args)
        fresh=lambda:pub["current_summary_pages"]()
        read=dict(page=f"openwiki/{second_page.name}",sections=["來源"])
        assert sha256(b"# Second\n\nSynthetic sibling old fact.\n").hexdigest() in json.dumps(call("read",read))
        assert scope["guard_call"](call,"read",read,fresh)=={"status":"withheld_stale_summary"}
        req=dict(page=f"openwiki/{page.name}",sections=["來源"])
        assert sha256(f.read_bytes()).hexdigest() in json.dumps(scope["guard_call"](call,"read",req,fresh))
        query={"query":"Synthetic sibling old fact","limit":20}
        assert second_page.name in json.dumps(call("search",query),ensure_ascii=False)
        results=scope["guard_call"](call,"search",query,fresh)
        assert second_page.name not in json.dumps(results,ensure_ascii=False)
        def raw_tool(name,args):
            return pub["send"](native,"tools/call",{"name":name,"arguments":{**args,"root":str(mirror)}})
        wrapped=scope["guarded_mcp_result"]("openwiki_search",query,raw_tool,fresh)
        assert second_page.name not in json.dumps(wrapped,ensure_ascii=False)
        assert json.loads(wrapped["content"][0]["text"])==wrapped["structuredContent"]
        wrapped=scope["guarded_mcp_result"]("openwiki_read",read,raw_tool,fresh)
        assert wrapped["structuredContent"]=={"status":"withheld_stale_summary"}
        assert sha256(b"# Second\n\nSynthetic sibling old fact.\n").hexdigest() not in json.dumps(wrapped)
    finally:
        native.terminate()
        native.wait(timeout=12)
    stock_path=os.environ.get("OPENWIKI_STOCK_READER_FIXTURE")
    if stock_path:
        stock=Path(stock_path).read_bytes()
        pin="26f5f7650a18ec04bad832182021c78e3389ccc5415e150ce9fe8fac360e9971"
        actual=live/"bound-reader.py"
        actual.write_bytes(scope["bind_stock_reader"](stock,pin,code))
        running=subprocess.Popen([python,"-I","-B",str(actual)],
            env=os.environ,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            pub["send"](running,"initialize",{"protocolVersion":"2024-11-05","capabilities":{},
              "clientInfo":{"name":"stock-route-fixture","version":"1"}})
            pub["send"](running,"notifications/initialized",{},False)
            listed=pub["send"](running,"tools/list",{})
            assert {t["name"] for t in listed["tools"]}=={"openwiki_read","openwiki_search"}
            def route(tool,requested):
                return pub["send"](running,"tools/call",{"name":tool,"arguments":requested})
            assert route("openwiki_read",read)["structuredContent"]=={"status":"withheld_stale_summary"}
            assert sha256(f.read_bytes()).hexdigest() in json.dumps(route("openwiki_read",req))
            assert rawfile.name in json.dumps(route("openwiki_search",{"query":new,"limit":20}))
            assert second_page.name not in json.dumps(route("openwiki_search",query))
            for tool,args in [("openwiki_read",{"page":"openwiki/quickstart.md","root":"elsewhere"}),
                              ("other",{}),("openwiki_read",{"page":"../private.md"})]:
                try:route(tool,args)
                except ValueError:pass
                else:raise AssertionError("non-permitted stock request did not fail safely")
            print("OPENWIKI_EXACT_STOCK_READER_GUARD_PATH_PASS")
        finally:
            running.terminate()
            running.wait(timeout=12)
    # Exact guarded launcher transform, real native MCP and actual raw writer
    # on the same synthetic repository. No private stock bytes in hosted CI.
    from test_query_lock import STOCK_LOCKED
    stock=STOCK_LOCKED.replace(b"repo=here/'mirror'",b"repo=here/'obsidian-mirror-wiki'")
    stock=stock.replace(b"[sys.executable,str(here/'native.py')]",repr([node,str(gl['CLI']),'mcp','--host','local-reader']).encode())
    stock=stock.replace(b"stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)",b"cwd=repo,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)")
    stock=stock.replace(b"        send(sys.stdout,json.loads(child.stdout.readline()))",b"        if 'id' in q:send(sys.stdout,json.loads(child.stdout.readline()))")
    bound=scope['bind_stock_reader'](stock,sha256(stock).hexdigest(),code)
    updated=scope['scope_bound_reader_lock'](bound,sha256(bound).hexdigest())
    actual=live/'query-scoped-reader.py'
    latest='Synthetic fixture: the apple is brilliant violet.'
    for wrapper,want_lock in [(bound,True),(updated,False)]:
        actual.write_bytes(wrapper)
        running=subprocess.Popen([python,'-I','-B',str(actual)],env=os.environ,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            pub['send'](running,'initialize',{'protocolVersion':'2024-11-05','capabilities':{},
                 'clientInfo':{'name':'query-lock-native-fixture','version':'1'}})
            pub['send'](running,'notifications/initialized',{},False)
            def route(term):
                return pub['send'](running,'tools/call',{'name':'openwiki_search','arguments':{'query':term,'limit':20}})
            assert rawfile.name in json.dumps(route(new))
            f.write_text('# Example\n\n'+latest+'\n')
            changed=run(code/'raw_sync.py',not want_lock)
            if want_lock:
                assert 'BlockingIOError' in changed.stderr,changed.stderr
                assert latest not in rawfile.read_text()
            else:
                assert 'OPENWIKI_OBSIDIAN_SYNC_PASS' in changed.stdout and latest in rawfile.read_text()
                result=route(latest)
                assert rawfile.name in json.dumps(result) and latest in json.dumps(result)
                assert page.name not in json.dumps(result), 'previous summary was stale after raw sync'
                assert json.loads(result['content'][0]['text'])==result['structuredContent']
        finally:
            running.stdin.close();running.wait(timeout=12);running.stdout.close()
        if want_lock:f.write_text('# Example\n\n'+new+'\n')
    # Restore synthetic source for pre-existing conflict checks.
    f.write_text('# Example\n\n'+new+'\n')
    assert 'OPENWIKI_OBSIDIAN_SYNC_PASS' in run(code/'raw_sync.py').stdout
    print('OPENWIKI_NATIVE_IDLE_READER_RAW_SYNC_RED_GREEN_PASS')

    # Same native package and actual bound reader, separate explicit source
    # index producer. Both old model pages, markers and the entire model
    # receipt remain byte-identical, including the stale sibling.
    ex=state/"ready-extractive";ex.mkdir()
    entries_now=json.loads((mirror/"sources/index.json").read_bytes())
    helper=runpy.run_path(str(code/"extractive.py"))
    indexed=helper["extractive_record"](second_slug,entries_now[second_slug],second.read_text())
    (ex/f"{second_slug}.json").write_text(json.dumps(indexed))
    model_files=[page,second_page,mirror/"summary_inputs"/f"{slug}.json",sibling_marker,
                 ready/f"{slug}.json",ready/f"{second_slug}.json",receipt_path]
    preserved={p:sha256(p.read_bytes()).hexdigest() for p in model_files}
    report=json.loads(run(code/"publish.py",True,"--source-extractive","--preserve-existing").stdout)
    assert report["written"]==1 and report["removed"]==0
    assert {p:sha256(p.read_bytes()).hexdigest() for p in model_files}==preserved
    extract_page=mirror/"openwiki"/f"source-extract-{second_slug}.md"
    extract_marker=mirror/"source_extract_inputs"/f"{second_slug}.json"
    extract_receipt=mirror/".git/openwiki-source-extract-receipt.json"
    assert "非模型生成" in extract_page.read_text() and "Synthetic sibling revised fact" in extract_page.read_text()
    assert "qwen3" not in extract_page.read_text()
    assert json.loads(extract_marker.read_bytes())["producer"]=="source-extractive-v1"
    assert second_slug in json.loads(extract_receipt.read_bytes())
    assert json.loads(run(code/"publish.py",True,"--source-extractive","--preserve-existing").stdout)["written"]==0
    assert f"openwiki/{extract_page.name}" in pub["current_summary_pages"]()
    assert f"openwiki/{second_page.name}" not in pub["current_summary_pages"]()
    actual.write_bytes(updated)
    running=subprocess.Popen([python,"-I","-B",str(actual)],env=os.environ,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        pub["send"](running,"initialize",{"protocolVersion":"2024-11-05","capabilities":{},
          "clientInfo":{"name":"extractive-native-fixture","version":"1"}})
        pub["send"](running,"notifications/initialized",{},False)
        args={"page":f"openwiki/{extract_page.name}","sections":["來源"]}
        def exact_reader():return pub["send"](running,"tools/call",{"name":"openwiki_read","arguments":args})
        assert "source-extractive-v1" in json.dumps(exact_reader(),ensure_ascii=False)
        second.write_text("# Second\n\nSynthetic sibling newer source.\n")
        assert "OPENWIKI_OBSIDIAN_SYNC_PASS" in run(code/"raw_sync.py").stdout
        assert exact_reader()["structuredContent"]=={"status":"withheld_stale_summary"}
        assert {p:sha256(p.read_bytes()).hexdigest() for p in model_files}==preserved
    finally:
        running.stdin.close();running.wait(timeout=12);running.stdout.close()
    print("OPENWIKI_NATIVE_SEPARATE_EXTRACTIVE_AND_MODEL_CURRENT_RECEIPTS_PASS")
    def immutable_publication():
        watched=[*sorted((mirror/"sources").glob("*")),
                 *sorted((mirror/"openwiki").glob("*.md")),
                 *sorted(live.glob("*.receipt")), *sorted(live.glob("*.raw-render.json"))]
        return {str(x.relative_to(live)):sha256(x.read_bytes()).hexdigest() for x in watched if x.is_file()}
    saved=immutable_publication()
    f.write_bytes(b"# Example\r\n<<<<<<<<<< left\r\none\r\n|||||||||| base\r\nold\r\n==========\r\ntwo\r\n>>>>>>>>>> right\r\n")
    source_git("add",f.name)
    assert not source_git("ls-files","-u"), "marker case must have a stage-zero index"
    err=run(code/"raw_sync.py",False)
    assert "OPENWIKI_RAW_SOURCE_CONFLICT" in err.stderr and immutable_publication()==saved
    f.write_text("# Example\n\n"+new+"\n")
    source_git("add",f.name)
    blob=source_git("rev-parse",":"+f.name).strip()
    name=f.name.encode()
    entries=b"0 "+b"0"*len(blob)+b"\t"+name+b"\n"
    for stage_id in (b"1",b"2",b"3"):
        entries+=b"100644 "+blob+b" "+stage_id+b"\t"+name+b"\n"
    source_git("update-index","--index-info",stdin=entries)
    assert len(source_git("ls-files","-u").splitlines())==3
    err=run(code/"raw_sync.py",False)
    assert "OPENWIKI_RAW_SOURCE_CONFLICT" in err.stderr and immutable_publication()==saved
print("OPENWIKI_NATIVE_LEGACY_RECOVERY_RAW_SUMMARY_IDEMPOTENT_PASS")
