"""Read ordered evidence from DocBook HTML, retaining a locator into the raw page."""

import re
from lxml import html

HEADINGS = {f"h{level}" for level in range(1, 7)}
NOTICES = {"warning", "important", "caution", "note", "tip"}
SKIP = {"navheader", "navfooter", "toc", "indexterm", "headerlink", "sect1toc"}
BOUNDARIES = {"p", "dt", "dd", "li", "tr", "pre", "br", "div", *HEADINGS}


def classes(node):
    return set(node.get("class", "").split())


def document(raw):
    return html.fromstring(raw, parser=html.HTMLParser(encoding="utf-8"))


def excerpt(nodes):
    """Collapse HTML layout whitespace while leaving preformatted text intact."""
    pieces = []
    prose = []

    def flush():
        line = " ".join("".join(prose).split())
        if line:
            pieces.append(line)
        prose.clear()

    def walk(node):
        if not isinstance(node.tag, str) or classes(node) & SKIP:
            return
        if node.tag in BOUNDARIES:
            flush()
        if node.tag == "pre":
            pieces.append(node.text_content())
            return
        prose.append(node.text or "")
        for child in node:
            walk(child)
            prose.append(child.tail or "")
            if child.tag in {"td", "th"}:
                prose.append(" | ")
        if node.tag in BOUNDARIES:
            flush()

    for node in nodes:
        walk(node)
        flush()
    return "\n".join(pieces)


def blocks(raw):
    doc = document(raw)
    title = doc.findtext(".//title") or ""
    tree = doc.getroottree()
    result = []
    headings = []
    command = doc.xpath("string(//span[@class='refentrytitle'])").strip()

    def emit(nodes, kind):
        text = excerpt(nodes)
        if not text:
            return
        anchor = nodes[0].xpath("ancestor-or-self::*[@id][1]/@id")
        aliases = []
        if kind == "definition":
            for term in nodes[:-1]:
                for value in term.xpath(".//code[@class='option' or @class='varname']"):
                    match = re.match(r"(?:--?[\w-]+|[A-Za-z_][\w.]*)", value.text_content().strip())
                    if match:
                        aliases.append(match[0])
                # DocBook setting definitions often use a literal inside an anchor.
                aliases.extend(term.xpath(".//code[@class='varname']/text()"))
        result.append({
            "kind": kind, "headings": [title] + [value for _, value in headings],
            "anchor": anchor[0] if anchor else "", "command": command,
            "anchors": nodes[0].xpath("ancestor-or-self::*[@id]/@id"),
            "aliases": sorted(set(aliases)), "paths": [tree.getpath(n) for n in nodes],
            "links": [href for n in nodes for href in n.xpath(".//a/@href")],
            "text": text,
        })

    def visit(node):
        if not isinstance(node.tag, str) or classes(node) & SKIP:
            return
        tag = node.tag
        if tag in HEADINGS:
            level = int(tag[1])
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, excerpt([node])))
        elif tag == "dl":
            terms = []
            for child in node:
                if child.tag == "dt":
                    terms.append(child)
                elif child.tag == "dd":
                    emit([*terms, child], "definition")
                    terms = []
            for term in terms:
                emit([term], "term")
        elif notice := classes(node) & NOTICES:
            emit([node], sorted(notice)[0])
        elif tag in {"table", "li", "pre", "p"}:
            emit([node], {"li": "item", "pre": "code"}.get(tag, tag))
        else:
            for child in node:
                visit(child)

    visit(doc.find("body"))
    return result
