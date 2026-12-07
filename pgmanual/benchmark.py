"""Reference facts and pooled passage relevance judgments for the pinned manuals."""

from dataclasses import dataclass
from math import log2


@dataclass(frozen=True)
class Case:
    id: str
    release: str
    role: str
    question: str
    # Each fact can have multiple equivalent source spans.
    facts: dict
    # Original source block -> (grade, text required in the selected span).
    judgments: dict


CLIENT = "app-pgbasebackup.html"
WAL = "continuous-archiving.html"
OPTION = "--checkpoint={fast|spread}"
DEFAULT = "spread (the default)"
MANIFEST = "backup manifest for the reference backup must be provided"
EARLIER = "the backup manifest to an earlier backup from the same server"
INTERVAL = "from the start LSN of the prior backup to the start LSN of the current backup"
VERSION = "incremental backup (--incremental) only works with server version 17 and later"
COMPATIBILITY = ("In the pg_basebackup client manual's compatibility paragraph, "
                 "what minimum server version is explicitly listed for --incremental?")

# Both releases have the same pooled near misses on this question. Descriptions
# of the incremental feature are background; other options do not address it.
COMPATIBILITY_POOL = {
    CLIENT + "#b18": (1, "Performs an incremental backup."),
    CLIENT + "#b4": (1, "full or incremental base backup"),
    **{CLIENT + "#b" + str(n): (0, "") for n in (3, 9, 20, 25, 50, 52)},
    "app-pgverifybackup.html#b22": (0, ""),
}
CASES = (
    Case("checkpoint", "16.8", "all", "pg_basebackup --checkpoint",
         {"modes": [(CLIENT, OPTION), (CLIENT, "fast (immediate) or spread")],
          "default": [(CLIENT, DEFAULT)]},
         {CLIENT + "#b25": (2, DEFAULT), WAL + "#b36": (0, "")}),
    Case("incremental-inputs", "17.4", "all",
         "For pg_basebackup -i what manifest do I supply and which LSNs must the WAL summaries cover?",
         {"manifest": [(CLIENT, MANIFEST), (WAL, EARLIER)], "interval": [(WAL, INTERVAL)]},
         {CLIENT + "#b18": (2, MANIFEST), WAL + "#b36": (2, EARLIER),
          WAL + "#b37": (2, INTERVAL), CLIENT + "#b40": (1, "The manifest is a list"),
          **{block: (0, "") for block in (CLIENT + "#b2", CLIENT + "#b11", WAL + "#b42",
                                           WAL + "#b48", "app-pgverifybackup.html#b1")}}),
    Case("compatibility-17.4", "17.4", "client", COMPATIBILITY, {},
         {**COMPATIBILITY_POOL, CLIENT + "#b60": (2,
             "pg_basebackup works with servers of the same or an older major version, down to 9.1. "
             "However, WAL streaming mode (-X stream) only works with server version 9.3 and later, "
             "and tar format (--format=tar) only works with server version 9.5 and later.")}),
    Case("compatibility-17.5", "17.5", "client", COMPATIBILITY,
         {"minimum_version": [(CLIENT, VERSION)]}, {**COMPATIBILITY_POOL, CLIENT + "#b60": (2, VERSION)}),
)


def fact_matches(case, passages):
    """Passages are (original citation, visible text), already filtered for scope."""
    return [any(loc.rsplit("/", 1)[-1].partition("#")[0] == page and span in text
                for loc, text in passages for page, span in alternatives)
            for alternatives in case.facts.values()]


def ranking(case, passages, k):
    """Score ordered (citation, visible text) or None for invalid hits. Keep their ranks."""
    if k < 1:
        raise ValueError("k must be positive")
    grades = []
    seen = set()
    judged = 0
    for passage in passages[:k]:
        grade = 0
        if passage is not None:
            locator, text = passage
            block = locator.rsplit("/", 1)[-1]
            label = case.judgments.get(block)
            if label is not None and label[1] in text:
                judged += 1
                if block not in seen:
                    grade = label[0]
                    seen.add(block)
        grades.append(grade)

    def dcg(values):
        return sum((2 ** grade - 1) / log2(rank + 2) for rank, grade in enumerate(values))

    ideal = sorted((grade for grade, _ in case.judgments.values()), reverse=True)[:k]
    matches = fact_matches(case, [p for p in passages[:k] if p is not None])
    return {"k": k, "judged_hits": judged, "returned_hits": len(grades),
            "ndcg": dcg(grades) / dcg(ideal) if dcg(ideal) else None,
            "facts_found": sum(matches), "facts_required": len(matches)}
