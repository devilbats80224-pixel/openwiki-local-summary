"""Exact local source-span reading index, not an inferred/model summary.

Every source character belongs to a checked unit; only complete safe literal
units or explicitly labelled sentence excerpts are displayed, other content
is represented by an original-source reference. Evidence stays in the
verified immutable source, addressed by offsets and SHA, not another copy.
"""
from hashlib import sha256
import json
import re

PRODUCER="source-extractive-v1"
SECRET=re.compile(r"(?i)-----BEGIN [^\n]{0,40}PRIVATE KEY-----|\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bAIza[A-Za-z0-9_-]{30,}")
FENCE=re.compile(r" {0,3}(`{3,}|~{3,})(.*)$")
HEADING=re.compile(r" {0,3}#{1,6}[ \t]+\S")
ANCHOR=re.compile(r"^\*\*現行狀態｜[^*]{1,70}\*\*[：:]")
LIST=re.compile(r"\s*(?:[-+*]|\d+[.)])[ \t]+\S")
REFERENCE=re.compile(r"https?://|[<>]|^\s*\||\t|^ {4}|^\s*>",re.I)
ACTION=re.compile(r"(?i)(?:\bActions(?:[ \t]+run)?[ \t#:]+|/actions/runs/)([0-9]{5,16})(?![0-9])")
SENTENCE=re.compile(r"^(.{4,145}?[。！？!?](?:[」』”])?)(?=\s|$|[^\r\n])")
def h(b):return sha256(b).hexdigest()

def _units(text):
    """Partition source into exact nonoverlapping physical units."""
    lines=text.splitlines(keepends=True);offset=0;i=0
    while i<len(lines):
        start=i;line=lines[i];bare=line.rstrip("\r\n");token=FENCE.match(bare)
        if token:
            fence=token[1];i+=1
            while i<len(lines):
                end=FENCE.match(lines[i].rstrip("\r\n"));i+=1
                if end and end[1][0]==fence[0] and len(end[1])>=len(fence) and not end[2].strip():break
            kind="reference"
        elif "<!--" in line:
            i+=1
            if "-->" not in line[line.find("<!--")+4:]:
                while i<len(lines):
                    end="-->" in lines[i];i+=1
                    if end:break
            kind="reference"
        elif re.match(r" {0,3}<[/!?A-Za-z]",bare):
            # HTML is not prose. An opening element is kept as one
            # reference through its closing element (or EOF if damaged).
            tag=re.match(r" {0,3}<([A-Za-z][A-Za-z0-9:-]*)(?=[ \t]|/?>)",bare)
            i+=1
            if tag and tag[1].lower() not in {"br","hr","img","meta","link","input","wbr","area","base","embed","param","source","track","col"} and not re.search(r"/\s*>\s*$",bare) and not re.search(r"</"+re.escape(tag[1])+r"\s*>",bare,re.I):
                while i<len(lines):
                    end=re.search(r"</"+re.escape(tag[1])+r"\s*>",lines[i],re.I);i+=1
                    if end:break
            kind="reference"
        elif not line.strip():
            i+=1
            while i<len(lines) and not lines[i].strip():i+=1
            kind="space"
        elif HEADING.match(bare):i+=1;kind="heading"
        elif ANCHOR.match(bare):i+=1;kind="prose"
        elif REFERENCE.search(bare) or LIST.match(bare):
            i+=1
            # Keep list continuation together; do not split a sentence from
            # its indented qualifications or following code block.
            if LIST.match(bare):
                while i<len(lines) and lines[i].strip() and re.match(r" {2,}\S",lines[i]) and not LIST.match(lines[i]) and not FENCE.match(lines[i].rstrip("\r\n")):i+=1
            kind="prose"
        else:
            i+=1
            while i<len(lines):
                other=lines[i].rstrip("\r\n")
                if not other.strip() or FENCE.match(other) or HEADING.match(other) or ANCHOR.match(other) or LIST.match(other) or REFERENCE.search(other):break
                i+=1
            kind="prose"
        exact="".join(lines[start:i]);end=offset+len(exact)
        yield offset,end,kind,exact
        offset=end

def extractive_record(slug,item,text):
    if (not re.fullmatch(r"[a-f0-9]{16}",slug) or type(text)is not str
        or item["source"]!=f"sources/{slug}.md" or h(text.encode())!=item["sha256"]
        or SECRET.search(text)):
        raise ValueError("OPENWIKI_EXTRACTIVE_SOURCE_UNVERIFIED")
    units=[];next_at=0;byte_at=0;line=1
    for start,end,kind,exact in _units(text):
        if start!=next_at or exact!=text[start:end] or end<=start:raise ValueError("OPENWIKI_EXTRACTIVE_COVERAGE")
        literal=exact.strip();raw=exact.encode("utf-8");byte_end=byte_at+len(raw)
        row=dict(start=start,end=end,byte_start=byte_at,byte_end=byte_end,sha256=h(raw),
                                      line=line,kind=kind,anchor=bool(ANCHOR.match(literal)))
        # Source is authoritative: don't paraphrase, normalize away a
        # qualifier, sanitize a URL into a different link, or truncate a
        # sentence. Long prose may show an explicitly labelled complete
        # opening sentence; the full unit remains exactly addressable.
        if kind!="space":
            if kind=="reference" or REFERENCE.search(literal) or "\n" in literal or "\r" in literal:
                row["kind"]="reference"
            elif 1<=len(literal)<=145:
                row["text"]=literal
            else:
                match=SENTENCE.match(literal)
                if match and kind=="prose":row.update(kind="excerpt",text=match[1])
                else:row["kind"]="reference"
        units.append(row);next_at=end;byte_at=byte_end;line+=len(exact.splitlines())
    if next_at!=len(text) or byte_at!=len(text.encode("utf-8")) or not any(u["kind"]!="space" for u in units):raise ValueError("OPENWIKI_EXTRACTIVE_COVERAGE")
    actions=[];seen=set()
    for match in ACTION.finditer(text):
        if match[1] not in seen:
            seen.add(match[1]);actions.append(dict(number=match[1],start=match.start(),end=match.end(),sha256=h(match[0].encode())))
    return dict(version=1,producer=PRODUCER,model=None,slug=slug,title=item["title"],
                source_sha=item["sha256"],units=units,action_references=actions)

def validate_extractive_record(value,slug,item,text):
    try:return type(value)is dict and json.dumps(value,sort_keys=True,ensure_ascii=False)==json.dumps(extractive_record(slug,item,text),sort_keys=True,ensure_ascii=False)
    except (ValueError,KeyError,TypeError):return False

def escape_literal(s):
    # No active link, HTML, or Markdown directive supplied by the source.
    s=s.replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")
    return re.sub(r"([\\`*_{}\[\]()#+.!|~-])",r"\\\1",s)

def render_extractive(slug,x):
    title=escape_literal(x["title"]);lines=[f"# {title}｜來源摘錄索引", "",
        f"本機來源摘錄索引（非模型生成），未改寫或推論事實；[閱讀 Obsidian 完整原文鏡像]({slug}.md)。", "",
        "## 原文摘錄與位置", ""]
    refs=[];representative=False
    def flush():
        if refs:
            first,last=refs[0],refs[-1]
            lines.append(f"- 其餘 {len(refs)} 個完整原文單元（第 {first[1]['line']}–{last[1]['line']} 行間；原文區段索引已核對）")
            refs.clear()
    for n,u in enumerate(x["units"],1):
        if u["kind"]=="space":continue
        if u["kind"]=="heading":
            flush();representative=False
            lines.append(f"- {escape_literal(u['text'])}（原文行 {u['line']}）")
            continue
        if u["anchor"]:
            if u["kind"]=="reference":
                lines.append(f"- 現行狀態標記（第 {u['line']} 行；完整原文區段 {n}）")
            else:
                label="標記摘句；完整原文" if u["kind"]=="excerpt" else "現行狀態原文"
                lines.append(f"- {escape_literal(u['text'])}（{label}行 {u['line']}）")
            representative=True
            continue
        if u["kind"] in ("prose","excerpt") and not representative:
            label="摘句；完整原文" if u["kind"]=="excerpt" else "代表性逐字摘錄；原文"
            lines.append(f"- {escape_literal(u['text'])}（{label}行 {u['line']}）");representative=True
        else:refs.append((n,u))
    flush()
    if x["action_references"]:
        lines.extend(["","## 原文直接提及的 GitHub Actions 執行編號（不代表已成功）", "- "+ "、".join(q["number"] for q in x["action_references"])])
    lines.extend(["","## 來源",f"- Obsidian 原文 SHA-256：`{x['source_sha']}`。",
        f"- 來源索引方式：{PRODUCER}；全部 {len(x['units'])} 個位置單元逐一核對，非模型摘要。",""])
    return "\n".join(lines).encode()
