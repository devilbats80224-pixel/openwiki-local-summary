"""Synthetic regression for updates where OpenWiki injects stale sibling pages."""
import importlib
import unittest

RAW = "/openwiki/0123456789abcdef.md"
SUMMARY = "/openwiki/summary-0123456789abcdef.md"
PENDING = "/openwiki/summary-fedcba9876543210.md"

def policy(owner, paths, deletes=()):
    pages = [{"path": x, "title": "Synthetic", "purpose": "Synthetic"} for x in paths]
    try:
        mod = importlib.import_module("claim_plan")
    except ModuleNotFoundError as e:
        if e.name != "claim_plan":
            raise
        # Exact pre-fix request shape: both callers submit pages/deletes without scope deferral.
        return {"runId": "synthetic-update", "pages": pages, "deletePages": list(deletes)}
    return mod.claim_plan_args("synthetic-update", "update", owner, pages, list(deletes))

def native_job_paths(req, claim_issues):
    """Minimal native 0.9.0 PageJob contract used by both scheduled callers."""
    paths = {x["path"] for x in req["pages"]}
    if not req.get("deferUnplannedClaimIssues", False):
        paths |= set(claim_issues) - set(req["deletePages"])
    return paths

class ClaimScopeRegression(unittest.TestCase):
    def test_original_mirror_finishes_with_unready_stale_summary_still_pending(self):
        req = policy("raw", [RAW])
        self.assertEqual(native_job_paths(req, [SUMMARY]), {RAW},
            "RAW_SCOPE_COLLISION: expected only raw page jobs; actual plan includes a stale generated summary")

    def test_summary_finish_does_not_consume_raw_or_unready_summary(self):
        req = policy("summary", [SUMMARY])
        self.assertEqual(native_job_paths(req, [RAW, PENDING]), {SUMMARY},
            "SUMMARY_SCOPE_COLLISION: expected only current generated jobs; actual plan includes sibling jobs")

    def test_extractive_is_distinct_and_never_takes_model_or_raw_jobs(self):
        extractive="/openwiki/source-extract-0123456789abcdef.md"
        req=policy("extractive",[extractive])
        self.assertEqual(native_job_paths(req,[RAW,SUMMARY]),{extractive})
        for owner,paths,deletes in (("extractive",[SUMMARY],[]),("extractive",[extractive],[SUMMARY]),("summary",[extractive],[]),("raw",[extractive],[])):
            with self.assertRaisesRegex(ValueError,"OPENWIKI_PLAN_SCOPE"):policy(owner,paths,deletes)
    def test_wrong_owner_never_allowed_to_plan_or_delete(self):
        with self.assertRaisesRegex(ValueError, "OPENWIKI_PLAN_SCOPE"):
            policy("raw", [SUMMARY])
        with self.assertRaisesRegex(ValueError, "OPENWIKI_PLAN_SCOPE"):
            policy("summary", [SUMMARY], [RAW])
