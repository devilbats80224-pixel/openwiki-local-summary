# OpenWiki Local Summary

Incremental Traditional Chinese summaries of an existing private OpenWiki mirror. Read-only source, local-only Ollama generation, verbatim evidence presence check, native OpenWiki pages, and source hash plus final-page hash deduplication. No remote model or synced raw notes.

Keep deployment settings, model weights, original notes, source snapshots and generated pages outside this Git repository. Loosely coupled stages: mirror sync, `generate.py` (incremental drafts), then `publish.py` (native OpenWiki model-summary pages). Use an existing locally initialized private OpenWiki 0.9.0 mirror with the standard directory names. Never run on a mirror with a Git remote. The source remains authoritative.

Set `OPENWIKI_SUMMARY_SETTINGS` to a private JSON file with these absolute path fields: `source`, `serving`, `state`, `model_dir`, `ollama`, `node`. Keep `state` writable only by the owner. The reader may allow only `openwiki/summary-[0-9a-f]{16}.md` in addition to its existing allowed pages. The deployment runner should pin hashes of the code, keep model traffic on loopback, run once per interval, and not overwrite source files.

### Source changes and native Claim queues

A changed source can make its existing derived summary stale while the raw mirror is updating. Both update producers now ask OpenWiki 0.9.0 to defer out-of-scope Claim jobs. Raw updates only own the inventory and raw pages; the summary publisher only works on source-verified summary pages. Deferred Claims are not marked current. The original notes remain read-only. Do not delete the native run state after an interruption: first verify the persisted run and use native source-drift invalidation in an isolated rehearsal before a live cutover.

Based on `4a995d7`. This fixes a cross-producer collision, not a local-model response-format failure. Tests reproduce both planning directions with synthetic pages; the installed native package runs in GitHub Actions without personal data.

### Interrupted local generation
A verified prefix of a note is kept in the configured private state, outside the
published pages. A later run resumes only on the exact source and generation
recipe; each cached quotation is checked against the same original fragment.
A completed verified fragment checkpoint can finish the ready summary without
starting the local model again.
`--max-new-chunks 1` bounds new fragments per note for a constrained machine.
The normal publication guard still requires every fragment and a current source.
No generated evidence or local settings belong in Git.

### Preserve pending summaries without serving old text as current

Only enable `publish.py --preserve-existing` after the formal read wrapper
uses the current-source receipt guard below. This mode publishes complete,
source-matched ready leaves; it never deletes existing summary pages, their
markers, or their prior receipts. `retained_stale` counts preserved leaves
that the current reader must not return. It does not update original notes
or raw pages, and does not turn a private partial fragment into a ready leaf.

The existing owner-local read wrapper must use its already pinned formal
mirror, source settings, and native read-only transport. At its scoped
`tools/call` boundary, use `reader_scope.guarded_mcp_result` with the existing native
read/search callback and `publish.current_summary_pages`. Both the source
file and raw mirror must match the current source SHA, and the published
page and receipt must match the ready render. A direct stale-summary read
returns only `withheld_stale_summary`; search drops results referencing a
stale summary. Regenerate BOTH the MCP structured result and text envelope
from that guarded payload; passing the original native response would leak
stale content. Keep the existing wrapper's shared publication lock, scope,
and read-only tool permissions. No new user entry, listener, or service.

The owner can prepare the pair without changing the registered reader:
`python -I -B reader_scope.py STOCK_READER EXPECTED_STOCK_SHA OUTPUT --bind-stock-release SEALED_RELEASE`.
This checks the exact old bytes and stock dispatch anchors, compiles the
candidate, and writes only a new destination. Use the existing owner-only
formal reader directory for a separately reviewed staged candidate (the
stock program locates the mirror relative to its own location). After
validating the sealed release and pinned stock hash, an authorized owner
can replace only that existing reader file; do not change registration.
Preserve its old bytes, permissions, and hash as an exact revert. Verify a
new normal native connection before enabling preserve-existing publication.
If the native readback fails, CAS-restore the old wrapper bytes and leave
the publisher inactive. Hosted fixtures use synthetic messages only; optional
local verification can exercise the actual stock bytes on a temporary mirror.

Close a rollout only after the isolated native regression and both actual
formal-reader assertions: one unchanged exact summary still reads, and a
known stale summary cannot be returned either directly or through search.
If an external/alternate reader remains pointed at an evaluation mirror, it
does not establish formal freshness. Do not activate the publisher or
change any registered reader merely by merging this code.

### One bounded Mac session, multiple verified fragments

Only use this resource-gated command on a quiet Mac with the sealed existing
local model, clean loopback port, no concurrent generator/heavy job, multiple
normal-pressure samples and stable swapouts. If a prior startup raised
pressure, normal pressure alone does not authorize repeating it; confirm
that competing resident load actually dropped first. Do not stop other
services to make room or use another model.

Start with `generate.py --guard-local-session --max-session-seconds 90
--max-notes 1 --max-new-chunks 1`. Only after the first real fragment completes
safely can the next equivalent quiet session use a small explicit higher
fragment limit; all sequential fragments reuse one owned single-model session.
Each fragment and every inference/fallback are checked, and the owned process
group is stopped on pressure, new swapouts, telemetry failure or deadline.
The status contains elapsed/server-ready/first request/ID/split phases, with
native model load time only when returned. If startup/first load is unsafe,
increasing the batch cannot cure it. The fragment limit does not cap individual
inference attempts; an exact fallback may require more than one. Earlier
verified fragments stay private until full exact-source coverage validates.
Runtime-only guards preserve the previous exact source/chunk/evidence recipe.
No change to model pin, context size, prompts, or the independent publisher.


### Optional proven full-prompt context planning (not enabled by default)

The default command, existing fragment partition, prompts, 430-token response
allowance, evidence validation and fragment recipe are unchanged.
A future separately authorized guarded trial may add
`--adaptive-context`; it requires the explicit guarded-session/chunk-limit
options. The current live release must not be switched merely by merging
this source-only change.

The opt-in accepts only the pinned Qwen3 1.7B manifest, exact complete GGUF
tokenizer metadata prefix, template and all bounded non-weight manifest blobs, and exact supported Mac ARM64 Ollama
and its colocated llama-server binary. The version-pinned
[backend path search](https://github.com/ollama/ollama/blob/v0.40.21/ml/path.go)
and [runner selection](https://github.com/ollama/ollama/blob/v0.40.21/llm/llama_binary.go)
are checked conservatively; a different or changed backend falls back to the
existing 4096 context. Only metadata and executable hashes are read for this
proof, not the model weights or private note bodies. The resource guard and
owned process lifecycle are unchanged.

The verified tokenizer metadata contains all 256 byte symbols and every
151,387 merge output. The exact bundled
[Qwen2/GPT2 byte-BPE source](https://github.com/ggml-org/llama.cpp/blob/59b716523f1ba73be12a9f0f51eb4c072b7fa523/src/llama-vocab.cpp)
and [byte mapping](https://github.com/ggml-org/llama.cpp/blob/59b716523f1ba73be12a9f0f51eb4c072b7fa523/src/unicode.cpp)
support a conservative upper bound of full rendered UTF-8 byte length plus
two possible BOS/EOS tokens. This is not an approximate tokenizer count.
The full pinned two-message template, including special tokens and no-think
suffix, is rendered for the bound. A request selects 1024, 2048 or 4096 only
when that upper bound plus all 430 response tokens and 32 additional slack
fits. A known over-budget or invalid UTF-8 prompt pauses before transport
(and before first server startup), retaining earlier exact fragments without
a failed-note penalty or a ready receipt. There is no truncation, automatic
source split, context guess, model substitution or change to existing
literal-evidence checks.

For a proven fitting request only, the same opt-in explicitly sets
`num_batch=128`. The pinned installed Ollama binary identifies upstream
revision e0e730131950d51c7a75b4381237212d9d1652e1 with a dirty build marker;
the installed JSON option and batch-forwarding function symbols are present,
and the pinned native server's help exposes both logical and physical batch
limits. The corresponding upstream
[request option](https://github.com/ollama/ollama/blob/e0e730131950d51c7a75b4381237212d9d1652e1/api/types.go#L717)
and [batch argument mapping](https://github.com/ollama/ollama/blob/e0e730131950d51c7a75b4381237212d9d1652e1/llm/llama_server.go#L648-L660)
describe a compute-batch limit, not a chat prompt truncation limit.
128 is a conservative candidate below the upstream default 512; the full
rendered prompt and response budget are unchanged. An unfamiliar backend or
unsupported prompt does not receive the batch option. Actual installed
runtime forwarding, resource savings and semantic quality are not yet
demonstrated by this source-only change.

Within one guarded session, reserve the first proven context and batch at
preflight before server startup. Later requests, including evidence-ID
fallback, may reuse that same capacity only when their complete prompt fits
and the proof remains current; a larger tier, changed proof or invalid budget
pauses without discarding the verified prefix. No blanket selection of 4096
or model reload is requested. An unverified first request keeps the old
4096/default batch behavior, but cannot switch to a different runtime option
set within the same session.

A separate explicit `--adaptive-split` flag requires this guarded adaptive
mode. Only a proven over-budget original fragment is split at deterministic
newline/character boundaries, up to four nonempty children. Preflight
requires exact ordered reconstruction of all original UTF-8 bytes, complete
child mode-0 and evidence-ID prompt budgets, and one common proven tier before
starting the model. Each child's literal evidence is checked independently;
the original fragment hash/checkpoint is advanced only when every child
succeeds and the combined existing one-to-six fact limit holds. An unverified
child, source drift, over-cap result or changed capacity pauses without
persisting partial child results or dropping facts. No automatic source split
occurs without the explicit flag, and no previous source or checkpoint
identity is replaced. A future separately reviewed child-receipt schema
would be needed if the existing aggregate evidence cap proves insufficient.

An additional explicit `--adaptive-split-2048` flag requires the guarded
adaptive split route. It imposes a hard 2048 context ceiling on all actual
requests, including evidence-ID fallback, and requires both full rendered
prompt bounds before startup. A parent that would fit 4096 but not 2048
is eligible for the same bounded, exact ordered split. The local server startup
also receives the exact reserved 1024 or 2048 context, revalidated immediately
before each bind attempt; ordinary startup keeps its prior 4096 setting. Unknown backend,
unsupported prompt, over-cap child, more than four children or stale/smaller
reserved capacity holds without dispatch. The original aggregate cap and
atomic parent checkpoint are unchanged. This can require more native
requests or prevent a parent from completing; it is not a promise that
all current source fragments fit. Default and existing 4096-cap behavior are
unchanged when the flag is absent.

Only synthetic request tests and hash/metadata evidence are provided here;
the optional resource savings and real-model output quality still require
an independently authorized guarded trial, before enabling this route for
any note. Existing verified source evidence remains reusable; selecting a
smaller sufficient runtime capacity does not prove bit-identical generation.


### Preserve an explicit qualifier in an already selected source sentence

A model can return a correct literal excerpt but omit an adjacent pending
status in the same sentence. For a uniquely occurring, already selected
evidence subspan in a complete bounded plain sentence, if a different clause
of that sentence explicitly says a check, verification or completion is
pending, retain the exact full sentence as an additional literal
`原文同句：` anchor. This does not infer current status, replace the selected model
fact, force unrelated details into the summary or reconstruct missing text.
Only a deliberately closed grammar of simple equipment/document/item nouns
(with a finite modifier or bounded equipment identifier) and a terminal
explicit pending predicate qualifies. It is not a general language parser:
unsupported subjects, reported/embedded claims, nominal task descriptions,
completed or negated statements, hypotheticals and questions remain
uninterpreted.
Ambiguous occurrences, incomplete/overlong sentences, quotation/examples,
markup, fenced code, links and unrelated adjacent sentences are not eligible. An already retained
exact full sentence needs no duplicate. Existing same-source validated cache
refresh can add this deterministic anchor without loading the model; actual
publication remains separately guarded.

### Query-scoped reader publication lock

The previous reader acquired the same shared flock for its entire MCP session,
so an idle reader made every exclusive raw sync fail until that connection closed.
Stage the exact already guarded wrapper with `python -I -B reader_scope.py
BOUND_READER EXPECTED_SHA OUTPUT --scope-bound-query-lock`. The exact byte/hash
and dispatch anchors must match. The update gives each permitted tool call its
own shared lock covering the source/receipt guard, native retrieval, filtering
and response flush. Idle connections keep no lock, and an active writer causes
bounded retry then a content-free retry error. The writer keeps the same
exclusive lock and neither registration nor scope changes. This does not modify
the installed wrapper. Existing old reader sessions must end normally before
claiming sync is restored; test a fresh normal connection and both raw and
summary guards against the same canonical source. Never delete the lock file.

### Local source index when model startup cannot safely run

The optional `generate.py --source-extractive --max-notes 1` path is
not a model summary. It does not start the server or change its resource
gates. It creates a separate owner-local `ready-extractive` leaf containing
a deterministic, exact whole-source span inventory (character offsets,
UTF-8 byte start/end, digest and line), complete safe literal excerpts, and explicit original references
for omitted paragraphs/code/table/HTML/link-bearing text. The published
page is a compact **來源摘錄索引（非模型摘要）**: headings, representative
literal sentences and source-marked current anchors, direct Actions
identifiers (not success assertions), and references to the remaining full
original units. It reuses the authoritative raw mirror instead of copying
the entire note. It cannot claim semantic/model completion.

The existing current model ready record always takes precedence. The default
model publisher never substitutes an extractive record. Only the separately
approved `publish.py --source-extractive --preserve-existing` route publishes
this index, at `openwiki/source-extract-<slug>.md` with its own
`source_extract_inputs/<slug>.json` marker and independent
`.git/openwiki-source-extract-receipt.json`. Old model pages, markers, ready
records, and the entire model publication receipt remain unchanged even
when the model for that slug has become stale. Each native plan is scoped
to its own namespace. The publisher/reader must use the same reviewed
release: the explicit source-extract read/search result is eligible only
when no verified current model record exists and the exact current source,
whole-source inventory, rendered receipt, and native page bytes agree.
No partial/stale leaf becomes current. Existing model prompts and resource
guard remain; this code does not install or enable the optional route.

When a later guarded model run sees an older checkpoint, it may reuse
only an explicit verified fragment from the same note, recipe and exact
immutable prior source (local Git history, bounded lookup) if its complete
chunk bytes are unchanged and unique in both versions. Old ready-summary
facts alone are not fragment receipts. A revision-specific checkpoint
preserves the distinct prior receipt even when zero chunks match or the
prior history lookup is unavailable, and makes interrupted reuse resumable without replacing earlier evidence. No model is started to
recover exact historical fragments.

### Hosted synthetic Ollama template evidence (no model execution)

This regression checks the actual existing two-message summary request shape
with an in-memory fake transport, using only a synthetic source sentence.
The official public Qwen3 1.7B Ollama template blob is fetched by its immutable
SHA-256 (1723 bytes), matching the selected installed template; the official
Qwen tokenizer configuration is separately pinned by revision and SHA-256.
The workflow uses the same Go1.26.11 standard template engine as the existing
Ollama v0.40.21 executable. For the narrowly tested system/user, no-tools
case, it reproduces the input mapping described by the version-pinned
[Ollama template dispatch](https://github.com/ollama/ollama/blob/v0.40.21/server/prompt.go)
and [message collation](https://github.com/ollama/ollama/blob/v0.40.21/template/template.go).
Fixed independently calculated request/prompts hashes, UTF-8 byte lengths,
explicit `think:false`, `/no_think` and assistant-prefix bytes are checked
against the actual standard-library execution. A thinking-true negative must
differ. Public BOS and special-token configuration is checked as metadata,
not as a measured token count. Only two official tiny metadata files and
synthetic messages are used; the regression never fetches model weights,
starts a model/tokenizer/server, transmits private notes or publishes output.
There is no runtime change or memory/context-size claim. Any future actual
native tokenization, model quality, resource and full-input fit validation
remains separate.

### Exact note selection and resumable adaptive split facts

A guarded model run may select one current pending note by its exact 16-hex
source slug and current 64-hex source SHA using `--note-slug SLUG
--note-source-sha SHA --max-notes 1` alongside the existing mandatory
guard and chunk budget. This is a selected-scope receipt, not a full corpus
completion count; other notes, retry records, original files and published
pages are untouched. A mismatching source digest fails before source reading
or model startup.

Adaptive split children now use owner-local, atomic source/recipe/parent/child
bound checkpoint receipts, independent of previously existing strict-2048
receipts. Each verified child is committed before the next inference. An
interrupted run resumes the exact verified prefix without recomputation and
never publishes a partial parent. Once the entire parent is present, retain
all distinct independently evidence-validated claim/quote pairs, with no
arbitrary six-fact aggregate rejection. Exact duplicates coalesce; different
claims relying on one identical quote require review rather than publication.
The strict-2048 long-parent one-child-per-session guard and all context,
resource, source, permission and publication guards remain in force. Existing
parent fragment records keep their recipe identity; no source or model is
downloaded, rewritten, or retrained for this change.
