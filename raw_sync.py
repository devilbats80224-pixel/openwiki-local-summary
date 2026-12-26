from pathlib import Path
import json, os, subprocess, sys, select
from runpy import run_path
CODE=Path(__file__).resolve().parent
settings=run_path(str(CODE/"settings.py"))["current"](CODE)
claim_plan=run_path(str(CODE/"claim_plan.py"))["claim_plan_args"]
root=settings["serving"]
import hashlib
import fcntl
import re
import posixpath
import unicodedata
from urllib.parse import quote, unquote, urlsplit
fixture=root/'obsidian-mirror-wiki'
cli=root/'cli/node_modules/openwiki/dist/cli/cli.js'
env={'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':str(root/'fake-home'),'OPENWIKI_CONFIG_DIR':str(root/'config'),'OPENWIKI_TELEMETRY_DISABLED':'1','DO_NOT_TRACK':'1','LANGSMITH_TRACING':'false'}
fixture.mkdir(exist_ok=True)
p=subprocess.Popen([str(settings["node"]),str(cli),'mcp','--host','codex'],cwd=fixture,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,bufsize=1)
seq=0
def send(method,params,reply=True):
    global seq
    seq+=1
    q={'jsonrpc':'2.0','method':method,'params':params}
    if reply:q['id']=seq
    p.stdin.write(json.dumps(q)+'\n');p.stdin.flush()
    if not reply:return
    if not select.select([p.stdout],[],[],20)[0]:raise TimeoutError(method)
    raw=p.stdout.readline()
    if not raw:raise RuntimeError('MCP closed: '+method)
    a=json.loads(raw)
    if 'error' in a: raise RuntimeError(a)
    return a['result']
def call(n,**v):
    result=send('tools/call',{'name':'openwiki_'+n,'arguments':v})
    if result.get('isError'):raise ValueError(result)
    d=result.get('structuredContent')
    return d if d is not None else json.loads(result['content'][0]['text'])

def git(*args, **kw):
    return subprocess.check_output(['git','-C',str(fixture),'-c','user.name=OpenWiki local','-c','user.email=local@example.invalid','-c','core.hooksPath=/dev/null',*args],text=True,**kw)
def connect():
    send('initialize',{'protocolVersion':'2024-11-05','capabilities':{},'clientInfo':{'name':'obsidian-readback','version':'1'}})
    send('notifications/initialized',{},False)
# Match the ordinary inline note links used by the vault. Leave images,
# reference links, escaped syntax, code spans/blocks and external links alone.
_INLINE = re.compile(
    r"(?P<code>(?P<ticks>`+)[^\n]*?(?P=ticks)(?!`))"
    r"|(?<![!\\])\[(?P<label>[^\[\]\n]+)\]\((?P<href>[^\s()]+)\)"
)

# Match native OpenWiki 0.9's plain ATX heading-anchor rules. Only
# rewrite a uniquely identifiable existing heading; unknown, duplicate,
# line/custom anchors and markup-bearing headings remain unchanged.
_JS_SPACE="\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
def heading_slug(text):
    return "".join("-" if c in _JS_SPACE else c for c in text.strip(_JS_SPACE).lower()
                   if c in _JS_SPACE or c in "_-" or unicodedata.category(c)[0] in "LMN")

def unique_heading_anchors(text, title):
    headings=[title]
    fence=None
    for line in text.splitlines():
        marker=re.match(r"^\s*(`{3,}|~{3,})(.*)$",line)
        if marker:
            if fence is None:fence=marker[1]
            elif marker[1][0]==fence[0] and len(marker[1])>=len(fence) and not marker[2].strip():fence=None
            continue
        if fence:continue
        m=re.fullmatch(r"#{1,6}\s+(.+?)\s*#*\s*",line)
        if m:headings.append(m[1])
    slugs=[heading_slug(h) for h in headings]
    # Native duplicate suffix assignment is per *base*. A heading whose
    # own base ends in "-1" may collide with an earlier duplicate's
    # generated anchor, even though that base itself occurs only once.
    counts={};assigned=[]
    for slug in slugs:
        count=counts.get(slug,0)
        assigned.append(slug if not count else f"{slug}-{count}" if slug else "")
        counts[slug]=count+1
    return {h:slug for h,slug,actual in zip(headings,slugs,assigned)
            if slug and counts[slug]==1 and assigned.count(actual)==1
            and not re.search(r"[`*_<>&\[\]\\]",h) and h.count("#")==0}

def existing_heading_fragment(fragment, anchors):
    try:
        if re.search(r"%(?![0-9a-fA-F]{2})",fragment):return fragment
        decoded=unquote(fragment,errors="strict")
    except (ValueError,UnicodeError):return fragment
    if re.fullmatch(r"L[0-9]+(?:C[0-9]+)?(?:-L[0-9]+(?:C[0-9]+)?)?",decoded):return fragment
    if decoded in anchors.values():return fragment
    return quote(anchors[decoded]) if decoded in anchors else fragment

def relative_note_links(raw, origin, by_path, by_heading=None):
    fence=None
    def link(match):
        if match.group("code"):
            return match[0]
        href=match.group("href")
        try:
            uri=urlsplit(href)
            if uri.scheme or uri.netloc or uri.query or not uri.path:
                return match[0]
            path=unquote(uri.path,errors="strict")
        except (UnicodeError, ValueError):
            return match[0]
        if path.startswith("/") or not path.endswith(".md") or any(ord(c)<32 or c=="\\" for c in path):
            return match[0]
        resolved=posixpath.normpath(posixpath.join(posixpath.dirname(origin),path))
        target=by_path.get(resolved)
        if target is None:
            return match[0]
        _, sep, fragment=href.partition("#")
        if sep and by_heading is not None:fragment=existing_heading_fragment(fragment,by_heading.get(target,{}))
        return f"[{match.group('label')}]({target}.md{sep}{fragment})"
    result=[]
    for line in raw.splitlines(keepends=True):
        marker=re.match(r"^ {0,3}(`{3,}|~{3,})([^\r\n]*)",line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence=None
            result.append(line)
        elif marker:
            fence=marker[1]
            result.append(line)
        elif line.startswith(("    ","\t")):
            result.append(line)
        else:
            result.append(_INLINE.sub(link,line))
    return "".join(result)

def source_has_conflict(body):
    # Fence detection applies only before a potential conflict starts: real
    # conflicting branches can themselves insert/delete unbalanced fences.
    fence = None
    width = separator = 0
    for line in body.splitlines():
        if width:
            if line.rstrip() == '=' * width:
                separator = width
            elif separator and re.fullmatch('>' * width + r'[ \t]+\S.*', line):
                return True
            elif (m := re.fullmatch(r'(<{3,})[ \t]+\S.*', line)):
                width, separator = len(m[1]), 0
            continue
        if (m := re.fullmatch(r' {0,3}(`{3,}|~{3,})(.*)', line)):
            delimiter, tail = m.groups()
            if fence:
                if delimiter[0] == fence[0] and len(delimiter) >= len(fence) and not tail.strip():
                    fence = None
            elif delimiter[0] == '~' or '`' not in tail:
                fence = delimiter
            continue
        if not fence and (m := re.fullmatch(r'(<{3,})[ \t]+\S.*', line)):
            width = len(m[1])
    return False


def source_batch(source):
    def assert_merged():
        # A Git failure is not equivalent to an empty unmerged list.
        pending = subprocess.check_output(
            ['git','-C',str(source),'ls-files','-u','-z','--','.'],
            stderr=subprocess.PIPE,
        )
        if pending:
            raise ValueError('OPENWIKI_RAW_SOURCE_CONFLICT: unmerged curated source')
    assert_merged()
    batch = []
    for f in sorted(source.rglob('*.md')):
        assert not f.is_symlink() and f.resolve().is_relative_to(source)
        raw = f.read_bytes()
        body = raw.decode('utf-8')
        if source_has_conflict(body):
            raise ValueError('OPENWIKI_RAW_SOURCE_CONFLICT: conflict markers in curated source')
        batch.append((f, raw, body))
    assert_merged()
    return batch


def main():
    if len(sys.argv)>1 and sys.argv[1]=='query':
        connect()
        for q in sys.argv[2:]:
            print(json.dumps({'q':q,'result':call('search',root=str(fixture),query=q,limit=3)},ensure_ascii=False))
        return
    source=settings["source"]
    assert source.is_dir() and source.resolve()==source
    assert root.is_dir() and root.resolve()==root and source.stat().st_dev==root.stat().st_dev
    batch = source_batch(source)
    connect()
    (fixture/'sources').mkdir(exist_ok=True)
    init=not (fixture/'.git').exists()
    if init:git('init','-q')
    exclude=fixture/'.git/info/exclude'
    rules=exclude.read_text() if exclude.exists() else ''
    if '/AGENTS.md' not in rules:
        exclude.write_text(rules+'\n/AGENTS.md\n/.github/\n')
    assert not git('remote').strip()
    # A one-time actual producer policy source revision lets native begin
    # invalidate a persisted pre-split queue through its supported source
    # fingerprint. Never edit OpenWiki's run/Claims/metadata directly.
    marker=fixture/'openwiki-adapter-policy.json'
    version=b'{"policy":"scoped-claims-v1","schema":1}\n'
    if marker.exists():
        if marker.is_symlink() or marker.read_bytes()!=version:raise ValueError('OPENWIKI_ADAPTER_POLICY_CONFLICT')
    else:
        with marker.open('xb') as out:out.write(version)
    git('add','--',marker.name)
    if git('diff','--cached','--name-only','--',marker.name).strip():
        git('commit','-qm','Record scoped OpenWiki adapter policy','--',marker.name)
    render_marker=fixture/'openwiki-raw-render-policy.json'
    render_policy=b'{"policy":"relative-source-links-v1","schema":1}\n'
    if render_marker.exists():
        if render_marker.is_symlink() or render_marker.read_bytes()!=render_policy:
            raise ValueError('OPENWIKI_RAW_RENDER_POLICY_CONFLICT')
    else:
        with render_marker.open('xb') as out:out.write(render_policy)
    git('add','--',render_marker.name)
    policy_changed=bool(git('diff','--cached','--name-only','--',render_marker.name).strip())
    if policy_changed:
        git('commit','-qm','Record native raw-link policy','--',render_marker.name)
    anchor_marker=fixture/'openwiki-heading-link-policy.json'
    anchor_policy=b'{"policy":"unique-native-heading-fragments-v1","schema":1}\n'
    if anchor_marker.exists():
        if anchor_marker.is_symlink() or anchor_marker.read_bytes()!=anchor_policy:
            raise ValueError('OPENWIKI_HEADING_LINK_POLICY_CONFLICT')
    else:
        with anchor_marker.open('xb') as out:out.write(anchor_policy)
    git('add','--',anchor_marker.name)
    anchor_changed=bool(git('diff','--cached','--name-only','--',anchor_marker.name).strip())
    if anchor_changed:git('commit','-qm','Record native heading link policy','--',anchor_marker.name)
    policy_changed=policy_changed or anchor_changed
    meta={}
    for f,raw,body in batch:
        rel=f.relative_to(source).as_posix()
        slug=hashlib.sha256(rel.encode()).hexdigest()[:16]
        if re.search(r'-----BEGIN [^-\n]*PRIVATE KEY-----|\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}',body):
            raise ValueError('Credential pattern found; stop before mirroring')
        sp=f'sources/{slug}.md'
        meta[slug]={'title':f.stem,'source':sp,'path':rel,'sha256':hashlib.sha256(raw).hexdigest()}
        copy=fixture/sp
        if not copy.exists() or copy.read_bytes()!=raw:copy.write_bytes(raw)
    assert meta
    m=fixture/'sources/index.json'
    data=json.dumps(meta,ensure_ascii=False,indent=2)+'\n'
    if not m.exists() or m.read_text()!=data:m.write_text(data)
    # Remove stale mirror snapshots, never anything outside this private subtree.
    for old in (fixture/'sources').glob('*.md'):
        if old.stem not in meta:old.unlink()
    git('add','-A','--','sources')
    diff=git('diff','--cached','--name-only','--','sources').splitlines()
    if diff:git('commit','-qm','Snapshot formal Obsidian notes')
    # Exact target headings from the unchanged mirrored source snapshots.
    # The displayed page always prepends its title; include it in collision checks.
    def source_body(ref):
        return re.sub(r'\A\s*---\s*\n.*?\n---\s*\n','',(fixture/ref).read_text(),count=1,flags=re.S)
    by_heading={slug:unique_heading_anchors(source_body(x['source']),x['title']) for slug,x in meta.items()}
    def render(t,ref):
        if ref.endswith('.json'):
            body='\n'.join(f"- [{x['title']}]({slug}.md)" for slug,x in meta.items())
        else:
            slug=Path(ref).stem
            x=meta[slug]
            raw=source_body(ref)
            lookup={v['title']:k for k,v in meta.items()}
            lookup.update({v['path'].removesuffix('.md'):k for k,v in meta.items()})
            def wiki_link(m):
                value=m.group(1)
                term,sep,alias=value.partition('|')
                stem,_,heading=term.partition('#')
                slug=lookup.get(stem) or lookup.get(Path(stem).stem)
                label=alias if sep else term
                if slug and not any(c in label for c in '[]\n'):
                    dest=slug+'.md'
                    if heading: dest+='#'+existing_heading_fragment(quote(heading),by_heading.get(slug,{}))
                    return f'[{label}]({dest})'
                return label
            raw=relative_note_links(raw,x['path'],{v['path']:k for k,v in meta.items()},by_heading)
            raw=re.sub(r'\[\[([^\]\n]+)\]\]',wiki_link,raw)
            body=f"Obsidian 正本：{x['path']}\n\n"+raw
        return f'# {t}\n\n{body}\n'.encode('utf-8')
    all_pages={'/openwiki/quickstart.md':('正式筆記目錄','sources/index.json')}
    all_pages.update({f"/openwiki/{slug}.md":(x["title"],x["source"]) for slug,x in meta.items()})
    rendered={page:render(*facts) for page,facts in all_pages.items()}
    # Persist the desired per-page output separately: native OpenWiki adds
    # its own annotations/frontmatter to the served pages on publication.
    render_receipt=root/(fixture.name+'.raw-render.json')
    try:
        previous=json.loads(render_receipt.read_text()) if render_receipt.is_file() else {}
    except (UnicodeError, ValueError):
        previous={}
    fingerprints={page:hashlib.sha256(data).hexdigest() for page,data in rendered.items()}
    stale={page for page,digest in fingerprints.items()
           if not isinstance(previous,dict) or previous.get(page)!=digest
           or not (fixture/page.lstrip("/")).is_file()}
    render_rev='normalized-markdown-v4-heading-fragments'
    success=root/(fixture.name+'.receipt')
    head=git('rev-parse','HEAD').strip()
    stamp=render_rev+' '+head+'\n'
    artifact_ok=(fixture/'openwiki/quickstart.md').exists() and all((fixture/f'openwiki/{slug}.md').exists() for slug in meta)
    if success.exists() and success.read_text()==stamp and artifact_ok and not stale:
        print('OPENWIKI_OBSIDIAN_NO_CHANGE',len(meta));return
    rebuild=not artifact_ok or (bool(stale) and not diff and not policy_changed and success.exists() and success.read_text().startswith(render_rev+' '))
    mode='init' if rebuild else 'update'
    start=call('begin',root=str(fixture),mode=mode,language='zh-TW',force=rebuild)
    if start['status']=='noop':
        if stale:raise ValueError('OPENWIKI_RAW_STALE_ON_NATIVE_NOOP')
        success.write_text(stamp)
        print('OPENWIKI_OBSIDIAN_NO_CHANGE',len(meta));return
    rid=start['runId']
    pages={'/openwiki/quickstart.md':('正式筆記目錄','sources/index.json')}
    changed=set(diff)|set(start.get('changedPaths',[]))
    for slug,x in meta.items():
        page=f'/openwiki/{slug}.md'
        if mode=='init' or page in stale or x['source'] in changed or page in start.get('claimIssuePages',[]):
            pages[page]=(x['title'],x['source'])
    deletes=[f'/openwiki/{p.stem}' + '.md' for p in (fixture/'openwiki').glob('*.md')
             if re.fullmatch('[a-f0-9]{16}',p.stem) and p.stem not in meta]
    plan=[{'path':page,'title':t,'purpose':'唯讀鏡像與可驗證來源','seedPaths':[ref]} for page,(t,ref) in pages.items()]
    ok=call('submit_plan',**claim_plan(rid,mode,'raw',plan,deletes))
    assert ok['status']=='accepted',ok
    done=[]
    while True:
        n=call('next_page',runId=rid)
        if n['status']=='complete':break
        job=n['job']
        page=job['path']
        if page not in pages:raise ValueError("OPENWIKI_RAW_SCOPE")
        t,ref=pages[page]
        dest=fixture/page.lstrip('/')
        dest.parent.mkdir(exist_ok=True)
        # Markdown search index stores the original content without LLM summarization.
        dest.write_bytes(rendered[page])
        report=call('inspect_page_claims',runId=rid,jobId=job['id']) if job.get('existingClaimCount',0) else {}
        oldids=[x.get('id') or x.get('claimId') for x in (report.get('claims') or job.get('claimsRequiringAttention',[]))]
        claim={'statement':f'{t}的來源為 {ref}。','evidence':[{'resource':'repo://'+ref}]}
        if oldids and oldids[0]:claim['id']=oldids[0]
        result=call('submit_page',runId=rid,jobId=job['id'],claims=[claim])
        assert result['status']=='complete',result
        done.append(page)
    assert call('finish',runId=rid)['status']=='complete'
    for slug,x in meta.items():
        assert hashlib.sha256((fixture/x['source']).read_bytes()).hexdigest()==x['sha256']
        assert (fixture/f'openwiki/{slug}.md').is_file()
    render_receipt.write_text(json.dumps(fingerprints,sort_keys=True)+'\n')
    success.write_text(stamp)
    print('OPENWIKI_OBSIDIAN_SYNC_PASS',len(meta),'notes',len(done),'pages_written')
try:
    with (root/(fixture.name+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        main()
finally:
    p.terminate();p.wait(timeout=5)
