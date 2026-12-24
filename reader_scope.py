"""Extend only the exact OpenWiki page allowlist, without broadening tool privileges."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
import re

OLD=r"^openwiki/(?:quickstart|[0-9a-f]{16})\.md$"
NEW=r"^openwiki/(?:quickstart|(?:(?:summary|source-extract)-)?[0-9a-f]{16})\.md$"


def adjust(data):
    original=data.decode("utf-8")
    if original.count(OLD)!=1 or NEW in original:
        raise ValueError("OPENWIKI_SUMMARY_READER_BASE_MISMATCH")
    assert re.fullmatch(NEW,"openwiki/summary-aabbccddeeff0011.md")
    return original.replace(OLD,NEW,1).encode()


def _summary_leaf(value):
    if type(value) is not str:
        raise ValueError("OPENWIKI_READER_UNKNOWN_REF")
    path=value.split("#",1)[0]
    match=re.fullmatch(r"/?(?:openwiki/)?((?:summary|source-extract)-[0-9a-f]{16}\.md)",path)
    if not match and re.search(r"(?:^|/)(?:summary|source-extract)-",path):raise ValueError("OPENWIKI_READER_UNKNOWN_REF")
    return "openwiki/"+match[1] if match else None


def guard_call(call, operation, args, current):
    """Filter only summary reads/result refs against the authoritative live receipt.

    The paired formal launch wrapper must rebuild any duplicate MCP text from
    this guarded result, never forward the old envelope or its unfiltered text.
    The callback uses pinned formal settings and does not consult another index.
    """
    if type(args) is not dict or operation not in ("read","search"):
        raise ValueError("OPENWIKI_READER_SCOPE")
    def verified():
        try:
            pages=current()
            return pages if type(pages) is set else set()
        except (OSError, ValueError, KeyError, TypeError):
            # A broken freshness receipt must withhold summaries, not raw notes.
            return set()

    if operation=="read":
        page=args.get("page")
        if type(page) is not str or not re.fullmatch(NEW,page):
            raise ValueError("OPENWIKI_READER_SCOPE")
        checked=_summary_leaf(page)
        if checked and checked not in verified():
            return {"status":"withheld_stale_summary"}
        result=call(operation,args)
        if checked and checked not in verified():
            return {"status":"withheld_stale_summary"}
        return result
    before=verified()
    result=call(operation,args)
    if type(result) is not dict or set(result)!={"results"} or type(result["results"]) is not list:
        raise ValueError("OPENWIKI_READER_UNKNOWN_RESULT")
    after=verified()
    permitted=before & after
    filtered=[]
    for row in result["results"]:
        if (type(row) is not dict or set(row)!={"kind","ref","content"}
                or type(row["ref"]) is not list or not row["ref"]):
            raise ValueError("OPENWIKI_READER_UNKNOWN_RESULT")
        pages=[_summary_leaf(ref) for ref in row["ref"]]
        if any(path and path not in permitted for path in pages):
            continue
        filtered.append(row)
    return {"results":filtered}


def guarded_mcp_result(tool, args, native_call, current):
    """Rebuild both MCP result surfaces; do not leak the unfiltered text copy."""
    if tool not in ("openwiki_read","openwiki_search"):
        raise ValueError("OPENWIKI_READER_SCOPE")

    def call(_, requested):
        result=native_call(tool,requested)
        if type(result) is not dict or result.get("isError"):
            raise ValueError("OPENWIKI_READER_NATIVE_CALL")
        data=result.get("structuredContent")
        if data is None:
            content=result.get("content")
            if (type(content) is not list or len(content)!=1 or type(content[0]) is not dict
                    or content[0].get("type")!="text" or type(content[0].get("text")) is not str):
                raise ValueError("OPENWIKI_READER_UNKNOWN_RESULT")
            data=json.loads(content[0]["text"])
        return data

    guarded=guard_call(call,tool.removeprefix("openwiki_"),args,current)
    return {"structuredContent":guarded,
            "content":[{"type":"text","text":json.dumps(guarded,ensure_ascii=False,sort_keys=True)}]}


def bind_stock_reader(data, base_sha, release):
    """Prepare, but never install, a wrapper from the exact reviewed stock bytes."""
    if sha256(data).hexdigest()!=base_sha:
        raise ValueError("OPENWIKI_SUMMARY_READER_HASH")
    if not release.is_absolute():
        raise ValueError("OPENWIKI_SUMMARY_RELEASE_PATH")
    source=data.decode("utf-8")
    point="child=subprocess.Popen("
    call="            q['params']['arguments']={**args,'root':str(repo)}"
    if source.count(point)!=1 or source.count(call)!=1:
        raise ValueError("OPENWIKI_SUMMARY_READER_STOCK_MISMATCH")
    init=(
        "from runpy import run_path\n"
        f"summary_release=Path({str(release)!r})\n"
        "reader_guard=run_path(str(summary_release/'reader_scope.py'))['guarded_mcp_result']\n"
        "summary_pub=run_path(str(summary_release/'publish.py'))\n"
        "if summary_pub['REPO'] != repo:\n"
        "    raise ValueError('OPENWIKI_SUMMARY_MIRROR_MISMATCH')\n"
        "summary_current=summary_pub['current_summary_pages']\n"
    )
    lane="""            if 'id' not in q:continue
            def native_call(name, requested):
                native_q={**q,'params':{**params,'name':name,'arguments':{**requested,'root':str(repo)}}}
                send(child.stdin,native_q)
                response=json.loads(child.stdout.readline())
                if response.get('id')!=q['id'] or 'error' in response:
                    raise ValueError('OPENWIKI_SUMMARY_NATIVE_RPC')
                return response['result']
            try:
                response={'jsonrpc':'2.0','id':q['id'],
                          'result':reader_guard(params['name'],args,native_call,summary_current)}
            except Exception:
                response={'jsonrpc':'2.0','id':q['id'],'error':{
                    'code':-32603,'message':'Cannot establish current OpenWiki content for this request'}}
            send(sys.stdout,response)
            continue"""
    output=source.replace(point,init+point,1).replace(call,lane,1)
    compile(output,"openwiki-bound-stock-reader","exec")
    return output.encode()


# Exact deployed launcher anchors. No authority, mirror path, release path,
# native command, allowed operations or freshness guard is altered.
LIFETIME_LOCK = """lock=(here/(repo.name+'.lock')).open('a')
for retry in range(30):
    try:
        fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
        break
    except BlockingIOError:
        time.sleep(0.1)
else:
    raise RuntimeError('OpenWiki index is refreshing')
assert (repo/'openwiki/quickstart.md').is_file()
"""
QUERY_RESPONSE = """            try:
                response={'jsonrpc':'2.0','id':q['id'],
                          'result':reader_guard(params['name'],args,native_call,summary_current)}
            except Exception:
                response={'jsonrpc':'2.0','id':q['id'],'error':{
                    'code':-32603,'message':'Cannot establish current OpenWiki content for this request'}}
            send(sys.stdout,response)
            continue"""
QUERY_LOCK = """            with (here/(repo.name+'.lock')).open('a') as query_lock:
                for retry in range(30):
                    try:
                        fcntl.flock(query_lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        time.sleep(0.1)
                else:
                    send(sys.stdout,{'jsonrpc':'2.0','id':q['id'],'error':{
                        'code':-32001,'message':'OpenWiki index is refreshing; retry the request'}})
                    continue
                try:
                    assert (repo/'openwiki/quickstart.md').is_file()
                    response={'jsonrpc':'2.0','id':q['id'],
                              'result':reader_guard(params['name'],args,native_call,summary_current)}
                except Exception:
                    response={'jsonrpc':'2.0','id':q['id'],'error':{
                        'code':-32603,'message':'Cannot establish current OpenWiki content for this request'}}
                send(sys.stdout,response)
            continue"""


def scope_bound_reader_lock(data, base_sha):
    """Stage only a hash-pinned already guarded native MCP wrapper.

    Never install here. A per-request shared flock spans current-source checks,
    native retrieval, filtering and sending the guarded result. Its descriptor
    closes on every path, even an exception or failed stdout write. Writer
    ownership continues to use the same existing lock file and exclusive flock.
    """
    if sha256(data).hexdigest()!=base_sha:
        raise ValueError('OPENWIKI_SUMMARY_READER_HASH')
    source=data.decode('utf-8')
    if (source.count(LIFETIME_LOCK)!=1 or source.count(QUERY_RESPONSE)!=1
            or QUERY_LOCK in source or source.count('fcntl.flock(')!=1):
        raise ValueError('OPENWIKI_QUERY_LOCK_STOCK_MISMATCH')
    output=source.replace(LIFETIME_LOCK,'',1).replace(QUERY_RESPONSE,QUERY_LOCK,1)
    compile(output,'openwiki-query-scoped-reader','exec')
    return output.encode()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("reader",type=Path)
    p.add_argument("base_sha")
    p.add_argument("output",type=Path)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--bind-stock-release",type=Path)
    mode.add_argument("--scope-bound-query-lock",action="store_true")
    a=p.parse_args()
    old=a.reader.read_bytes()
    if sha256(old).hexdigest()!=a.base_sha:raise ValueError("OPENWIKI_SUMMARY_READER_HASH")
    if a.scope_bound_query_lock:
        new=scope_bound_reader_lock(old,a.base_sha)
    elif a.bind_stock_release:
        new=bind_stock_reader(old,a.base_sha,a.bind_stock_release)
    else:
        new=adjust(old)
    compile(new,str(a.reader),"exec")
    with a.output.open("xb") as f:f.write(new)
    print(sha256(new).hexdigest())


if __name__=="__main__":
    main()
