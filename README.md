# OpenWiki Local Summary

Incremental Traditional Chinese summaries of an existing private OpenWiki mirror. Read-only source, local-only Ollama generation, verbatim evidence presence check, native OpenWiki pages, and source hash plus final-page hash deduplication. No remote model or synced raw notes.

Keep deployment settings, model weights, original notes, source snapshots and generated pages outside this Git repository. Loosely coupled stages: mirror sync, `generate.py` (incremental drafts), then `publish.py` (native OpenWiki model-summary pages). Use an existing locally initialized private OpenWiki 0.9.0 mirror with the standard directory names. Never run on a mirror with a Git remote. The source remains authoritative.

Set `OPENWIKI_SUMMARY_SETTINGS` to a private JSON file with these absolute path fields: `source`, `serving`, `state`, `model_dir`, `ollama`, `node`. Keep `state` writable only by the owner. The reader may allow only `openwiki/summary-[0-9a-f]{16}.md` in addition to its existing allowed pages. The deployment runner should pin hashes of the code, keep model traffic on loopback, run once per interval, and not overwrite source files.

### Source changes and native Claim queues

A changed source can make its existing derived summary stale while the raw mirror is updating. Both update producers now ask OpenWiki 0.9.0 to defer out-of-scope Claim jobs. Raw updates only own the inventory and raw pages; the summary publisher only works on source-verified summary pages. Deferred Claims are not marked current. The original notes remain read-only. Do not delete the native run state after an interruption: first verify the persisted run and use native source-drift invalidation in an isolated rehearsal before a live cutover.

Based on `4a995d7`. This fixes a cross-producer collision, not a local-model response-format failure. Tests reproduce both planning directions with synthetic pages; the installed native package runs in GitHub Actions without personal data.

### Connector retrieval compatibility candidate

`connector_retrieval_patch.py` verifies the precise SHA-256 of both the OpenWiki 0.9.0 search and host retrieval tool modules, then writes candidates. Shared/default search adds exact nested heading discovery, prioritizes canonical raw copies on exact matches, and still searches existing summaries. Generic raw-page search retains its normal ranking.

Only a dedicated, trusted connector launcher that has confirmed a raw-only read schema should set `OPENWIKI_CONNECTOR_RESULT_PROFILE=managed-raw-v1` in its private child process. The host search tool then limits surfaced refs before ranking, without exposing a request-side profile override or changing the shared default. A local summary-capable launcher should not set it. This branch does not bind either live launcher; the current local adapter uses an explicit child environment, so changing a shell environment is not a deployment. The fixture exercises the real host search and read handlers in a synthetic Git repository. No generated candidate is installed by this test.
