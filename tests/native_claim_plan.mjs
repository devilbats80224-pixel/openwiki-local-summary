// Exercise the exact installed OpenWiki page planner, not a Python imitation.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const root = resolve(process.argv[2]);
const { createRepositoryPlan } = await import(pathToFileURL(resolve(root, 'dist/generation/page-jobs.js')));
const R = '/openwiki/0123456789abcdef.md';
const S = '/openwiki/summary-0123456789abcdef.md';
const T = '/openwiki/summary-fedcba9876543210.md';
const E = '/openwiki/source-extract-0123456789abcdef.md';
const issue = page => ({ page, resources: ['repo://synthetic.md'] });
const page = path => ({ path, title: 'Synthetic', purpose: 'Synthetic regression' });
const requests = JSON.parse(execFileSync('python', ['-B', '-c', `
import json
from claim_plan import claim_plan_args
r = "/openwiki/0123456789abcdef.md"
s = "/openwiki/summary-0123456789abcdef.md"
e = "/openwiki/source-extract-0123456789abcdef.md"
def plan(owner,p):return claim_plan_args("synthetic", "update", owner, [{"path":p,"title":"Synthetic","purpose":"Synthetic regression"}], [])
print(json.dumps([plan("raw",r),plan("summary",s),plan("extractive",e)]))
`], { encoding: 'utf8' }));
const prior = createRepositoryPlan('update', { pages: [page(R)] }, [issue(S)]);
assert.deepEqual(prior.pages.map(x => x.path), [R, S]);
const raw = createRepositoryPlan('update', requests[0], [issue(S)]);
assert.deepEqual(raw.pages.map(x => x.path), [R]);
assert.deepEqual(raw.deferredClaimPages, [S]);
const summary = createRepositoryPlan('update', requests[1], [issue(R), issue(T)]);
assert.deepEqual(summary.pages.map(x => x.path), [S]);
assert.deepEqual(summary.deferredClaimPages, [R,T]);
const extract = createRepositoryPlan('update', requests[2], [issue(R),issue(S)]);
assert.deepEqual(extract.pages.map(x=>x.path),[E]);
assert.deepEqual(extract.deferredClaimPages,[R,S]);
console.log('OPENWIKI_NATIVE_RAW_SUMMARY_EXTRACTIVE_SCOPE_AND_DEFERRED_CLAIMS_PASS');
