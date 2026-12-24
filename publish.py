"""Publish ready source-checked model summaries beside the original OpenWiki notes."""
import argparse
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import re
from runpy import run_path
import select
import secrets
import stat
import subprocess
import sys

CODE = Path(__file__).resolve().parent
SETTING = run_path(str(CODE / "settings.py"))["current"](CODE)
claim_plan = run_path(str(CODE / "claim_plan.py"))["claim_plan_args"]
_EXTRACTIVE=run_path(str(CODE / "extractive.py"))
validate_extractive_record=_EXTRACTIVE["validate_extractive_record"]
render_extractive=_EXTRACTIVE["render_extractive"]
EXTRACTIVE_PRODUCER=_EXTRACTIVE["PRODUCER"]
SOURCE = SETTING["source"]
LIVE = SETTING["serving"]
REPO = LIVE / "obsidian-mirror-wiki"
HERE = SETTING["state"]
CLI=LIVE/"cli/node_modules/openwiki/dist/cli/cli.js"
ENV={"PATH":"/usr/local/bin:/usr/bin:/bin","HOME":str(LIVE/"fake-home"),
     "OPENWIKI_CONFIG_DIR":str(LIVE/"config"),"OPENWIKI_TELEMETRY_DISABLED":"1",
     "DO_NOT_TRACK":"1","LANGSMITH_TRACING":"false"}
SLUG=re.compile(r"[0-9a-f]{16}")
PAGE=re.compile(r"summary-([0-9a-f]{16})\.md")
EXTRACT_PAGE=re.compile(r"source-extract-([0-9a-f]{16})\.md")
SERIAL=0


def h(raw):return sha256(raw).hexdigest()
def dump(x):return json.dumps(x,ensure_ascii=False,sort_keys=True)


def git(*args):
    return subprocess.check_output(["git","-c","core.hooksPath=/dev/null","-C",str(REPO),
        "-c","user.name=OpenWiki local","-c","user.email=local@example.invalid",*args],text=True)


def send(p,method,params,reply=True):
    global SERIAL
    SERIAL+=1
    msg={"jsonrpc":"2.0","method":method,"params":params}
    if reply:msg["id"]=SERIAL
    p.stdin.write(dump(msg)+"\n"); p.stdin.flush()
    if not reply:return None
    if not select.select([p.stdout],[],[],45)[0]:raise TimeoutError(method)
    r=json.loads(p.stdout.readline())
    if r.get("id")!=SERIAL or "error" in r:raise ValueError("OPENWIKI_SUMMARY_RPC")
    return r["result"]


def c(p,name,**args):
    result=send(p,"tools/call",{"name":"openwiki_"+name,"arguments":args})
    if result.get("isError"):raise ValueError("OPENWIKI_SUMMARY_MCP_"+name)
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])


def source_current(slug,item):
    if not SLUG.fullmatch(slug) or item["source"]!=f"sources/{slug}.md":raise ValueError
    src=SOURCE/item["path"]
    if not src.resolve().is_relative_to(SOURCE) or src.is_symlink():raise ValueError
    mirror=REPO/item["source"]
    if mirror.is_symlink():raise ValueError
    source=src.read_bytes()
    return source if h(source)==item["sha256"] and source==mirror.read_bytes() else None


def canonical_ready(entries):
    """Only current verified model records; no fallback substitutes."""
    out={}
    for slug,item in entries.items():
        if not SLUG.fullmatch(slug) or item["source"]!=f"sources/{slug}.md":raise ValueError
        p=HERE/"ready"/(slug+".json")
        if p.is_symlink() or p.parent.is_symlink():raise ValueError
        if not p.is_file():continue
        x=json.loads(p.read_bytes())
        if type(x) is not dict:raise ValueError("OPENWIKI_SUMMARY_RECORD")
        if x.get("source_sha")!=item.get("sha256"):continue
        source=source_current(slug,item)
        if source is None:continue
        if x["title"]!=item["title"] or x["slug"]!=slug or x["model"]!="qwen3:1.7b" or x.get("producer")==EXTRACTIVE_PRODUCER:raise ValueError
        if not x["items"] or any(y["evidence"] not in source.decode() for y in x["items"]):raise ValueError
        out[slug]=x
    return out


def canonical_extractive_ready(entries,*,model_ready=None):
    """The independent source-index lane never takes a model-current slug."""
    models=canonical_ready(entries) if model_ready is None else model_ready
    out={}
    for slug,item in entries.items():
        if not SLUG.fullmatch(slug) or item["source"]!=f"sources/{slug}.md":raise ValueError
        if slug in models:continue
        p=HERE/"ready-extractive"/(slug+".json")
        if p.is_symlink() or p.parent.is_symlink():raise ValueError
        if not p.is_file():continue
        x=json.loads(p.read_bytes())
        if type(x) is not dict:raise ValueError("OPENWIKI_SUMMARY_RECORD")
        if x.get("source_sha")!=item.get("sha256"):continue
        source=source_current(slug,item)
        if source is None:continue
        if not validate_extractive_record(x,slug,item,source.decode("utf-8")):raise ValueError
        out[slug]=x
    return out


def render(slug,x):
    if x.get("producer")==EXTRACTIVE_PRODUCER:return render_extractive(slug,x)
    heading=f"# {x['title']}｜摘要"
    facts="\n".join("- "+re.sub(r"[\r\n<>]"," ",y["summary"]) for y in x["items"])
    return (f"{heading}\n\n本機模型摘要，原文為準；[閱讀 Obsidian 原文鏡像]({slug}.md)。\n\n"
            f"## 重點\n{facts}\n\n## 來源\n- Obsidian 原文 SHA-256：`{x['source_sha']}`。\n"
            f"- 本機模型：{x['model']}。\n").encode()


def publication_lane(producer):
    if producer=="model":return "summary",PAGE,"summary_inputs","openwiki-summary-receipt.json","summary"
    if producer=="extractive":return "source-extract",EXTRACT_PAGE,"source_extract_inputs","openwiki-source-extract-receipt.json","extractive"
    raise ValueError("OPENWIKI_SUMMARY_PRODUCER")


def require_lane_directory(path):
    st=path.lstat()
    if not stat.S_ISDIR(st.st_mode) or path.is_symlink():raise ValueError("OPENWIKI_SUMMARY_NAMESPACE")


def atomic_lane_write(path,raw):
    """Replace a leaf in the exact directory, never follow an alias."""
    require_lane_directory(path.parent)
    fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    name="."+path.name+"."+secrets.token_hex(16)+".pending"
    opened=False
    try:
        if path.is_symlink():raise ValueError("OPENWIKI_SUMMARY_NAMESPACE")
        tmp=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        opened=True
        with os.fdopen(tmp,"wb") as out:
            out.write(raw);out.flush();os.fsync(out.fileno())
        os.replace(name,path.name,src_dir_fd=fd,dst_dir_fd=fd)
        opened=False
        os.fsync(fd)
        if path.is_symlink() or path.read_bytes()!=raw:raise ValueError("OPENWIKI_SUMMARY_NAMESPACE")
    finally:
        if opened:os.unlink(name,dir_fd=fd)
        os.close(fd)


def marker_bytes(slug,x):
    marker={"sourceSha":x["source_sha"],"model":x["model"],"pageSha":h(render(slug,x))}
    if x.get("producer")==EXTRACTIVE_PRODUCER:marker["producer"]=EXTRACTIVE_PRODUCER
    return (dump(marker)+"\n").encode()


def receipt_pages(ready,producer):
    prefix,_,marker_dir,receipt_name,_=publication_lane(producer)
    receipt=REPO/".git"/receipt_name
    if not receipt.is_file() or receipt.is_symlink():return set()
    prior=json.loads(receipt.read_bytes())
    if type(prior) is not dict:raise ValueError("OPENWIKI_SUMMARY_RECEIPT_SCOPE")
    out=set()
    for slug,data in ready.items():
        page=f"openwiki/{prefix}-{slug}.md"
        file=REPO/page
        if producer=="extractive":
            directory=REPO/marker_dir
            marker=directory/(slug+".json")
            if directory.is_symlink() or marker.is_symlink() or not marker.is_file() or marker.read_bytes()!=marker_bytes(slug,data):continue
        if (file.is_file() and not file.is_symlink()
                and prior.get(slug)=={"render_sha":h(render(slug,data)),"page_sha":h(file.read_bytes())}):
            out.add(page)
    return out


def current_summary_pages():
    """Return exact source-current formal leaves, preferring verified model."""
    entries=json.loads((REPO/"sources/index.json").read_bytes())
    models=canonical_ready(entries)
    current=receipt_pages(models,"model")
    try:
        current |= receipt_pages(canonical_extractive_ready(entries,model_ready=models),"extractive")
    except (OSError,ValueError,KeyError,TypeError):
        # A failed independent index must never hide an otherwise valid model.
        pass
    return current


def publish(*, preserve_existing=False, producer="model"):
    if git("remote").strip():raise ValueError("OPENWIKI_SUMMARY_REMOTE_NOT_ALLOWED")
    source_index=REPO/"sources/index.json"
    entries=json.loads(source_index.read_bytes())
    prefix,page_pattern,marker_dir,receipt_name,owner=publication_lane(producer)
    ready=canonical_ready(entries) if producer=="model" else canonical_extractive_ready(entries)
    pages=REPO/"openwiki"
    snapshots=REPO/marker_dir
    snapshots.mkdir(mode=0o700,exist_ok=True)
    for directory in (pages,snapshots,REPO/".git"):require_lane_directory(directory)
    marker_targets=set()
    # A source-only marker commit advances OpenWiki's update plan even when
    # the primary mirror rendered a source change on an earlier wake.
    for slug,x in ready.items():
        f=snapshots/(slug+".json")
        raw=marker_bytes(slug,x)
        if f.is_symlink():raise ValueError("OPENWIKI_SUMMARY_NAMESPACE")
        if not f.exists() or f.read_bytes()!=raw:atomic_lane_write(f,raw)
        marker_targets.add(f"{marker_dir}/{f.name}")
    if not preserve_existing:
        for f in snapshots.glob("*.json"):
            if SLUG.fullmatch(f.stem) and f.stem not in ready:
                if f.is_symlink():raise ValueError("OPENWIKI_SUMMARY_NAMESPACE")
                f.unlink();marker_targets.add(f"{marker_dir}/{f.name}")
    receipt=REPO/".git"/receipt_name
    if receipt.is_symlink():raise ValueError("OPENWIKI_SUMMARY_RECEIPT_SCOPE")
    rec=json.loads(receipt.read_bytes()) if receipt.exists() else {}
    if type(rec) is not dict:raise ValueError("OPENWIKI_SUMMARY_RECEIPT_SCOPE")
    def is_current(slug,x):
        page=pages/f"{prefix}-{slug}.md"
        return page.is_file() and not page.is_symlink() and rec.get(slug)=={"render_sha":h(render(slug,x)),"page_sha":h(page.read_bytes())}
    changed={slug:x for slug,x in ready.items() if not is_current(slug,x)}
    stale=[f"/openwiki/{f.name}" for f in pages.glob(f"{prefix}-*.md")
           if (m:=page_pattern.fullmatch(f.name)) and m[1] not in ready]
    delete=[] if preserve_existing else stale
    marker_scope=sorted(marker_targets)
    if marker_scope:
        git("add","-A","--",*marker_scope)
        diff=git("diff","--cached","--name-only","--",*marker_scope)
        if diff:git("commit","-qm","Track private source-matched OpenWiki summaries","--",*marker_scope)
    def status(written):
        result={"written":written,"removed":len(delete),"published":len(ready),"sources":len(entries)}
        if preserve_existing:
            result["retained_stale"]=len(stale)
        return result
    if not changed and not delete:
        return status(0)
    p=subprocess.Popen([str(SETTING["node"]),str(CLI),"mcp","--host","codex"],
                       cwd=REPO,env=ENV,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        send(p,"initialize",{"protocolVersion":"2024-11-05","capabilities":{},
                "clientInfo":{"name":"private-summary-publisher","version":"1"}})
        send(p,"notifications/initialized",{},False)
        start=c(p,"begin",root=str(REPO),mode="update",language="zh-TW",force=False)
        if start["status"]=="noop":
            raise ValueError("OPENWIKI_SUMMARY_UPDATE_PLAN_NOT_ADVANCED")
        rid=start["runId"]
        plan=[{"path":f"/openwiki/{prefix}-{slug}.md","title":x["title"]+("｜來源摘錄索引" if producer=="extractive" else "｜摘要"),
               "purpose":("現行原文的來源摘錄索引（非模型摘要），不取代原文或模型摘要" if producer=="extractive" else "源自現行 Obsidian 正式筆記的本機摘要，不取代原文"),
               "seedPaths":[entries[slug]["source"],f"{marker_dir}/{slug}.json"]} for slug,x in changed.items()]
        if c(p,"submit_plan",**claim_plan(rid,"update",owner,plan,delete))["status"]!="accepted":
            raise ValueError("OPENWIKI_SUMMARY_PLAN")
        written=0
        while True:
            next_job=c(p,"next_page",runId=rid)
            if next_job["status"]=="complete":break
            job=next_job["job"]
            name=Path(job["path"]).name; m=page_pattern.fullmatch(name)
            if m is None or m[1] not in changed or job["path"]!=f"/openwiki/{name}":raise ValueError("OPENWIKI_SUMMARY_SCOPE")
            slug=m[1]; x=changed[slug]; page=pages/name
            atomic_lane_write(page,render(slug,x))
            claim={"statement":x["title"]+("的來源摘錄索引（非模型生成），完整來源與原文雜湊已核對。" if x.get("producer")==EXTRACTIVE_PRODUCER else "的模型摘要，來源與原文雜湊已核對。"),
                   "evidence":[{"resource":"repo://"+entries[slug]["source"]}]}
            if job.get("existingClaimCount",0):
                old=c(p,"inspect_page_claims",runId=rid,jobId=job["id"])
                claims=old.get("claims") or job.get("claimsRequiringAttention",[])
                if len(claims)==1:claim["id"]=claims[0].get("id") or claims[0]["claimId"]
            if c(p,"submit_page",runId=rid,jobId=job["id"],claims=[claim])["status"]!="complete":
                raise ValueError("OPENWIKI_SUMMARY_PAGE_REJECTED")
            written+=1
        if c(p,"finish",runId=rid)["status"]!="complete":raise ValueError("OPENWIKI_SUMMARY_NOT_PUBLISHED")
        assert written==len(changed) and all(not (REPO/x.lstrip("/")).exists() for x in delete)
        now={slug:{"render_sha":h(render(slug,x)),
                   "page_sha":h((pages/f"{prefix}-{slug}.md").read_bytes())} for slug,x in ready.items()}
        if preserve_existing:
            now=rec|now
        atomic_lane_write(receipt,(dump(now)+"\n").encode())
        return status(written)
    finally:
        p.terminate()
        p.wait(timeout=12)


if __name__=="__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preserve-existing",action="store_true",
        help="Retain inaccessible stale leaves; use only with verified formal reader freshness guard.")
    parser.add_argument("--source-extractive",action="store_true",
        help="Publish only the separate current source-extract index; never replace a model summary.")
    args=parser.parse_args()
    with (LIVE/(REPO.name+".lock")).open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        res=publish(preserve_existing=args.preserve_existing,producer="extractive" if args.source_extractive else "model")
        print(dump(res),flush=True)
