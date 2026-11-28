"""Verify native search and no-change on a private disposable mirror copy."""
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory

here=Path(__file__).resolve().parent
api=runpy.run_path(str(here/"publish.py"))
native=api["publish"]
gl= native.__globals__
live=gl["REPO"]
def originals(p):
    return {str(x.relative_to(p)):sha256(x.read_bytes()).hexdigest()
            for x in p.glob("openwiki/*.md") if not x.name.startswith("summary-")}
os.umask(0o077)
with TemporaryDirectory(prefix="openwiki-private-summary-check-",dir=gl["HERE"]) as empty:
    base=Path(empty)
    repo=base/"wiki"
    with (gl["LIVE"]/(live.name+".lock")).open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
        shutil.copytree(live,repo,symlinks=True)
        before=originals(live)
    cfg=base/"config"; cfg.mkdir()
    home=base/"local-home"; home.mkdir()
    gl["REPO"]=repo
    gl["ENV"]={**gl["ENV"],"OPENWIKI_CONFIG_DIR":str(cfg),"HOME":str(home)}
    first=native()
    assert first["written"]>=1,(first,"OPENWIKI_TEST_EXPECT_NEW_SUMMARY")
    a=originals(repo); b=originals(live)
    assert b==before,("PRODUCTION_ORIGINALS_CHANGED",sorted(n for n in set(b)|set(before) if b.get(n)!=before.get(n)))
    changed=[n for n in set(a)|set(before) if a.get(n)!=before.get(n)]
    assert not set(changed)-{"openwiki/quickstart.md","openwiki/index.md"},("NATIVE_RENDER_CHANGED_NOTES",sorted(changed))
    assert native()["written"]==0
    page=next((repo/"openwiki").glob("summary-*.md"))
    heading=next(x.removeprefix("# ") for x in page.read_text().splitlines() if x.startswith("# "))
    p=subprocess.Popen([str(gl["SETTING"]["node"]),str(gl["CLI"]),"mcp","--host","local-reader"],
                       cwd=repo,env=gl["ENV"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        api["send"](p,"initialize",{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"verify-summary","version":"1"}})
        api["send"](p,"notifications/initialized",{},False)
        res=api["c"](p,"search",root=str(repo),query=heading,limit=5)
        assert page.name in json.dumps(res,ensure_ascii=False),("OPENWIKI_SUMMARY_NOT_SEARCHABLE",len(heading),list(res),len(res.get("results",[])))
        res=api["c"](p,"read",root=str(repo),page=f"openwiki/{page.name}",sections=["重點"],includeProvenance=True)
        assert "重點" in json.dumps(res,ensure_ascii=False),"OPENWIKI_SUMMARY_NOT_READABLE"
    finally:
        p.terminate()
        p.wait(timeout=12)
    print(json.dumps({"publish":first,"repeat_writes":0,"search":True,"read":True,"originals_unchanged":True}),flush=True)
