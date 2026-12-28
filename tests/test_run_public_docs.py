"""The one run: asked once, saved at once, never adjusted, and counted by fixed rules."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import public_docs_sheet as sheet  # noqa: E402
import run_public_docs as run  # noqa: E402

from clauseiq.config import load_config  # noqa: E402
from clauseiq.rag.answer import Answer, parse_citations  # noqa: E402
from clauseiq.rag.corpus import Chunk  # noqa: E402
from clauseiq.rag.retrieve import Retrieved  # noqa: E402

QUESTIONS = [
    {"id": 1, "language": "English", "question": "What is the late fee?", "answerable": True,
     "expected_answer": "18% a year.", "must_include": ["18%"], "document": "terms", "page": 2,
     "accepted_pages": {"terms": [2, 4]}},
    {"id": 2, "language": "Hindi", "question": "आज की दर?", "answerable": False, "why_not": "Absent."},
]


def reply(question: str, text: str, pages: tuple[int, ...] = (2, 3), **more) -> Answer:
    found = [Retrieved(chunk=Chunk(f"terms#{p}", "terms", p, p, f"text of page {p}"), score=1.0,
                       similarity=0.5) for p in pages]
    return Answer(question=question, text=text, retrieved=found, top_score=0.5, model="m",
                  citations=parse_citations(text, found), **{"insufficient": False, **more})


class TestRecord:
    def test_a_cited_accepted_page_counts(self):
        row = run.record(QUESTIONS[0], reply("q", "18% a year [terms, page 2, chunk 2]."))
        assert (row["right_page_found"], row["citation_correct"], row["refused"]) == (True, True, False)
        assert [e["page"] for e in row["excerpts"]] == [2, 3]
        assert row["excerpts"][0]["text"] == "text of page 2"

    def test_a_citation_of_something_never_shown_does_not_count(self):
        """Page 4 is accepted, but the model was not given it, so it made the citation up."""
        row = run.record(QUESTIONS[0], reply("q", "18% [terms, page 4, chunk 4]."))
        assert not row["citation_correct"] and not row["citations"][0]["in_excerpts"]

    def test_the_page_comes_from_the_excerpt_not_from_what_the_model_typed(self):
        row = run.record(QUESTIONS[0], reply("q", "18% [terms, page 2, chunk 3]."))
        assert row["citations"][0]["page"] == 3 and not row["citation_correct"]

    def test_the_right_page_can_be_missed_by_the_search(self):
        assert not run.record(QUESTIONS[0], reply("q", "18%", (7, 8)))["right_page_found"]

    def test_page_and_citation_do_not_apply_without_an_answer_to_find(self):
        row = run.record(QUESTIONS[1], reply("q", "INSUFFICIENT_EVIDENCE", insufficient=True))
        assert row["right_page_found"] is None and row["refused_by"] == "model"


class TestAskedOnce:
    def test_answers_are_saved_as_they_arrive_and_never_asked_again(self, tmp_path):
        asked = []

        def stops_at_the_second(question: str) -> Answer:
            asked.append(question)
            if len(asked) == 2:
                raise KeyboardInterrupt
            return reply(question, "18%")

        with pytest.raises(KeyboardInterrupt):
            run.ask_all(QUESTIONS, tmp_path, stops_at_the_second)
        assert [r["id"] for r in run.read_rows(tmp_path / "answers.jsonl")] == [1]
        assert run.ask_all(QUESTIONS, tmp_path, lambda q: asked.append(q) or reply(q, "x")) == 0
        assert asked == [QUESTIONS[0]["question"]] + [QUESTIONS[1]["question"]] * 2
        run.ask_all(QUESTIONS, tmp_path, lambda q: pytest.fail("asked again"))

    def test_a_question_without_a_reply_is_a_failure_not_an_answer(self, tmp_path):
        failed = lambda q: reply(q, "INSUFFICIENT_EVIDENCE", insufficient=True, error="timed out")  # noqa: E731,E501
        assert run.ask_all(QUESTIONS, tmp_path, failed) == 2
        assert run.read_rows(tmp_path / "answers.jsonl") == []
        assert len(run.read_rows(tmp_path / "failures.jsonl")) == 2

    def test_an_answer_without_a_citation_is_still_an_answer(self, tmp_path):
        uncited = lambda q: reply(q, "18%", error="the model produced an answer with no citations")  # noqa: E731,E501
        assert run.ask_all(QUESTIONS[:1], tmp_path, uncited) == 0

    def test_a_run_cannot_continue_on_changed_ground(self, tmp_path):
        run.start_or_resume(tmp_path, {"commit": "a", "index_sha256": "x"}, {"model": "m"})
        run.start_or_resume(tmp_path, {"commit": "a", "index_sha256": "x"}, {"model": "m"})
        with pytest.raises(SystemExit, match="different commit"):
            run.start_or_resume(tmp_path, {"commit": "b", "index_sha256": "x"}, {})


class TestCounting:
    def rows(self) -> list[dict]:
        return [run.record(QUESTIONS[0], reply("q", "18% [terms, page 2, chunk 2].")),
                run.record(QUESTIONS[1], reply("q", "The rate is 9%."))]

    def test_each_question_lands_in_one_box(self):
        marks = {"1": {"mark": "correct"}, "2": {"mark": "wrong"}}
        counts = sheet.tally(QUESTIONS, {r["id"]: r for r in self.rows()}, marks)
        assert counts["English"]["correct answer"] == counts["English"]["citation correct"] == 1
        assert counts["Hindi"]["answered, but there is no answer"] == 1
        boxes = ("correct answer", "wrong answer", "refused, but the answer is there",
                 "correct refusal", "answered, but there is no answer")
        assert sum(counts["All"][b] for b in boxes) == counts["All"]["questions"] == 2

    def test_wrong_and_doubtful_come_first_and_text_is_escaped(self):
        rows = self.rows()
        rows[0]["answer"] = "<script>alert(1)</script>"
        marks = {"1": {"mark": "correct", "doubtful": False, "why": "ok"},
                 "2": {"mark": "wrong", "doubtful": False, "why": "no such rate"}}
        page = sheet.build(QUESTIONS, rows, marks, {1: "quote"})
        assert page.index("Q2</b>") < page.index("Q1</b>")
        assert "<script>alert" not in page


class TestQuestionFile:
    @pytest.fixture(scope="class")
    def data(self) -> dict:
        return json.loads(load_config().path_for("public_docs_questions").read_text())

    def test_the_split_is_the_agreed_one(self, data):
        count = lambda lang, can: sum(  # noqa: E731
            q["language"] == lang and q["answerable"] == can for q in data["questions"])
        assert [(count(x, True), count(x, False)) for x in sheet.LANGUAGES] == [(26, 8), (2, 1), (2, 1)]

    def test_no_quote_is_committed(self, data):
        assert all("quote" not in q for q in data["questions"])
        assert all(len(q["quote_sha256"]) == 64 for q in data["questions"] if q["answerable"])

    def test_every_accepted_page_is_in_a_document_in_use(self, data):
        sources = json.loads(load_config().path_for("public_docs_sources").read_text())["documents"]
        used = {s["file"][:-4]: s.get("pages_used") or [1, s["pages"]] for s in sources
                if s["status"] == "in use"}
        for q in data["questions"]:
            for name, pages in q.get("accepted_pages", {}).items():
                assert all(used[name][0] <= p <= used[name][1] for p in pages), q["id"]


class TestPublishedResult:
    """What is written about the run must match the marks, and must not carry the publishers' text."""

    REPO = Path(__file__).resolve().parents[1]

    @pytest.fixture(scope="class")
    def results(self) -> dict:
        return json.loads(load_config().path_for("public_docs_results").read_text())

    def test_the_counts_follow_from_the_marks(self, results):
        questions = json.loads(load_config().path_for("public_docs_questions").read_text())["questions"]
        rows = {r["id"]: r for r in results["answers"]}
        marks = {str(i): {"mark": r["mark"]} for i, r in rows.items()}
        assert sheet.tally(questions, rows, marks) == results["counts"]
        assert all(sheet.outcome(q, rows[q["id"]]["mark"]) == rows[q["id"]]["outcome"]
                   for q in questions)

    def test_the_close_calls_give_the_stated_range(self, results):
        right = {r["id"] for r in results["answers"] if r["outcome"] == "correct answer"}
        close = {r["id"] for r in results["answers"] if r["close_call"]}
        assert (len(right - close), len(right), len(right | close)) == (12, 14, 15)
        span = results["correct_answers_range"]
        assert (span["lowest"], span["highest"]) == (12, 15)

    def test_no_full_answer_or_excerpt_is_committed(self, results):
        for row in results["answers"]:
            assert not {"answer", "excerpts", "quote"} & set(row)
            assert len(row["reason"]) < 200, row["id"]
            assert all("text" not in page for page in row["pages_searched_up"])

    def test_who_marked_it_is_stated_with_the_numbers(self, results):
        for name in ("EVAL_RESULTS_PUBLIC_DOCS.md", "README.md", "docs/audit-2026-12-25.md"):
            text = " ".join((self.REPO / name).read_text().split())
            assert results["marked_by"] in text, name
            assert results["questions_checked"] in text, name
            assert "12 to 15 of 30" in text, name

    def test_every_answer_that_was_not_right_is_listed(self, results):
        listed = (self.REPO / "EVAL_RESULTS_PUBLIC_DOCS.md").read_text()
        for row in results["answers"]:
            if row["outcome"] not in ("correct answer", "correct refusal"):
                assert f"\n| Q{row['id']} " in listed, row["id"]

    def test_the_readme_puts_both_results_side_by_side(self, results):
        """The easier test must never be shown without the harder one."""
        import evaluate

        readme = (self.REPO / "README.md").read_text()
        table = readme[readme.index(evaluate.README_START):readme.index(evaluate.README_END)]
        rows = evaluate.real_document_rows()
        assert len(rows) == 3
        for label, value in rows:
            assert f"| {label} | {value} |" in table
        assert "| Correct refusals on unanswerable questions, on the 15 summaries | **100.0%** |" in table

    def test_the_report_shows_the_result_too(self, results, tmp_path):
        import subprocess

        if not (self.REPO / "data/out/metrics.json").exists():
            pytest.skip("no metrics; run `make eval` first")
        pymupdf = pytest.importorskip("pymupdf")
        out = tmp_path / "report.pdf"
        done = subprocess.run(
            [sys.executable, "scripts/build_report.py", "--out", str(out), "--author", "Test"],
            cwd=self.REPO, capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, done.stderr[-800:]
        with pymupdf.open(str(out)) as doc:
            text = " ".join("".join(page.get_text() for page in doc).split())
        for phrase in ("14 of 30", "6 of 10", "12 to 15 of 30", results["marked_by"],
                       results["questions_checked"], "The figures below come from the 15 summaries"):
            assert phrase in text, phrase
