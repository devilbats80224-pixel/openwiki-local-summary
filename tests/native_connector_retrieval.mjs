import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
const root = await mkdtemp(join(process.env.WIKI_TEST_TMP ?? '/tmp', 'openwiki-fixture.'));
const { createRetrievalTools } = await import(pathToFileURL(resolve(process.argv[2])));
const tools = createRetrievalTools();
const searchWiki = (root, query) => tools.find(t => t.name === 'openwiki_search').handle({root,...query});
const readWikiSections = (root, query) => tools.find(t => t.name === 'openwiki_read').handle({root,...query});
const raw='openwiki/0123456789abcdef.md';
const old='openwiki/2234567899abcdef.md';
const accepted=/^openwiki\/(?:quickstart|[0-9a-f]{16})\.md$/u;
try {
  execFileSync('git',['init','-q',root]);
  delete process.env.OPENWIKI_CONNECTOR_RESULT_PROFILE;
  await mkdir(join(root,'openwiki'));
  await writeFile(join(root,raw), `---
title: Lunar Greenhouse Almanac
---
# Almanac
## Old parent: Moon Orchid Poetry
Old orchid poems do not list any reservoirs.
### 2041-05-19｜月球溫室水槽存量一覽
沙丘灣的備用水槽有四個。
`);
  await writeFile(join(root,old), '# Older\n## Winter irrigation\nWinter irrigation rotates between fictional moss beds.\n');
  await writeFile(join(root,'openwiki/summary-0123456789abcdef.md'), '# Comparison\n## 月球溫室水槽存量一覽\nThe fictional inventory summary is readable locally.\n## Mint Moon Catalog\nThis derived source is visible only to compatible callers.\n## Winter irrigation\nWinter irrigation rotates between fictional moss beds.\n');
  const first = (await searchWiki(root,{query:'月球溫室水槽存量一覽',limit:1})).results[0]?.ref?.[0];
  assert.ok(first?.startsWith(raw+'#') && first.includes('2041-05-19'), 'exact title is first, with raw page and dated child anchor');
  const [page,anchor]=first.split('#');
  assert.match(page,accepted);
  const response=await readWikiSections(root,{page,sections:[anchor]});
  assert.match(JSON.stringify(response),/沙丘灣的備用水槽有四個/);
  assert.doesNotMatch(JSON.stringify(response),/Old orchid poems/);
  const local=(await searchWiki(root,{query:'Mint Moon Catalog',limit:1})).results[0]?.ref[0];
  assert.match(local,/^openwiki\/summary-/u);
  const [localPage,localAnchor]=local.split('#');
  assert.match(JSON.stringify(await readWikiSections(root,{page:localPage,sections:[localAnchor]})),/visible only to compatible callers/);
  await assert.rejects(searchWiki(root,{query:'Mint Moon Catalog',canonicalRefsOnly:false}), /canonicalRefsOnly/);
  process.env.OPENWIKI_CONNECTOR_RESULT_PROFILE='managed-raw-v1';
  const managed=(await searchWiki(root,{query:'月球溫室水槽存量一覽',limit:5})).results;
  assert.equal(managed[0]?.ref?.[0],first);
  assert.ok(managed.every(item=>item.ref.every(ref=>accepted.test(ref.split('#')[0]))));
  const shallow=(await searchWiki(root,{query:'Winter irrigation',limit:1})).results[0]?.ref[0];
  assert.equal(shallow,old+'#winter-irrigation');
  const generic=(await searchWiki(root,{query:'moss bed irrigation',limit:5})).results;
  assert.ok(generic[0]?.ref?.[0].startsWith(old+'#'));
  for(const item of generic){for(const ref of item.ref){const [p,s]=ref.split('#');assert.match(p,accepted);const read=await readWikiSections(root,{page:p,sections:[s]});assert.ok(JSON.stringify(read).includes(s));}}
  console.log('exact nested title, search→raw read, local summary, managed raw-only, and older generic control PASS');
}finally{await rm(root,{recursive:true,force:true});}
