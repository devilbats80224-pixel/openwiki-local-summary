"""Extend only the exact OpenWiki page allowlist, without broadening tool privileges."""
import argparse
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
