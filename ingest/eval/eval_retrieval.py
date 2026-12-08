#!/usr/bin/env python3
"""Measure retrieval quality (hit@k) against eval/questions.yaml.

A Python mirror of the app's search (HybridRetriever.swift, QueryParser.swift): rule-number
lookup, keyword and all-terms passes fused with RRF, document priorities, race-context weights,
role boosts, question echo, citation following and governing-rule pinning. Only the semantic
list is left out (it needs Apple's embedder). ingest/tests/test_swift_parity.py fails when a
constant here differs from the Swift source, so change both together.

Exits 1 when any graded question misses.

Usage: python3 ingest/eval/eval_retrieval.py --db App/Resources/rulebook.sqlite [-k 5] [-v]

--redact (used in CI, whose logs are public) prints only scores and question ids such as
"sg-referee #12 p.8", never the study-guide questions or passage text; --summary FILE also
writes the scores as a Markdown table there (e.g. $GITHUB_STEP_SUMMARY).
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from pathlib import Path

import yaml

# Copied from the study guides, so kept in the private library (see build_index.py).
STUDY_GUIDE_QUESTIONS = Path(__file__).resolve().parents[1] / "library/eval/study_guide_questions.yaml"

STOPWORDS = set(
    "a about an and are as at be by can could do does for from how i if in is it its me my of on or our should so "
    "that the their there they this to us was we what when where which who why will with would you your rule rules "
    "too very also just not than then much many more most all".split()
)
ABBREVIATIONS = {  # QueryParser.abbreviations
    "td": "technical delegate", "dnf": "did not finish", "dns": "did not start", "dsq": "disqualified",
    "dq": "disqualified", "gs": "giant slalom", "sl": "slalom", "dh": "downhill", "ac": "alpine combined",
    "coc": "chief of course", "cor": "chief of race", "osira": "oisra", "hs": "high school",
    "tdtr": "technical report", "eet": "equivalent electronic time",
    "maapp": "minor athlete abuse prevention policy",
}
# Keep in sync with RaceContext / OfficialRole in Packages/RulebookKit/Sources/RulebookKit/AnswerContext.swift.
CONTEXT_WEIGHTS = {
    "oisra": {"oisra": 2.5, "usss": 1.0, "fis": 0.9, "reference": 1.0},
    "usss": {"oisra": 0.3, "usss": 1.2, "fis": 1.0, "reference": 1.0},
    "fis": {"oisra": 0.3, "usss": 0.9, "fis": 1.3, "reference": 1.0},
    None: {"oisra": 0.6, "usss": 1.0, "fis": 1.0, "reference": 1.0},
}
ROLE_BOOST = 1.4
# HybridRetriever's fusion: weight of each ranked list, RRF constant, candidates per list.
EXPLICIT_RULE_WEIGHT = 3.0  # "what does 614.2 say?"
KEYWORD_WEIGHT = 1.0
PRECISION_WEIGHT = 0.5      # all-terms keyword pass
RRF_K = 60
CANDIDATES = 40
EXPLICIT_RULE_LIMIT = 6
BM25_WEIGHTS = "4.0, 3.0, 1.0, 2.0, 1.0"  # rule_number, heading, breadcrumb, rule_refs, text
PINNED_GOVERNING = 2        # governing-rule-set passages kept in the results when relevant
PIN_MINIMUM_SHARE = 0.5     # ...if they score at least this share of the weakest kept passage
# Words that say nothing about the topic; questions left with fewer than two other
# terms ("What timing system should be used?") are too vague to grade on their own.
GENERIC = set("use used using available being get given there any some one need needs needed required allowed".split())
BACK_REFERENCE = re.compile(r"\b(this|that|these|those|they|them|their|she|he|her|his|it|its)\b", re.IGNORECASE)


HEADING_COVER_BOOST = 1.5  # heading contains every topical term of the question
OTHER_DISCIPLINE_PENALTY = 0.3  # heading names only other disciplines than the question
# Mirror of QueryParser.disciplines: "GS" / "Giant Slalom" is giant slalom, not slalom.
DISCIPLINES = {
    "downhill": re.compile(r"\b(dh|downhill)\b", re.I),
    "super-g": re.compile(r"\b(sg|super[\s-]?g|super[\s-]giant[\s-]slalom)\b", re.I),
    "giant-slalom": re.compile(r"\bgs\b|(?<!super )(?<!super-)\bgiant[\s-]slalom\b", re.I),
    "slalom": re.compile(r"\bsl\b|(?<!giant )(?<!giant-)\bslalom\b", re.I),
}


def disciplines(text: str) -> set[str]:
    return {name for name, pattern in DISCIPLINES.items() if pattern.search(text)}


ECHO_CANDIDATES = 40       # top passages checked for an echo
ECHO_MIN = 0.6             # Jaccard similarity for "this passage asks the same question"
ECHO_PROMOTE = 2           # passages moved to the front when they echo the question


def topical_stems(words: list[str]) -> set[str]:
    """First five letters of the non-generic terms: crude stemming ("referees" ~ "referee")."""
    return {w[:5] for w in words if w not in GENERIC}


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


SENTENCE_BREAK = re.compile(r"(?<=[.!\]])\s+(?=[A-Z])|\s(?=[a-z]\.\s)|\s(?=\d{1,2}\.\s)")
QUESTION_CLAUSE_BREAK = re.compile(r"(?<=[.!\]])\s+|\s(?=[a-z]\.\s)|\s(?=\d{1,2}\.\s)")


def echo_score(text: str, question_stems: set[str]) -> float:
    """How closely a question asked in `text` matches the user's question. Study guides are full of
    the exact questions officials ask, each followed by the rule that answers it."""
    best = 0.0
    for segment in re.findall(r"[^?]*\?", text):
        clause = QUESTION_CLAUSE_BREAK.split(segment.strip())[-1]
        best = max(best, jaccard(question_stems, topical_stems(terms(clause))))
    return best


def standalone(question: str) -> bool:
    """Checklist follow-ups ("Who has this responsibility?") only make sense under their parent item."""
    topical = [t for t in terms(question) if t not in GENERIC]
    return len(topical) >= 2 and not BACK_REFERENCE.search(question)


def graded(item: dict) -> bool:
    """A study-guide question is graded unless it's a follow-up, or reviewed as `standalone: false`
    because its subject comes from the guide's heading ("When is the first meeting?" under "Jury Meetings")."""
    return item.get("standalone", True) and standalone(item["q"])


# Mirror of QueryParser.spellings / synonyms: "re-run", "re run" and "reruns" are the term "rerun",
# which also matches the phrase "re run" (the index splits "re-run" in two); "Super-G", "super G"
# and "super giant slalom" are "sg", which also matches "super g" and "super giant slalom"; "how far
# apart" and "how far" are "distance", the documents' word.
SPELLINGS = [(re.compile(r"\bre[\s-]*runs?\b"), "rerun"),
             (re.compile(r"\bsuper[\s-]giant[\s-]slalom\b|\bsuper[\s-]?g\b"), "sg"),
             (re.compile(r"\b(?:how )?far apart\b|\bhow far\b"), "distance")]
SYNONYMS = {"rerun": ["re run"], "sg": ["super g", "super giant slalom"]}


def fts_term(term: str) -> str:
    forms = [f'"{t}"' for t in [term] + SYNONYMS.get(term, [])]
    return forms[0] if len(forms) == 1 else "(" + " OR ".join(forms) + ")"


def terms(question: str) -> list[str]:
    out: list[str] = []
    text = question.lower()
    for spelling, term in SPELLINGS:
        text = spelling.sub(term, text)
    for raw in re.findall(r"[^\W_]+", text):  # letters and digits, as Swift's isLetter / isNumber
        # Keep the abbreviation itself too: documents use both "GS" and "Giant Slalom".
        for t in ([raw] + ABBREVIATIONS[raw].split()) if raw in ABBREVIATIONS else [raw]:
            if len(t) > 1 and t not in STOPWORDS and t not in out:
                out.append(t)
    return out


ROLE_TERMS = {  # OfficialRole.searchTerms
    "competition-official": ["official"], "gate-judge": ["gate", "judge"], "chief-of-course": ["chief", "course"],
    "chief-of-race": ["chief", "race"], "referee": ["referee"], "start-finish-referee": ["start", "finish", "referee"],
    "technical-delegate": ["technical", "delegate"], "timing": ["timing", "calculations"],
    "race-admin": ["administrator", "secretary"], "coach": ["coach"],
}


COLUMNS = ("c.id, d.slug, d.priority, d.jurisdiction, coalesce(d.roles, ''), c.page_start, c.page_end,"
           " c.heading, coalesce(c.rule_refs, ''), coalesce(c.breadcrumb, '')")


def _keyword(db: sqlite3.Connection, expression: str) -> list[tuple]:
    return db.execute(
        f"SELECT {COLUMNS} FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid"
        " JOIN documents d ON d.id = c.doc_id"
        f" WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts, {BM25_WEIGHTS}) LIMIT {CANDIDATES}",
        (expression,),
    ).fetchall()


RULE_NUMBER_IN_QUESTION = re.compile(r"(U?)(\d{3,4}(?:\.\d{1,3}){0,5})")
SECTION_IN_QUESTION = re.compile(r"(§|[Aa]rt\.?|[Aa]rticle|[Ss]ection)\s*(\d{1,2}(?:\.\d{1,2}){1,4})")


def rule_numbers(text: str) -> list[str]:
    """Mirror of QueryParser.ruleNumbers: "614.2", "rule 601", "U601.4.2.3", "§4.2.5". Bare 3-4
    digit numbers are distances or years unless dotted, U-prefixed or introduced as a rule."""
    found: list[str] = []
    for m in RULE_NUMBER_IN_QUESTION.finditer(text):
        before = text[m.start() - 1] if m.start() else " "
        after = text[m.end()] if m.end() < len(text) else " "
        if before.isdigit() or before == "." or before.isalpha() or after.isdigit():
            continue
        number = m.group(1) + m.group(2)
        prefix = text[:m.start()][-6:].lower()
        if "." in number or number.startswith("U") or any(w in prefix for w in ("rule", "icr", "acr", "§")):
            found.append(number)
    found += [m.group(2) for m in SECTION_IN_QUESTION.finditer(text)]
    return list(dict.fromkeys(found))


def _rule_chunks(db: sqlite3.Connection, rule: str) -> list[tuple]:
    """Mirror of RulebookStore.chunks(forRule:): the rule and its subsections, then passages citing it."""
    bare = rule[1:] if rule.startswith("U") else rule
    return db.execute(
        "WITH numbered AS (SELECT chunk_id FROM toc WHERE number IN (?1, ?2) OR number LIKE ?2 || '.%')"
        f" SELECT {COLUMNS} FROM chunks c JOIN documents d ON d.id = c.doc_id"
        " WHERE c.id IN numbered"
        "    OR c.rule_refs LIKE '% ' || ?1 || ' %' OR c.rule_refs LIKE '% ' || ?1 || '.%'"
        "    OR c.rule_refs LIKE '% ' || ?2 || ' %' OR c.rule_refs LIKE '% U' || ?2 || ' %'"
        f" ORDER BY c.id IN numbered DESC, c.id LIMIT {EXPLICIT_RULE_LIMIT}",
        (rule, bare),
    ).fetchall()


def search_hits(db: sqlite3.Connection, question: str, k: int, context: str | None, role: str | None) -> list[tuple]:
    """Top-k (slug, page_start, page_end, heading, rule_refs, chunk id), ranked the way
    HybridRetriever.retrieve does (without the semantic list)."""
    words = terms(question)
    lists = [([row for rule in rule_numbers(question) for row in _rule_chunks(db, rule)], EXPLICIT_RULE_WEIGHT)]
    broad = words + [t for t in ROLE_TERMS.get(role or "", []) if t not in words]
    if broad:
        lists.append((_keyword(db, " OR ".join(fts_term(t) for t in broad)), KEYWORD_WEIGHT))
    key_terms = [t for t in words if t not in GENERIC]
    if len(key_terms) > 1:
        lists.append((_keyword(db, " AND ".join(fts_term(t) for t in key_terms)), PRECISION_WEIGHT))
    weights = CONTEXT_WEIGHTS[context]
    asked = disciplines(question)
    fused: dict[int, float] = {}
    info: dict[int, tuple] = {}
    jurisdictions: dict[int, str] = {}
    for ranked, list_weight in lists:
        for rank, (cid, slug, priority, jurisdiction, roles, start, end, heading, refs, crumb) in enumerate(ranked):
            fused[cid] = fused.get(cid, 0) + list_weight / (RRF_K + rank + 1)
            weight = priority * weights.get(jurisdiction, 1.0) * (ROLE_BOOST if role and f" {role} " in roles else 1)
            if heading and len(key_terms) > 1 and all(t[:5] in heading.lower() for t in key_terms):
                weight *= HEADING_COVER_BOOST
            named = disciplines(f"{heading or ''} {crumb}")
            if asked and named and not named & asked:
                weight *= OTHER_DISCIPLINE_PENALTY
            info[cid] = (weight, (slug, start, end, heading, refs, cid))
            jurisdictions[cid] = jurisdiction
    scores = {cid: fused[cid] * info[cid][0] for cid in fused}
    ranked = sorted(scores, key=lambda cid: (-scores[cid], cid))
    ranked = promote_echoes(db, ranked, words)
    ranked = follow_citations(db, ranked, scores, info, words, context, jurisdictions)
    ranked = pin_governing(ranked, scores, jurisdictions, context, k)
    return [info[cid][1] for cid in ranked]


def pin_governing(ranked: list[int], scores: dict, jurisdictions: dict, governing: str | None, limit: int) -> list[int]:
    """Mirror of HybridRetriever.pinGoverning: the top `limit`, with the governing rule set's best
    passages swapped in for the last non-governing ones when fewer than PINNED_GOVERNING made it.
    The order is kept (echoes first, each cited rule after its citing passage), and a governing
    passage is pinned only if it scored at least PIN_MINIMUM_SHARE of the weakest kept passage."""
    top = ranked[:limit]
    if not governing or limit <= PINNED_GOVERNING:
        return top
    present = sum(jurisdictions[cid] == governing for cid in top)
    if present >= PINNED_GOVERNING:
        return top
    floor = PIN_MINIMUM_SHARE * min((scores[cid] for cid in top), default=0)
    extra = [cid for cid in ranked[limit:] if jurisdictions[cid] == governing and scores[cid] >= floor]
    for cid in extra[:PINNED_GOVERNING - present]:
        replaceable = [i for i, kept in enumerate(top) if jurisdictions[kept] != governing]
        if replaceable:
            del top[replaceable[-1]]
        top.append(cid)
    return top


FOLLOW_UP_LEADS = ("what about", "how about", "and ", "also", "same", "what if", "does that", "is that",
                   "what happens then")
FOLLOW_UP_REFERENCES = {"it", "that", "this", "they", "them", "those"}
FOLLOW_UP_MAX_WORDS = 12
STANDALONE_LEADS = ("what is", "what are", "what's", "who is", "who are", "define", "explain")


def is_follow_up(question: str, previous: str | None) -> bool:
    """Mirror of AnswerService.isFollowUp: a question that leans on the one before it ("What about in
    GS?", "Who decides that?", "In slalom?"). A short question on a new topic stands on its own."""
    if not previous:
        return False
    lower = question.lower()
    if lower.startswith(FOLLOW_UP_LEADS):
        return True
    if rule_numbers(question):
        return False
    words = re.findall(r"[^\W_]+", lower)
    if len(words) <= FOLLOW_UP_MAX_WORDS and FOLLOW_UP_REFERENCES & set(words):
        return True
    # Too little to search for on its own ("In slalom?", "Why?"), unless it asks what a word means.
    return len(topical_stems(terms(question))) < 2 and not lower.startswith(STANDALONE_LEADS)


def retrieval_query(question: str, previous: str | None) -> str:
    """What AnswerService searches for: a follow-up also carries the previous question's terms."""
    return f"{previous} {question}" if is_follow_up(question, previous) else question


FOLLOW_TOP = 5          # passages whose cited rules are fetched
FOLLOW_PER_PASSAGE = 2  # cited rules fetched per passage
FOLLOW_FACTOR = 0.95    # a cited rule ranks just below the passage that cites it


# Three or four digits and no digit after, so "ACR 2026" is the year (dropped by the range check
# below), not rule 202.
RULE_IN_TEXT = re.compile(r"\[([^\]]{3,200})\]|\b(?:ICR|ACR|art\.?|[Rr]ule)\s+(U?\d{3,4}(?:\.\d{1,3}){0,5})(?!\d)")
NUMBER = re.compile(r"(?<![\d.])U?\d{3,4}(?:\.\d{1,3}){0,5}(?!\d)")


def cited_rules_near(text: str, words: list[str], limit: int) -> list[str]:
    """Rules cited in the sentences of `text` most similar to the question: a study-guide
    passage cites dozens of rules, but the one next to the matching question is the answer.
    Similarity is Jaccard over topical stems, so "Protest submittal deadlines depend on the kind of
    protest [643]" loses to "Who can submit protests? [645]"; question sentences win ties."""
    question = topical_stems(words)
    scored = []
    for i, sentence in enumerate(SENTENCE_BREAK.split(text)):
        rules = []
        for m in RULE_IN_TEXT.finditer(sentence):
            rules += NUMBER.findall(m.group(1)) if m.group(1) else [m.group(2)]
        rules = [r for r in rules if 100 <= int(r.lstrip("U").split(".")[0]) <= 1499]
        body = RULE_IN_TEXT.sub(" ", sentence)
        stems = topical_stems(terms(body))
        if rules and question & stems:
            scored.append((-jaccard(question, stems), "?" not in body, i, rules))
    out: list[str] = []
    for *_, rules in sorted(scored):
        for r in rules:
            if r not in out:
                out.append(r)
    return out[:limit]


def promote_echoes(db: sqlite3.Connection, ranked: list[int], words: list[str]) -> list[int]:
    """Mirror of HybridRetriever.promoteEchoes: move the passages that ask (almost) this exact
    question to the front, so the rule they cite is followed into the top results."""
    question = topical_stems(words)
    echoes = []
    for position, cid in enumerate(ranked[:ECHO_CANDIDATES]):
        (text,) = db.execute("SELECT text FROM chunks WHERE id = ?", (cid,)).fetchone()
        score = echo_score(text, question)
        if score >= ECHO_MIN:
            echoes.append((-score, position, cid))
    promoted = [cid for *_, cid in sorted(echoes)[:ECHO_PROMOTE]]
    return promoted + [cid for cid in ranked if cid not in promoted]


def follow_citations(db: sqlite3.Connection, ranked: list[int], scores: dict, info: dict, words: list[str],
                     context: str | None = None, jurisdictions: dict | None = None) -> list[int]:
    """Mirror of HybridRetriever.followCitations: study guides and manuals cite rules as
    "[623.1.1]". Insert each cited rule's own passage (ACR, or ICR for FIS races) directly
    after the passage that cites it, so the model sees the rule text next to the explanation."""
    prefer = "fis" if context == "fis" else "usss"
    out: list[int] = []
    for position, cid in enumerate(ranked):
        if cid not in out:
            out.append(cid)
        if position >= FOLLOW_TOP:
            continue
        (text,) = db.execute("SELECT text FROM chunks WHERE id = ?", (cid,)).fetchone()
        for rule in cited_rules_near(text, words, FOLLOW_PER_PASSAGE):
            bare = rule.lstrip("U")
            rows = db.execute(
                "SELECT c.id, d.slug, d.jurisdiction, c.page_start, c.page_end, c.heading, coalesce(c.rule_refs,'')"
                " FROM toc t JOIN chunks c ON c.id = t.chunk_id JOIN documents d ON d.id = c.doc_id"
                " WHERE t.number IN (?, ?, ?)"
                " ORDER BY d.jurisdiction = ? DESC, t.number = ? DESC, c.id LIMIT 1",
                (rule, bare, "U" + bare, prefer, rule),
            ).fetchall()
            for target, slug, jurisdiction, start, end, heading, rrefs in rows:
                if target not in out:
                    out.append(target)
                    info[target] = (1.0, (slug, start, end, heading, rrefs, target))
                    scores[target] = scores[cid] * FOLLOW_FACTOR
                    if jurisdictions is not None:
                        jurisdictions[target] = jurisdiction
    return out


def search(db: sqlite3.Connection, question: str, k: int, context: str | None, role: str | None) -> list[str]:
    return [slug for slug, *_ in search_hits(db, question, k, context, role)]


def question_hit(db: sqlite3.Connection, item: dict, k: int) -> tuple[bool, list[str]]:
    """An everyday question is a hit when an `expect` document is in the top k and, if the question
    names a `heading`, that document's passage has it: a table question must find the transcribed
    table, not the page whose extracted text scrambles it."""
    query = retrieval_query(item["q"], item.get("after"))
    found = search_hits(db, query, k, item.get("context"), item.get("role"))
    want = item.get("heading", "").lower()
    ok = any(slug in item["expect"] and want in (heading or "").lower() for slug, _, _, heading, *_ in found)
    return ok, [slug for slug, *_ in found]


def study_guide_recall(db: sqlite3.Connection, path: Path, k: int, verbose: bool) -> dict:
    """Every standalone study-guide question must retrieve a passage that answers it: from its
    own guide, citing one of the rules the guide lists for it, or containing all its key terms."""
    data = yaml.safe_load(path.read_text())
    result = {"hits": 0, "total": 0, "context_dependent": 0, "misses": [], "miss_ids": [], "page_hits": 0}
    for guide in data["guides"]:
        for number, item in enumerate(guide["questions"], 1):
            if not graded(item):
                result["context_dependent"] += 1
                continue
            result["total"] += 1
            found = search_hits(db, item["q"], k, None, guide["role"])
            key_terms = [t for t in terms(item["q"]) if t not in GENERIC]
            covering = set(r[0] for r in db.execute(
                "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?", (" AND ".join(fts_term(t) for t in key_terms),)
            )) if key_terms else set()
            ids = [r[0] for r in db.execute(
                "SELECT c.id FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE d.slug = ? ", (guide["slug"],))]
            own = set(ids)
            ok = False
            for slug, start, end, heading, refs, cid in found:
                if cid in own or cid in covering or slug in item.get("also", []) \
                        or any(f" {rule} " in refs for rule in item["rules"]):
                    ok = True
                    break
            result["hits"] += ok
            # The guide page the question was taken from, itself among the top k (reported, not graded).
            result["page_hits"] += any(slug == guide["slug"] and start <= item["page"] <= end
                                       for slug, start, end, *_ in found)
            if not ok:
                result["miss_ids"].append(question_id(guide, number, item))
            line = f"{'HIT ' if ok else 'MISS'} [{guide['slug']} p{item['page']}] {item['q']!r} -> {[s for s, *_ in found]}"
            if not ok:
                result["misses"].append(line)
            elif verbose:
                print(line)
    return result


def question_id(guide: dict, number: int, item: dict) -> str:
    """Names a study-guide question without quoting it: "sg-referee #12 p.8" is the 12th question
    of that guide in the questions file, from page 8 of the guide."""
    return f"{guide['slug']} #{number} p.{item['page']}"


def share(hits: int, total: int) -> str:
    return f"{hits}/{total} = {hits / max(1, total):.0%}"


def cited_rule_recall(db: sqlite3.Connection, path: Path, k: int) -> dict:
    """For study-guide questions that cite rules ("[623.1.1]"), is the cited rule's own passage
    (a numbered rule in a rulebook such as the ACR) among the top k? Rules the bundled
    rulebooks don't contain (ICR-only numbers) are counted separately."""
    data = yaml.safe_load(path.read_text())
    known = {r[0] for r in db.execute("SELECT number FROM toc WHERE number IS NOT NULL")}
    result = {"hits": 0, "total": 0, "not_in_rulebooks": 0, "misses": [], "miss_ids": []}
    for guide in data["guides"]:
        for number, item in enumerate(guide["questions"], 1):
            rules = [r for r in item["rules"] if r in known or r.lstrip("U") in known or f"U{r}" in known]
            if not item["rules"] or not graded(item):
                continue
            if not rules:
                result["not_in_rulebooks"] += 1
                continue
            result["total"] += 1
            found = search_hits(db, item["q"], k, None, guide["role"])
            ids = [cid for *_, cid in found]
            numbers = {n for cid in ids for (n,) in db.execute("SELECT number FROM toc WHERE chunk_id = ?", (cid,)) if n}
            wanted = {v for r in rules for v in (r, r.lstrip("U"), f"U{r.lstrip('U')}")}
            ok = bool(numbers & wanted) or any(n.startswith(w + ".") or w.startswith(n + ".") for n in numbers for w in wanted)
            result["hits"] += ok
            if not ok:
                result["misses"].append(f"MISS rule {rules} {item['q']!r}")
                result["miss_ids"].append(question_id(guide, number, item))
    return result


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--questions", type=Path, default=Path(__file__).parent / "questions.yaml")
    p.add_argument("-k", type=int, default=5)
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--study-guides", action="store_true", help="also check every study-guide question")
    p.add_argument("--study-guide-questions", type=Path, default=STUDY_GUIDE_QUESTIONS)
    p.add_argument("--redact", action="store_true",
                   help="print scores and question ids only, never question or document text (for public CI logs)")
    p.add_argument("--summary", type=Path, help="append the scores as a Markdown table to this file")
    args = p.parse_args()
    if args.redact and args.verbose:
        p.error("--verbose prints the questions, so it cannot be combined with --redact")
    db = sqlite3.connect(args.db)
    rows: list[tuple[str, str]] = []  # (check, score) for --summary
    failed = False
    if args.study_guides:
        r = study_guide_recall(db, args.study_guide_questions, args.k, args.verbose)
        for line in (r["miss_ids"] if args.redact else r["misses"]):
            print(f"MISS {line}" if args.redact else line)
        print(f"study guides hit@{args.k}: {share(r['hits'], r['total'])}"
              f" ({r['context_dependent']} context-dependent follow-ups not graded)")
        print(f"study guides, source page in top {args.k}: {share(r['page_hits'], r['total'])} (reported, not graded)")
        c = cited_rule_recall(db, args.study_guide_questions, args.k)
        wide = cited_rule_recall(db, args.study_guide_questions, 2 * args.k)
        for line in (c["miss_ids"] if args.redact else c["misses"]):
            print(f"MISS cited rule {line}" if args.redact else line)
        print(f"cited rule in top {args.k}: {share(c['hits'], c['total'])};"
              f" top {2 * args.k}: {share(wide['hits'], wide['total'])}"
              f" ({c['not_in_rulebooks']} cite only rules not in the bundled rulebooks)\n")
        rows += [(f"Study-guide questions answered in the top {args.k}", share(r["hits"], r["total"])),
                 (f"Study-guide source page in the top {args.k} (not graded)", share(r["page_hits"], r["total"])),
                 (f"Cited rule in the top {args.k}", share(c["hits"], c["total"])),
                 (f"Cited rule in the top {2 * args.k}", share(wide["hits"], wide["total"]))]
        failed = bool(r["misses"] or c["misses"] or wide["misses"])
    # The everyday questions are written for this repository (ingest/eval/questions.yaml), so
    # printing them is fine even with --redact.
    questions = yaml.safe_load(args.questions.read_text())["questions"]
    hits = 0
    for item in questions:
        ok, found = question_hit(db, item, args.k)
        hits += ok
        if args.verbose or not ok:
            print(f"{'HIT ' if ok else 'MISS'} {item['q']!r} -> {found}")
    print(f"\nhit@{args.k}: {share(hits, len(questions))}")
    rows.append((f"Everyday questions with an expected document in the top {args.k}", share(hits, len(questions))))
    failed = failed or hits < len(questions)
    if args.summary:
        with args.summary.open("a") as out:
            out.write("### Retrieval eval\n\n| Check | Score |\n|---|---|\n")
            out.writelines(f"| {check} | {score} |\n" for check, score in rows)
            out.write(f"\n{'Some graded questions missed: see the job log for their ids.' if failed else 'Every graded question hit.'}\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
