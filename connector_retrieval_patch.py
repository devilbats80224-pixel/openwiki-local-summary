"""Build a candidate fixed-scope OpenWiki search module without touching runtime."""
from hashlib import sha256
from pathlib import Path
import sys

PIN = "f7fb676bf6f88cac4304b23c7db80bfd0b8cf29f0bde49b952f86ec81c68f28d"

def patch(source):
    if sha256(source).hexdigest() != PIN:
        raise ValueError("OPENWIKI_CONNECTOR_SEARCH_BASE_MISMATCH")
    code = source.decode()
    edits = [
        ('export async function searchWiki(root, request) {',
         'export async function searchWiki(root, request, { canonicalRefsOnly = false } = {}) {'),
        ('if (!isRetrievableWikiPage(page))',
         'if (!isRetrievableWikiPage(page) || (canonicalRefsOnly && !connectorCanonicalPage(page)))'),
        ('searchUnits(markdown, page, terms, wiki.id)', 'searchUnits(markdown, page, terms, wiki.id, query)'),
        ('    const response = await rankSearchUnits(units, terms, paths, limit, scope.workspace !== undefined);',
         '''    const exact = units.filter((unit) => unit.exactHeading);
    const prioritized = new Set(exact);
    const ordinary = units.filter((unit) => !prioritized.has(unit));
    const canonicalWeight = (unit) => Number(connectorCanonicalPage('/' + unit.ref.split('#')[0]));
    exact.sort((a, b) => canonicalWeight(b) - canonicalWeight(a) || pathMatchCount(b, paths) - pathMatchCount(a, paths));
    const top = exact.slice(0, limit).map((unit) => renderSearchResult(unit, scope.workspace !== undefined));
    const response = top.length < limit && ordinary.length
        ? await rankSearchUnits(ordinary, terms, paths, limit - top.length, scope.workspace !== undefined)
        : { results: [] };
    response.results.unshift(...top);'''),
        ('function searchUnits(markdown, page, terms, wiki) {',
         r'''function connectorCanonicalPage(page) {
    return /^\/openwiki\/(?:quickstart|[0-9a-f]{16})\.md$/u.test(page);
}
function exactHeadingKey(value) {
    return value.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
}
function searchUnits(markdown, page, terms, wiki, query) {'''),
        ('        terms,\n    };\n    if (sections.length) {',
         r'''        terms,
    };
    const key = exactHeadingKey(query);
    const isExact = (section) => {
        const title = section.heading.replace(/^\d{4}-\d{2}-\d{2}[^\p{L}\p{N}]+/u, "");
        return key.length >= 4 &&
            (exactHeadingKey(section.heading) === key || exactHeadingKey(title) === key);
    };
    const exact = headings
        .filter((section) => section.depth > 1 && isExact(section))
        .map((section) => ({ ...createSearchUnit(section, context, wiki), exactHeading: true }));
    const exactRefs = new Set(exact.map((unit) => unit.ref));
    if (sections.length) {'''),
        ('        return units;\n    }\n    if (firstH1) {\n        return [createSearchUnit({ ...firstH1, raw: body }, context, wiki)];\n    }\n    return [];',
         '''        return [...exact, ...units.filter((unit) => !exactRefs.has(unit.ref))];
    }
    if (firstH1) {
        return [...exact, createSearchUnit({ ...firstH1, raw: body }, context, wiki)];
    }
    return exact;'''),
    ]
    for old, new in edits:
        if code.count(old) != 1:
            raise ValueError("OPENWIKI_CONNECTOR_SEARCH_ANCHOR_MISMATCH")
        code = code.replace(old, new, 1)
    return code.encode()

TOOL_PIN = "d42616218285ab6f48c98e456c84f95ead34bf5307e69ae3f87168ddc5211022"

def patch_tool(source):
    if sha256(source).hexdigest() != TOOL_PIN:
        raise ValueError("OPENWIKI_CONNECTOR_TOOL_BASE_MISMATCH")
    old = b"return searchWiki(root, request);"
    new = (b'return searchWiki(root, request, { canonicalRefsOnly: '
           b'process.env.OPENWIKI_CONNECTOR_RESULT_PROFILE === "managed-raw-v1" });')
    if source.count(old) != 1:
        raise ValueError("OPENWIKI_CONNECTOR_TOOL_ANCHOR_MISMATCH")
    return source.replace(old, new, 1)

if __name__ == '__main__':
    search_old, search_new, tool_old, tool_new = map(Path, sys.argv[1:])
    outputs = (patch(search_old.read_bytes()), patch_tool(tool_old.read_bytes()))
    for dest, output in zip((search_new, tool_new), outputs):
        with dest.open('xb') as stream:
            stream.write(output)
        print(sha256(output).hexdigest())
