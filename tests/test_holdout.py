"""The v1.1 holdout set: that its labels are sound, that nobody's real number is in it, and that
the published results are what the saved runs give."""

from __future__ import annotations

import json
import re

import pytest

from clauseiq import verhoeff
from clauseiq.config import load_config
from clauseiq.schemas import spec

pymupdf = pytest.importorskip("pymupdf")


@pytest.fixture(scope="module")
def folder(repo_root):
    return repo_root / load_config().get("holdout.folder")


@pytest.fixture(scope="module")
def holdout(folder) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((folder / "labels").glob("holdout_*.json"))]


@pytest.fixture
def pdfs(folder):
    if not (folder / "raw").exists():
        pytest.skip("the holdout PDFs behind the results are not in this repository")


def printed_text(folder, label) -> str:
    with pymupdf.open(folder / "raw" / label["source_file"]) as pdf:
        return " ".join(" ".join(page.get_text() for page in pdf).split())


def test_the_mix_is_the_one_in_the_config(holdout):
    counts: dict[str, int] = {}
    for label in holdout:
        counts[label["doc_type"]] = counts.get(label["doc_type"], 0) + 1
    assert counts == load_config().get("holdout.documents") and len(holdout) == 70


def test_labels_match_the_schema(holdout):
    for label in holdout:
        assert set(label["fields"]) == set(spec(label["doc_type"]).field_names)
        assert all(label["fields"][name] is None for name in label["holdout"]["empty_fields"])


def test_labels_match_the_page(pdfs, folder, holdout):
    for label in holdout:
        text = printed_text(folder, label)
        if label["is_scanned"]:
            assert not text, f"{label['doc_id']} has a text layer, so OCR would not be used"
            continue
        for name, value in label["fields"].items():
            if value is None or name == "aadhaar_number":
                continue
            # A passport prints the parts of the name separately and in capitals.
            parts = value.upper().split() if label["doc_type"] == "kyc_passport" \
                and name == "full_name" else [" ".join(value.split())]
            assert all(part in text for part in parts), (label["doc_id"], name, value)
        for name, blank in label["holdout"]["empty_fields"].items():
            assert label["fields"][name] is None
            assert (blank["printed"] or "") in text, (label["doc_id"], name)


def test_no_aadhaar_number_could_be_real(pdfs, folder, holdout):
    cards = [label for label in holdout if label["doc_type"] == "kyc_aadhaar"]
    seen = 0
    for label in cards:
        assert re.fullmatch(r"XXXX XXXX \d{4}", label["fields"]["aadhaar_number"])
        for number in re.findall(r"\b\d{4} \d{4} \d{4}\b", printed_text(folder, label)):
            digits = number.replace(" ", "")
            assert digits[0] in "01", f"{label['doc_id']} prints a number UIDAI could issue"
            assert verhoeff.passes(digits) is label["signals"]["aadhaar_checksum_valid"]
            seen += 1
    assert seen == sum(not label["is_scanned"] for label in cards) > 0


def test_about_one_empty_field_in_five_uses_uncovered_wording(holdout):
    planned = [b for label in holdout for b in label["holdout"]["empty_fields"].values()
               if not b["from_defect"]]
    uncovered = [b for b in planned if b["wording"] == "wording the rule does not cover"]
    assert (len(uncovered), len(planned)) == (6, 32)


# ---------------------------------------------------------------------------
# The published results
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def published(folder) -> dict:
    return json.loads((folder / "metrics.json").read_text())


@pytest.fixture
def scorer(repo_root, monkeypatch):
    monkeypatch.syspath_prepend(str(repo_root / "scripts"))
    import evaluate_holdout

    return evaluate_holdout


def test_each_version_ran_once_from_its_own_commit(folder):
    runs = [json.loads(line) for line in (folder / "runs.jsonl").read_text().splitlines()]
    assert len(runs) == 140
    for version, calls in (("old", 1), ("new", 0)):
        mine = [r for r in runs if r["version"] == version]
        assert len({r["doc_id"] for r in mine}) == len(mine) == 70
        assert {r["commit"] for r in mine} == {load_config().get(f"holdout.{version}_version")}
        assert {r["model_calls"] for r in mine} == {calls}


def test_scoring_the_saved_runs_again_gives_the_published_results(
        folder, holdout, published, scorer, repo_root):
    labels = {label["doc_id"]: label for label in holdout}
    runs = {v: {d: json.loads((folder / v / f"{d}.json").read_text()) for d in labels}
            for v in ("old", "new")}
    scores = {k: v for k, v in published.items() if k not in ("run", "model_check")}
    assert scorer.score(runs, labels) == scores
    assert (repo_root / "EVAL_RESULTS_V1.1.md").read_text() == scorer.render(published)
    assert "\n".join(scorer.headline(published)) in (repo_root / "README.md").read_text()


def test_what_the_readme_the_report_and_the_audit_say_in_words(published):
    """These facts are typed by hand in all three, so they are held to the metrics here."""
    changed = [(c["rule"], c["right_before"], c["right_now"]) for c in published["changed_by_rule"]]
    assert sorted(changed) == [("empty_wording", False, True)] * 18 + [("name_order", False, True)]
    cleared = set(published["old"]["doc_ids"]) - set(published["new"]["doc_ids"])
    name_rule = {c["doc_id"] for c in published["changed_by_rule"] if c["rule"] == "name_order"}
    assert len(cleared) == 6 and not cleared & name_rule
    [usual] = [r for r in published["passport_names"]["rows"]
               if r["row"] == "Surname, then Given Name(s)"]
    assert (usual["fields"], usual["old_right"], usual["new_right"]) == (8, 7, 8)
    left = published["still_wrong_in_auto_approved"]
    names = [e for e in left if e["field"] == "full_name"]
    assert (len(left), len(names), sum("," in e["stored"] for e in names)) == (6, 5, 3)
    assert published["new_errors"] == {
        "fields": [],
        "documents_no_longer_reviewed_with_a_wrong_field": ["holdout_insurance_claim_006"]}
