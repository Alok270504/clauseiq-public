"""The public website: only listed files, only recorded numbers, and nothing that should be hidden.

The checks on ``website/dist`` need the site to have been built (``npm run build`` in ``website``).
One check needs the made-up PDFs the pictures were drawn from. They are not in this repository, so
it is always skipped here. Full numbers are masked in this repository too, so they are looked for
by their shape.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mode

import pytest

pymupdf = pytest.importorskip("pymupdf")
from PIL import Image, ImageFilter  # noqa: E402

from clauseiq.ingest.ocr import read_words, select_engine  # noqa: E402
from clauseiq.privacy import find_aadhaar  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SITE, CONTENT, DIST = REPO / "website", REPO / "website/content", REPO / "website/dist"
PUBLISH = json.loads((SITE / "publish.json").read_text())
SLUGS = [d["slug"] for d in PUBLISH["documents"]]
DISCLOSURE = ("Recorded results from a real local run, except where marked Live. "
              "The sample documents are made up.")
CREDIT = "Built by Alok Mohanty with AI coding tools."
PERSONAL = re.compile(r"/(?:Users|home)/|/private/tmp|mohanty|\balok|[\w.+-]+@gmail", re.I)

built = pytest.mark.skipif(not DIST.exists(), reason="run `npm run build` in website/ first")
with_pdfs = pytest.mark.skip(reason="the PDFs the pictures were drawn from are not in this repository")


def load(path: str) -> dict:
    return json.loads((REPO / path).read_text())


def content(name: str):
    return json.loads((CONTENT / name).read_text())


def published(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file())


def not_allowed(names: list[str]) -> list[str]:
    """The names that ``publish.json`` does not list."""
    listed = []
    for name in PUBLISH["publish"]["files"]:
        listed += [name.replace("{slug}", s) for s in SLUGS] if "{slug}" in name else [name]
    listed += [f"pages/{s}-2.webp" for s in PUBLISH["publish"]["second_pages"]]
    patterns = [re.escape(name).replace(r"\{hash\}", r"[\w-]{8}") for name in listed]
    return [n for n in names if not any(re.fullmatch(p, n) for p in patterns)]


def personal(text: str) -> list[str]:
    """Personal details in a file. The author's name is allowed in the credit, word for word."""
    return PERSONAL.findall(text.replace(CREDIT, ""))


def visible(page: Path) -> str:
    """The words a visitor reads on a finished page."""
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", page.read_text(), flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<!-- -->", "", body))).split())


# ---------------------------------------------------------------------------
# The allowlist
# ---------------------------------------------------------------------------

class TestAllowlist:
    @built
    def test_everything_published_is_listed(self):
        names = [p.relative_to(DIST).as_posix() for p in published(DIST)]
        assert not_allowed(names) == []
        assert len([n for n in names if n.startswith("assets/")]) == 4, "an old build was left behind"

    @pytest.mark.parametrize("name", [
        "data/raw/loan_agreement_001.pdf", "documents/loan-1.json", ".git/config", "publish.json",
        "pages/loan-9-1.webp", "pages/loan-1-1.webp.bak", "assets/client-abcdefgh.js.map",
        "pages/claim-1-2.webp", "EVAL_RESULTS.md", ".vite/manifest.json",
    ])
    def test_anything_else_is_refused(self, name):
        assert not_allowed([name]) == [name]

    def test_the_installed_tools_are_not_tracked_or_listed(self):
        """The privacy check skips ``website/node_modules``, so nothing may leave from there."""
        if not (REPO / ".git").exists():
            pytest.skip("not a git checkout")
        folder = "website/node_modules"
        tracked = subprocess.run(["git", "ls-files", "--", folder], cwd=REPO, capture_output=True, text=True, check=True)
        assert tracked.stdout == ""
        ignored = subprocess.run(["git", "check-ignore", "-q", f"{folder}/a/b.js"], cwd=REPO)
        assert ignored.returncode == 0, "git would add the installed tools"
        assert "node_modules" not in json.dumps(PUBLISH)
        names = ["node_modules/a/b.js", "website/node_modules/a/b.js", "assets/node_modules/a.js"]
        assert not_allowed(names) == names

    @with_pdfs
    def test_the_builder_reads_only_listed_files_and_repeats_itself(self, tmp_path):
        """Watches every file it opens, and compares what it writes with what is committed."""
        script = f"""
import json, sys
from pathlib import Path
opened = set()
sys.addaudithook(lambda event, args: opened.add(str(args[0])) if event == "open" else None)
sys.path.insert(0, {str(SITE / 'scripts')!r})
import build_data, pymupdf
real = pymupdf.open
build_data.pymupdf.open = lambda p, *a, **k: (opened.add(str(p)), real(p, *a, **k))[1]
build_data.CONTENT = Path({str(tmp_path)!r})
build_data.main()
print("OPENED" + json.dumps(sorted(opened)))
"""
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, cwd=REPO, timeout=240)
        assert done.returncode == 0, done.stderr[-800:]
        opened = {Path(p) for p in json.loads(done.stdout.split("OPENED")[1])}
        inside = {p.resolve().relative_to(REPO).as_posix() for p in opened if p.is_absolute() and p.is_relative_to(REPO)}
        read = {p for p in inside if p.startswith(("data/", "docs/", "prompts/")) or p.endswith((".md", ".yaml"))}
        rules = PUBLISH["read"]
        ids = [d["id"] for d in PUBLISH["documents"]]
        listed = set(rules["results"]) | set(rules["summaries"]) | {
            t.format(id=i) for t in rules["per_document"] + rules["per_document_read_only"] for i in ids}
        assert read and read <= listed, sorted(read - listed)
        for path in published(tmp_path):
            same = CONTENT / path.relative_to(tmp_path)
            assert same.read_bytes() == path.read_bytes(), f"{same.name} is not what the builder writes"
        assert len(published(tmp_path)) == len(published(CONTENT))

    def test_the_summaries_are_the_15_written_for_this_project(self):
        """All of them, without the folder's README, and the live search has nothing else."""
        listed = PUBLISH["read"]["summaries"]
        folder = {f"data/reference/{p.name}" for p in (REPO / "data/reference").glob("*.md")}
        assert set(listed) == folder - {"data/reference/README.md"} and len(listed) == 15
        parts = content("summaries.json")
        assert {p["id"].split("#")[0] for p in parts} == {Path(p).stem for p in listed}
        by_id = {p["id"]: p["text"] for p in parts}
        for name, excerpt in content("questions.json")["excerpts"].items():
            assert by_id[name] == excerpt["text"], "the recorded and the live text must be the same"

    def test_the_folders_that_must_stay_private_are_not_listed(self):
        copied = json.dumps(PUBLISH["publish"]) + json.dumps(PUBLISH["read"]["results"] + PUBLISH["read"]["summaries"])
        for private in ("data/raw", "local", ".git", ".pdf", "holdout/raw", "answers"):
            assert private not in copied


# ---------------------------------------------------------------------------
# The numbers
# ---------------------------------------------------------------------------

class TestNumbers:
    """Worked out again here from the result files, not by the code that builds the site."""

    def test_the_original_test(self):
        m, o = load("data/out/metrics.json"), content("results.json")["original"]
        assert (o["documents"], o["commit"]) == (70, "15009de") == (m["run"]["documents"], m["run"]["git_sha"])
        assert (o["caught"], o["planted"]) == (21, 21)
        assert (o["wrong"], o["approved"]) == (len(m["auto_approval_errors"]["doc_ids"]), 40) == (11, 40)
        assert o["f1"] == m["extraction"]["overall"]["f1"]

    def test_version_1_1(self):
        h, v = load("data/holdout/metrics.json"), content("results.json")["v11"]
        for name, approved, wrong in (("old", 39, 11), ("new", 42, 6)):
            assert (v[name]["approved"], v[name]["wrong"]) == (approved, wrong)
            assert len(h[name]["doc_ids"]) == wrong and h[name]["auto_approved"] == approved

    def test_the_real_documents(self):
        marks, r = load("data/public_docs/results.json")["answers"], content("results.json")["real"]
        count = lambda outcome: sum(a["outcome"] == outcome for a in marks)  # noqa: E731
        assert (r["correct"], r["answerable"]) == (count("correct answer"), 30) == (14, 30)
        assert (r["refused"], r["no_answer"]) == (count("correct refusal"), 10) == (6, 10)
        assert r["right_page"] == sum(a["right_page_found"] is True for a in marks) == 24
        assert r["wrong"] == count("wrong answer") and r["answered_anyway"] == count("answered, but there is no answer")
        assert (r["lowest"], r["highest"]) == (12, 15)

    def test_the_settings_are_the_ones_in_use(self):
        import yaml

        cfg, s = yaml.safe_load((REPO / "config.yaml").read_text()), content("results.json")["settings"]
        assert s["weights"] == cfg["scoring"]["weights"] and s["excerpts"] == cfg["rag"]["top_k_final"]
        assert s["review_threshold"] == cfg["scoring"]["review_threshold"]
        assert content("results.json")["site"]["summaries"] == len(
            [p for p in (REPO / "data/reference").glob("*.md") if p.name != "README.md"])

    def test_each_document_says_what_the_record_says(self):
        for entry, shown in zip(PUBLISH["documents"], content("documents.json"), strict=True):
            record = load(f"data/demo/extractions/{entry['id']}.json")
            assert (shown["outcome"] == "review") == record["requires_review"], entry["slug"]
            assert shown["confidence"] == round(record["document_confidence"], 2)
            for field, seen in zip(record["fields"], shown["fields"], strict=True):
                assert (seen["name"], seen["status"]) == (field["name"], field["validation_status"])
                assert seen["confidence"] == round(field["confidence"], 2)
        wrong = load("data/out/metrics.json")["auto_approval_errors"]["doc_ids"]
        assert [d["id"] in wrong for d in PUBLISH["documents"]] == [
            d["outcome"] == "approved_wrong" for d in content("documents.json")]

    def test_no_position_is_given_for_a_scan(self):
        for d in content("documents.json"):
            assert not (d["scanned"] and any(f["box"] for f in d["fields"]))

    @built
    def test_the_bad_results_are_on_the_pages_beside_the_good_ones(self):
        home, results = visible(DIST / "index.html"), visible(DIST / "results/index.html")
        for words in ("21 of 21", "11 of 40", "11 to 6", "6 of 42", "24 of 30", "14 of 30", "6 of 10"):
            assert words in home, words
        marked = load("data/public_docs/results.json")
        assert marked["marked_by"] in home and marked["marked_by"] in results
        assert marked["questions_checked"] in results
        for words in ("14 of 30", "6 of 10", "24 of 30", "12 to 15 of 30", "95.9%"):
            assert words in results, words


# ---------------------------------------------------------------------------
# What the pages must say
# ---------------------------------------------------------------------------

@built
class TestWords:
    @pytest.fixture(scope="class")
    def pages(self) -> dict[str, str]:
        return {p.relative_to(DIST).as_posix(): visible(p) for p in DIST.rglob("*.html")}

    def test_every_page_says_that_the_results_are_recorded(self, pages):
        assert len(pages) == 18
        for name, words in pages.items():
            assert DISCLOSURE in words, name

    def test_every_page_ends_with_who_built_it(self, pages):
        for name in pages:
            footer = (DIST / name).read_text().split("<footer")[1].split("</footer>")[0]
            assert footer.count(CREDIT) == 1, name
            assert pages[name].count("Mohanty") == 1, name

    def test_no_page_still_says_that_no_model_is_running(self, pages):
        files = [*DIST.rglob("*.html"), *DIST.rglob("*.js"), SITE / "worker/api.ts", SITE / "README.md"]
        for path in files:
            assert not re.search(r"no (ai )?model is running|there is no model|only look up recorded", path.read_text(), re.I), path.name

    def test_the_live_test_is_kept_apart_from_the_real_documents(self, pages):
        """Its own section, last, in smaller type, and with what makes it an easy test beside it."""
        results, live = json.loads((SITE / "live/results.json").read_text()), content("results.json")["live"]
        count = lambda outcome: sum(q["outcome"] == outcome for q in results["questions"])  # noqa: E731
        assert (live["correct"], live["wrongly_refused"], live["refused"]) == (
            count("correct"), count("wrongly refused"), count("correct refusal"))
        assert live["answerable"] == live["correct"] + live["wrong"] + live["wrongly_refused"]
        assert content("home.json")["live"] == live
        page = (DIST / "results/index.html").read_text()
        real, own = page.split('<section id="real"')[1].split("</section>")[0], page.split('<section id="live"')[1].split("</section>")[0]
        assert page.index('<section id="real"') < page.index('<section id="live"')
        size = lambda part: float(re.search(r'class="figure text-\[([\d.]+)rem\]', part)[1])  # noqa: E731
        assert size(real) > size(own) and 'class="squares"' in real and 'class="squares"' not in own
        words = pages["results/index.html"]
        for needed in (f"{live['correct']} of {live['answerable']} questions were answered correctly. This was an easy test: "
                       "the questions were written from the same 15 short summaries that hold the answers. "
                       "The live models have never been tried on real documents.",
                       "The last is of the live models on this site, which are a different system.", live["marked_by"],
                       f"on {live['pages']} sample pages {results['later']} {live['right']} of {live['readable']}"):
            assert needed in words, needed

    def test_both_live_parts_say_what_they_are(self, pages):
        """Before anything is sent, on the page itself, so it is there without any script."""
        ask = pages["ask/index.html"]
        script = next(DIST.glob("assets/client-*.js")).read_text()
        for words in ("Do not type personal details.", "Cloudflare processes your question", "This site does not store it",
                      "a pretrained Google model that Cloudflare runs", "It is not the model I tested on my Mac",
                      "the published scores do not apply to it", "keeps a scrambled form of your network address, "
                      "made with a secret key, and deletes it every day"):
            assert words in ask, words
        for words in ("Read this page live", "Based on short summaries written for this project. They may be "
                      "incomplete or out of date. Not legal advice."):
            assert words in script, words

    def test_the_models_instructions_and_the_key_stay_out_of_the_public_files(self):
        settings = json.loads((SITE / "live/settings.json").read_text())
        public = b"".join(p.read_bytes() for p in published(DIST)).decode("utf-8", "ignore")
        for line in settings["answer"]["system"] + settings["page"]["system"]:
            assert len(line) < 40 or line not in public
        key = SITE / ".dev.vars"
        if key.exists():
            assert key.read_text().split("=", 1)[1].strip() not in public
        if (REPO / ".git").exists():
            tracked = subprocess.run(["git", "ls-files", "--", "website"], cwd=REPO, capture_output=True, text=True, check=True)
            assert "dev.vars" not in tracked.stdout
            assert subprocess.run(["git", "check-ignore", "-q", "website/.dev.vars"], cwd=REPO).returncode == 0

    def test_the_live_results_belong_to_the_live_setup_as_it_is(self):
        """A change to the models, instructions, search or marking rules needs a new test first."""
        results = json.loads((SITE / "live/results.json").read_text())
        for name, tested in results["frozen_sha256"].items():
            assert hashlib.sha256((SITE / name).read_bytes()).hexdigest() == tested, f"{name} is not what was tested"
        said = (REPO / "EVAL_RESULTS_LIVE.md").read_text()
        count = lambda outcome: sum(q["outcome"] == outcome for q in results["questions"])  # noqa: E731
        for line in (f"| Correct | {count('correct')} |", f"| Wrong | {count('wrong')} |",
                     f"| Wrongly refused | {count('wrongly refused')} (q12) |", f"| Correctly refused | {count('correct refusal')} |",
                     f"| Readable fields read correctly | {results['page_counts']['right']} of {results['page_counts']['readable']} |",
                     f"| Covered fields given a made-up value | {results['page_counts']['made_up']} of {results['page_counts']['covered']} |"):
            assert line in said, line
        for words in (results["marked_by"], results["later"]):
            assert words in " ".join(said.split()), words

    def test_the_free_plan_is_all_it_can_use(self):
        """Nothing here may need a payment: a paid-only model, a gateway, or storage of questions."""
        text = re.sub(r"^\s*//.*$", "", (SITE / "wrangler.jsonc").read_text(), flags=re.M)
        assert sorted(json.loads(text)) == sorted([
            "name", "main", "compatibility_date", "assets", "ai", "durable_objects", "migrations", "workers_dev",
            "preview_urls", "observability", "send_metrics"])
        assert json.loads(text)["observability"] == {"enabled": False} and json.loads(text)["preview_urls"] is False
        settings = json.loads((SITE / "live/settings.json").read_text())
        assert settings["limits"]["daily_units"] <= 6000 < 10_000

    def test_the_documents_page_says_the_samples_are_not_typical(self, pages):
        words = pages["documents/index.html"]
        assert "hand-picked" in words and "not typical" in words and "15009de" in words

    def test_the_ask_page_says_where_its_answers_come_from(self, pages):
        words = pages["ask/index.html"]
        assert "15 short summaries" in words and "14 of 30" in words and "the system on my Mac got only" in words
        assert 'href="/results#real"' in (DIST / "ask/index.html").read_text()

    def test_how_it_works_makes_no_large_claims(self, pages):
        words = pages["how-it-works/index.html"]
        for needed in ("pretrained", "I did not train any of them", "not in production", "not been tested at scale"):
            assert needed in words
        for page, text in pages.items():
            assert not re.search(r"encrypt|blockchain|reinforcement", text, re.I), page


# ---------------------------------------------------------------------------
# Privacy
# ---------------------------------------------------------------------------

FULL = {
    "PAN": r"\b[A-Z]{5}\d{4}[A-Z]\b", "IFSC": r"\b[A-Z]{4}0[A-Z0-9]{6}\b", "claim": r"\bCLM\d{10}\b",
    "policy": r"\bPOL/\d\d/\d{7}\b", "passport": r"\b[A-Z]\d{7}\b", "customer": r"\bCUST\d{4}\b",
    "Aadhaar": r"\b\d{4} \d{4} \d{4}\b", "date of birth": r"Date of [Bb]irth\W{0,20}\d\d/\d\d/\d{4}",
    "long number": r"(?<![\w.-])\d{9,12}(?![\w.-])",
}


def full_values(text: str, *, code: bool = False) -> list[str]:
    """The kinds of full value in a text. Program code has long numbers of its own."""
    return [kind for kind, shape in FULL.items()
            if re.search(shape, text) and not (code and kind == "long number")]


NAMES = ["HDFC", "State Bank of India", "Kotak", "Punjab National", "Bank of Baroda", "Canara", "ICICI", "Sahyog",
         "Telangana Southern", "Nirmal Nursing", "Shree Auto", "Apex Care", "Bharat General", "Deccan Health", "Pragati"]
OFFICIAL = ["Government of India", "Unique Identification", "Aam Aadmi", "INCOME TAX DEPARTMENT", "GOVT. OF INDIA",
            "REPUBLIC OF INDIA", "PASSPORT", "Officially Valid", "Permanent Account Number Card"]


class TestPrivacy:
    @pytest.mark.parametrize("folder", [CONTENT, DIST, SITE / "src", SITE / "worker", SITE / "live"], ids=lambda p: p.name)
    def test_no_file_holds_a_full_value_or_a_personal_detail(self, folder):
        """Every file is read as text, whatever its name ends in."""
        if not folder.exists():
            pytest.skip("run `npm run build` in website/ first")
        for path in published(folder):
            text = path.read_bytes().decode("utf-8", "ignore")
            where = path.relative_to(SITE)
            assert personal(text) == [], where
            if path.suffix != ".webp" and path.suffix != ".woff2":
                assert full_values(text, code=path.suffix in {".js", ".ts", ".tsx"}) == [], where
                assert not [n for n in NAMES if n.lower() in text.lower()], where
            if path.suffix in {".json", ".html", ".txt", ".css"}:
                assert find_aadhaar(text) == [], where
                assert not re.search(r"\b[A-Z]{5}\d{4}[A-Z]\b|\b[A-Z]{4}0[A-Z0-9]{6}\b|\b[6-9]\d{9}\b", text), where

    @pytest.mark.parametrize("kind,value", [
        ("PAN", "ABCPE1234F"), ("IFSC", "HDFC0001234"), ("claim", "CLM2026000001"), ("policy", "POL/10/1234567"),
        ("passport", "P1234567"), ("customer", "CUST0001"), ("Aadhaar", "1234 5678 9010"), ("long number", "12345678901"),
        ("date of birth", "Date of Birth : 01/02/1990")])
    def test_a_planted_value_would_be_found(self, kind, value):
        """The check above has to be able to fail."""
        assert full_values(f"before {value} after") == [kind]

    def test_only_the_credit_may_name_the_author(self):
        assert personal(f"<p>{CREDIT}</p>") == []
        # Made up from parts, so that this file does not hold an address.
        for planted in ("someone" + "@gmail.com", "/Us" + "ers/someone/site", "/ho" + "me/someone/site",
                        "Alok Mohanty", CREDIT.replace("AI coding", "other")):
            assert personal(f"{CREDIT} {planted}"), planted

    def test_the_fields_show_only_what_was_agreed(self):
        fields = {(d["slug"], f["name"]): f["value"] for d in content("documents.json") for f in d["fields"]}
        shown = {"aadhaar_number": 4, "pan_number": 4, "loan_account_number": 4, "claim_number": 4,
                 "policy_number": 4, "consumer_number": 4, "passport_number": 2}
        for (slug, name), value in fields.items():
            if name in shown and value:
                assert len(re.sub(r"[• ]", "", value)) == shown[name], (slug, name)
            if name == "ifsc_code":
                assert value.replace("•", "") == ("O" if slug == "loan-3" else ""), slug
            if name == "date_of_birth":
                assert re.fullmatch(r"••/••/\d{4}", value), slug
            if name in ("bank_name", "service_provider", "hospital_or_garage"):
                assert value == "Name covered", slug
            if name == "address":
                assert value.startswith("••,") and value.endswith("••••••"), slug

    def test_the_real_document_marks_carry_no_answer_or_quote(self):
        for mark in content("results.json")["real"]["marks"]:
            assert set(mark) == {"id", "language", "outcome", "reason", "close_call"}

    def test_pictures_carry_no_hidden_data(self):
        for path in (CONTENT / "pages").glob("*.webp"):
            with Image.open(path) as image:
                assert not {"exif", "xmp", "icc_profile", "comment"} & set(image.info), path.name

    @pytest.mark.skipif(select_engine() == "none", reason="no OCR engine installed")
    def test_no_picture_shows_a_full_value_a_company_or_an_official_heading(self):
        paths = sorted(p for p in (CONTENT / "pages").glob("*.webp") if re.search(r"-\d\.webp$", p.name))
        assert len(paths) == 16

        def read(path: Path) -> str:
            with Image.open(path) as image:
                return " ".join(w.text for w in read_words(image.convert("RGB")))

        with ThreadPoolExecutor(4) as pool:
            for path, text in zip(paths, pool.map(read, paths), strict=True):
                assert len(text) > 100, f"{path.name} could not be read"
                # OCR reads the dots that cover a number as zeros.
                assert full_values(re.sub(r"\b[0Oo.]{5,}(?=\d{2,4}\b)", "", text)) == [], path.name
                squashed = re.sub(r"[^a-z0-9]", "", text.lower())
                for word in [*NAMES, *(OFFICIAL if path.name.startswith("identity") else [])]:
                    assert re.sub(r"[^a-z0-9]", "", word.lower()) not in squashed, path.name

    @pytest.mark.skipif(select_engine() == "none", reason="no OCR engine installed")
    def test_every_picture_is_marked_synthetic(self):
        """Turned level, the mark across the page can be read like any other word."""
        paths = [p for p in sorted((CONTENT / "pages").glob("*.webp")) if "small" not in p.name]

        def read(path: Path) -> str:
            with Image.open(path) as image:
                # The lower mark, on the empty half of the page.
                grey = image.convert("L").filter(ImageFilter.GaussianBlur(3))      # a scan is grainy
                middle, paper = (image.width / 2, image.height * .8), mode(grey.getdata())
                # Keep only the pale shade the mark is drawn in, and make it black.
                mark = grey.point(lambda v: 0 if paper - 45 < v < paper - 12 else 255)
                level = mark.rotate(-24, fillcolor=255, center=middle, resample=Image.BICUBIC)
                band = level.crop((0, int(image.height * .70), image.width, int(image.height * .90)))
                small = band.resize((350, round(350 * band.height / band.width)))   # OCR expects small print
                return " ".join(w.text for w in read_words(small.convert("RGB")))

        with ThreadPoolExecutor(4) as pool:
            for path, text in zip(paths, pool.map(read, paths), strict=True):
                assert "SYNTHETIC" in text.upper().replace(" ", ""), (path.name, text[:60])
