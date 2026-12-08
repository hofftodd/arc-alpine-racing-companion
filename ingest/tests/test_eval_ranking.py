"""Unit tests for the ranking helpers in ingest/eval/eval_retrieval.py (mirrored in HybridRetriever.swift)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import eval_retrieval as ev  # noqa: E402

GUIDE = "4. Protest submittal deadlines depend on the kind of protest [643] 5. Who can submit protests? [645] a. Team captains"


def test_cited_rule_comes_from_the_most_similar_sentence():
    assert ev.cited_rules_near(GUIDE, ev.terms("Who can submit protests?"), 1) == ["645"]


def test_echo_score():
    question = ev.topical_stems(ev.terms("Who can submit protests?"))
    assert ev.echo_score(GUIDE, question) == 1.0
    assert ev.echo_score("Protests must be in writing.", question) == 0


def test_topical_stems_drop_generic_words():
    assert ev.topical_stems(ev.terms("What timing system should be used?")) == {"timin", "syste"}


def test_rule_numbers_in_questions():
    assert ev.rule_numbers("What do rule 614 and 614.2 say about 1500 meters?") == ["614", "614.2"]
    assert ev.rule_numbers("Is 2026 a valid season?") == []
    assert ev.rule_numbers("Compare U601.4.2.3 with §4.2.5 and art. 7.1") == ["U601.4.2.3", "4.2.5", "7.1"]


def test_years_and_long_numbers_are_not_cited_rules():
    text = "Helmet rules changed, see ACR 2026 and rule 6011. Helmet standards are in [1260.1]."
    assert ev.cited_rules_near(text, ev.terms("helmet rules"), 2) == ["1260.1"]


def test_pinning_keeps_the_ranked_order():
    scores = {1: 1.0, 2: 0.5, 3: 0.9, 4: 0.6, 5: 0.1}
    jurisdictions = {1: "usss", 2: "usss", 3: "usss", 4: "oisra", 5: "oisra"}
    # Passage 2 sits after 1 on purpose (the rule it cites) though 3 scores higher.
    assert ev.pin_governing([1, 2, 3, 4, 5], scores, jurisdictions, "oisra", 3) == [1, 2, 4]
    # A governing passage under half the weakest kept score is not pinned.
    assert ev.pin_governing([1, 2, 3, 5], scores, jurisdictions, "oisra", 3) == [1, 2, 3]
    assert ev.pin_governing([1, 2, 3, 4, 5], scores, jurisdictions, None, 3) == [1, 2, 3]


def test_follow_ups_lean_on_the_previous_question():
    previous = "How long is inspection?"
    assert ev.is_follow_up("What about in GS?", previous)
    assert ev.is_follow_up("Who decides that?", previous)
    assert ev.is_follow_up("In slalom?", previous)
    assert not ev.is_follow_up("What about in GS?", None)
    # Short, but a new topic.
    assert not ev.is_follow_up("What is a false start?", previous)
    assert not ev.is_follow_up("What is hiking?", previous)
    assert not ev.is_follow_up("What does 614.2 say about that?", previous)
    assert ev.retrieval_query("In slalom?", previous) == "How long is inspection? In slalom?"
    assert ev.retrieval_query("What is a false start?", previous) == "What is a false start?"


def test_redacted_report_names_questions_without_quoting_them(tmp_path, monkeypatch, capsys):
    """CI logs are public, so --redact must not print the (copied) study-guide questions."""
    db = Path(__file__).resolve().parents[2] / "Packages/RulebookKit/Tests/RulebookKitTests/Fixtures/sample.sqlite"
    secret = "Which flamingo colour must the zzyzx panels be?"
    guides = tmp_path / "study_guide_questions.yaml"
    guides.write_text(
        "guides:\n- slug: sg-test\n  role: referee\n  questions:\n"
        f"  - q: {secret}\n    page: 3\n    rules: ['614.2']\n")
    everyday = tmp_path / "questions.yaml"
    everyday.write_text("questions: []\n")
    summary = tmp_path / "summary.md"
    monkeypatch.setattr(sys, "argv", [
        "eval_retrieval.py", "--db", str(db), "--questions", str(everyday), "--study-guides",
        "--study-guide-questions", str(guides), "--redact", "--summary", str(summary)])
    assert ev.main() == 1
    out = capsys.readouterr().out
    assert "MISS sg-test #1 p.3" in out
    assert "flamingo" not in out and "zzyzx" not in out
    assert "flamingo" not in summary.read_text()
    assert "| Study-guide questions answered in the top 5 | 0/1 = 0% |" in summary.read_text()
