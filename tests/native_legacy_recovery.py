"""Native end-to-end fixture: raw source update with a legacy persisted sibling job."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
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
    (source/"Second.md").write_text("# Second\n\nA separate synthetic note.\n")
    sibling=source/"交易"; sibling.mkdir()
    target=sibling/"驗收.md"
    target.write_text("# 驗收\n\n## 交易檢查\n\nSynthetic target.\n")
    peer=source/"偏好.md"; peer.write_text("# 偏好\n")
    href=quote(peer.name)
    sibling_href="../"+quote(target.relative_to(source).as_posix())+"#"+quote("交易檢查")
    sub=source/"規則"; sub.mkdir()
    cross=sub/"橋接.md"; cross.write_text(f"# 橋接\n\n[同層外]({sibling_href})\n")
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
    legacy=legacy.replace("raw=relative_note_links(raw,x['path'],{v['path']:k for k,v in meta.items()})", "pass")
    legacy=legacy.replace("normalized-markdown-v3-relative-links", "normalized-markdown-v2")
    old_code=root/"legacy.py"; old_code.write_text(legacy)
    def run(path,expected=True):
        result=subprocess.run([python,"-I","-B",str(path)],env=env,capture_output=True,text=True,timeout=120)
        if (result.returncode==0)!=expected:
            raise AssertionError(f"{path.name}: expected success={expected}, rc={result.returncode}\n{result.stdout}\n{result.stderr}")
        return result
    def stage(text):
        ready_path=ready/f"{slug}.json"
        ready_path.write_text(json.dumps({"title":"Example","slug":slug,"model":"qwen3:1.7b",
            "source_sha":sha256(f.read_bytes()).hexdigest(),"items":[{"summary":text,"evidence":text}]}))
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
    assert json.loads(run(code/"publish.py").stdout)["written"]==1
    before=page.read_bytes()
    f.write_text("# Example\n\n"+new+"\n")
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
    assert f"[同層外]({target_page.name}#{quote('交易檢查')})" in page_for(cross.relative_to(source).as_posix()).read_text(), "relative sibling target or its anchor was lost"
    assert f"`[原樣]({href})`" in raw_same and f"[程式碼]({href})" in raw_same and f"https://example.test/{href}" in raw_same
    assert "broken internal link" not in page_for(cross.relative_to(source).as_posix()).read_text(), "native reader rejected the sibling href or anchor"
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
    status=json.loads(run(code/"publish.py").stdout)
    assert status["written"]==1 and status["removed"]==0
    assert new in page.read_text() and sha256(f.read_bytes()).hexdigest() in page.read_text()
    assert new in f.read_text() and not old_lock.exists()
    assert json.loads(run(code/"publish.py").stdout)["written"]==0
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
