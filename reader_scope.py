"""Extend only the exact OpenWiki page allowlist, without broadening tool privileges."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
import re

OLD=r"^openwiki/(?:quickstart|[0-9a-f]{16})\.md$"
NEW=r"^openwiki/(?:quickstart|(?:summary-)?[0-9a-f]{16})\.md$"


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
    match=re.fullmatch(r"/?(?:openwiki/)?(summary-[0-9a-f]{16}\.md)",path)
    return "openwiki/"+match[1] if match else None


def guard_call(call, operation, args, current):
    """Filter only summary reads/result refs against the authoritative live receipt.

    The paired formal launch wrapper must rebuild any duplicate MCP text from
    this guarded result, never forward the old envelope or its unfiltered text.
    The callback uses pinned formal settings and does not consult another index.
    """
    if type(args) is not dict or operation not in ("read","search"):
        raise ValueError("OPENWIKI_READER_SCOPE")
    before=current()
    if operation=="read":
        page=args.get("page")
        if type(page) is not str or not re.fullmatch(NEW,page):
            raise ValueError("OPENWIKI_READER_SCOPE")
        checked=_summary_leaf(page)
        if checked and checked not in before:
            return {"status":"withheld_stale_summary"}
        result=call(operation,args)
        if checked and checked not in current():
            return {"status":"withheld_stale_summary"}
        return result
    result=call(operation,args)
    if type(result) is not dict or set(result)!={"results"} or type(result["results"]) is not list:
        raise ValueError("OPENWIKI_READER_UNKNOWN_RESULT")
    after=current()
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


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("reader",type=Path)
    p.add_argument("base_sha")
    p.add_argument("output",type=Path)
    a=p.parse_args()
    old=a.reader.read_bytes()
    if sha256(old).hexdigest()!=a.base_sha:raise ValueError("OPENWIKI_SUMMARY_READER_HASH")
    new=adjust(old)
    compile(new,str(a.reader),"exec")
    with a.output.open("xb") as f:f.write(new)
    print(sha256(new).hexdigest())


if __name__=="__main__":
    main()
