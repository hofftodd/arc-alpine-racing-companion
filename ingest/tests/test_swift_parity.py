"""The retrieval scores come from a Python copy of the app's ranking (ingest/eval/eval_retrieval.py).
These tests read the numbers, word lists and patterns out of the Swift sources and fail when the
copy differs, so a score always describes what the app ships. Change both sides together."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ingest/eval"))
import eval_retrieval as ev  # noqa: E402

KIT = ROOT / "Packages/RulebookKit/Sources/RulebookKit"
PARSER = (KIT / "QueryParser.swift").read_text()
RETRIEVER = (KIT / "HybridRetriever.swift").read_text()
CONTEXT = (KIT / "AnswerContext.swift").read_text()
SERVICE = (KIT / "AnswerService.swift").read_text()
STORE = (KIT / "RulebookStore.swift").read_text()


def number(source: str, name: str) -> float:
    """The value of `let name = 1.5` or `let name: Double = 1.5`."""
    match = re.search(rf"\blet {name}(?:: \w+)? = ([\d._]+)", source)
    assert match, f"no constant named {name}"
    return float(match.group(1).replace("_", ""))


def literal(source: str, name: str) -> str:
    """The text between the brackets of `let name… = [ … ]`, on one line or closed by a `]` line."""
    match = (re.search(rf"\blet {name}\b[^=\n]*= \[\n(.*?)\n\s*\]", source, re.S)
             or re.search(rf"\blet {name}\b[^=\n]*= \[(.*)\]$", source, re.M))
    assert match, f"no collection named {name}"
    return match.group(1)


def strings(text: str) -> list[str]:
    return re.findall(r'"((?:[^"\\]|\\.)*)"', text)


def test_fusion_and_ranking_constants():
    expected = {
        "rrfK": ev.RRF_K, "candidatesPerSource": ev.CANDIDATES, "explicitRuleWeight": ev.EXPLICIT_RULE_WEIGHT,
        "keywordWeight": ev.KEYWORD_WEIGHT, "precisionWeight": ev.PRECISION_WEIGHT,
        "explicitRuleLimit": ev.EXPLICIT_RULE_LIMIT, "pinnedGoverning": ev.PINNED_GOVERNING,
        "pinMinimumShare": ev.PIN_MINIMUM_SHARE, "followTop": ev.FOLLOW_TOP,
        "followPerPassage": ev.FOLLOW_PER_PASSAGE, "followFactor": ev.FOLLOW_FACTOR,
        "echoCandidates": ev.ECHO_CANDIDATES, "echoMinimum": ev.ECHO_MIN, "echoPromote": ev.ECHO_PROMOTE,
        "headingCoverBoost": ev.HEADING_COVER_BOOST, "otherDisciplinePenalty": ev.OTHER_DISCIPLINE_PENALTY,
    }
    assert {name: number(RETRIEVER, name) for name in expected} == expected
    assert number(CONTEXT, "documentBoost") == ev.ROLE_BOOST
    assert number(SERVICE, "followUpMaxWords") == ev.FOLLOW_UP_MAX_WORDS


def test_bm25_column_weights():
    match = re.search(r"bm25\(chunks_fts, ([\d., ]+)\)", STORE)
    assert match and match.group(1) == ev.BM25_WEIGHTS


def test_word_lists():
    assert set(strings(literal(PARSER, "stopwords"))) == ev.STOPWORDS
    assert set(strings(literal(PARSER, "genericWords"))) == ev.GENERIC
    assert dict(re.findall(r'"([^"]+)": "([^"]+)"', literal(PARSER, "abbreviations"))) == ev.ABBREVIATIONS
    synonyms = {key: strings(forms) for key, forms in re.findall(r'"([^"]+)": \[([^\]]*)\]', literal(PARSER, "synonyms"))}
    assert synonyms == ev.SYNONYMS


def test_follow_up_rules():
    assert tuple(strings(literal(SERVICE, "followUpLeads"))) == ev.FOLLOW_UP_LEADS
    assert set(strings(literal(SERVICE, "followUpReferences"))) == ev.FOLLOW_UP_REFERENCES
    assert tuple(strings(literal(SERVICE, "standaloneLeads"))) == ev.STANDALONE_LEADS


def raw_patterns(text: str) -> list[str]:
    """Swift raw string literals: #"…"#."""
    return re.findall(r'#"(.*?)"#', text)


def test_spellings_and_discipline_patterns():
    spellings = re.findall(r'\(#"(.*?)"#, "(\w+)"\)', literal(PARSER, "spellings"))
    assert spellings == [(pattern.pattern, term) for pattern, term in ev.SPELLINGS]
    disciplines = raw_patterns(literal(PARSER, "disciplinePatterns"))
    assert disciplines == [pattern.pattern for pattern in ev.DISCIPLINES.values()]


def test_citation_and_sentence_patterns():
    def pattern_of(name: str) -> str:
        match = re.search(rf"static let {name} = try! NSRegularExpression\(\s*pattern: #\"(.*?)\"#", RETRIEVER, re.S)
        assert match, f"no pattern named {name}"
        return match.group(1)

    assert pattern_of("citation") == ev.RULE_IN_TEXT.pattern
    assert pattern_of("ruleNumber") == ev.NUMBER.pattern
    assert pattern_of("sentenceBreak") == ev.SENTENCE_BREAK.pattern
    assert pattern_of("questionClauseBreak") == ev.QUESTION_CLAUSE_BREAK.pattern
    # QueryParser.ruleNumbers uses regex literals: /…/.
    assert f"/{ev.RULE_NUMBER_IN_QUESTION.pattern}/" in PARSER
    assert f"/{ev.SECTION_IN_QUESTION.pattern}/" in PARSER


def test_race_context_weights():
    """RaceContext.weight(for:) lists the exceptions to 1.0 as `case (.race, .jurisdiction): weight`."""
    body = CONTEXT[CONTEXT.index("public func weight(for jurisdiction: Jurisdiction)"):]
    body = body[:body.index("default: 1.0")]
    swift = {race: {j: 1.0 for j in ("oisra", "usss", "fis", "reference")} for race in ("general", "usss", "fis", "oisra")}
    for pairs, weight in re.findall(r"case ((?:\(\.\w+, \.\w+\)(?:, )?)+): ([\d.]+)", body):
        for race, jurisdiction in re.findall(r"\(\.(\w+), \.(\w+)\)", pairs):
            swift[race][jurisdiction] = float(weight)
    swift[None] = swift.pop("general")
    assert swift == ev.CONTEXT_WEIGHTS


def test_role_search_terms():
    ids = {case: raw or case for case, raw in re.findall(r'^\s*case (\w+)(?: = "([\w-]+)")?$', CONTEXT, re.M)}
    body = CONTEXT[CONTEXT.index("public var searchTerms: [String]"):]
    body = body[:body.index("\n    }\n")]
    swift = {ids[case]: strings(terms) for case, terms in re.findall(r"case \.(\w+): \[(.*?)\]", body)}
    swift.pop("none")
    assert swift == ev.ROLE_TERMS


def test_medical_collection_name():
    """Answers citing a document in this Library section get the "not medical advice" note."""
    import yaml

    models = (KIT / "Models.swift").read_text()
    name = re.search(r'static let medicalCollection = "([^"]+)"', models).group(1)
    catalog = yaml.safe_load((ROOT / "ingest/catalog.yaml").read_text())
    collections = {group.get("defaults", {}).get("collection") for group in catalog["groups"]}
    assert name in collections

