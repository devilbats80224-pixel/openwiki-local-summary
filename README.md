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
