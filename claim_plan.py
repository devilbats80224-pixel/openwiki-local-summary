"""Keep the two native OpenWiki update producers in their page namespaces."""
import re

def claim_plan_args(run_id, mode, owner, pages, deletes):
    regexes = {
        "raw": r"/openwiki/(?:quickstart|[0-9a-f]{16})\.md",
        "summary": r"/openwiki/summary-[0-9a-f]{16}\.md",
        "extractive": r"/openwiki/source-extract-[0-9a-f]{16}\.md",
    }
    if owner not in regexes or mode not in {"init", "update"} or (mode == "init" and owner != "raw"):
        raise ValueError("OPENWIKI_PLAN_SCOPE: invalid owner or mode")
    for path in [x["path"] for x in pages] + deletes:
        if not re.fullmatch(regexes[owner], path) or (path == "/openwiki/quickstart.md" and path in deletes):
            raise ValueError("OPENWIKI_PLAN_SCOPE: foreign page")
    args = {"runId": run_id, "pages": pages, "deletePages": deletes}
    # Native 0.9.0 still tracks deferred sibling Claim issues. It does not
    # represent them as reconciled or refresh their verification stamps.
    if mode == "update":
        args["deferUnplannedClaimIssues"] = True
    return args
