# ClauseIQ

**Reads loan, insurance and identity documents, checks its own work, and sends what doesn't add up
to a person.**

**[Try the live demo](https://clauseiq.clauseiq-demo.workers.dev)** · [Results](#results) ·
[What is not in this repository](#what-is-not-in-this-repository)

ClauseIQ is document processing for Indian banks and insurers. It extracts the fields a bank needs
from KYC documents, loan agreements and insurance claims, checks them against rules, and decides
whether a document can be approved or needs a person. It also answers compliance questions with
citations, and is meant to refuse when it has no answer.

Built by Alok Mohanty with AI coding tools. It is a portfolio project. It is not in production and has
not been tested at scale.

## Two results to know first

| | |
|---|---|
| **14 of 30** | questions answered correctly on real public documents. Of 10 questions with no answer, it refused only 6. |
| **6 of 42** | documents approved without a person still had a wrong field, in the newest version. Before two rules were added it was 11 of 39. |

The first test used 11 real documents from insurers, lenders and regulators. The second used 70
made-up documents. The [results](#results) say how each was measured, and what went better.

## How it runs

**All inference runs locally** through Ollama. No API key and no spend. Documents are processed on
your own machine rather than sent to an extraction vendor, so the DPDP Act 2023 data-residency
position is architectural rather than contractual. (The public demo is a separate website. It
replays recorded results, and has a small live part that Cloudflare runs.)

It is not network-silent. The embedding library contacts Hugging Face, and `make run`
leaves Streamlit's usage statistics on. No code was found that sends document content, but
this has not been confirmed by capturing network traffic.

```bash
make setup && make data && make index && make run
```

That is all you need: the console runs the pipeline in its own process. A **FastAPI
backend** is also included as an optional second surface over the same code: `make api`
for the API alone, or `make dev` to run both with the console calling the API over HTTP.
**[RUNNING.md](RUNNING.md)** has step-by-step instructions, plus troubleshooting.

## What is not in this repository

This is a clean copy of a private working repository, in a single commit. Some files were left out so
that nothing here could be mistaken for a real identity document or a company's own paper.

| Left out | What no longer works because of it |
|---|---|
| The 70 made-up PDFs behind the original results | **Replaying the original run.** `make data` makes the same documents again, but marked SYNTHETIC and with Aadhaar numbers that are never issued. The saved model answers do not match them, so `make extract` runs the model itself, and gives different figures from the published ones. |
| The 70 made-up PDFs of the v1.1 test, and its earlier versions of the code | **Running that test again** (`scripts/run_holdout.py`). Scoring the saved answers still works: `make holdout-eval`. |
| 90 page images from the recorded run | **The page beside the fields** in `make demo`. Everything else in that demo works. |
| The PDFs the website's pictures were drawn from | **Redrawing those pictures** (`npm run data` in `website/`). The finished pictures are here, and the site builds. |
| The 11 real documents, their text and exact quotes | **Asking the 40 questions again** (`scripts/run_public_docs.py`). [sources.json](data/public_docs/sources.json) links to the originals. |

In the saved results, PAN, passport and account numbers are masked to their last characters. They
were made up too. Where the model misread one, the wrong character is still shown. No score changed:
every saved field is judged exactly as it was before masking. IFSC codes, claim numbers and policy
numbers are made up and shown in full.

Commit numbers in the results, such as `15009de`, belong to the private repository. They are kept
because the results record them, but they lead nowhere here.

The made-up documents use the names of real banks, power companies and government departments, as
real forms would. None of them had any part in this project.

---

## The problem

A bank onboarding a retail customer collects four or five documents, keys roughly a dozen
fields from each, and cross-checks them against one another and against the customer
master. The work is high-volume, low-judgement, and unforgiving: a mistyped PAN or a
stale address proof is a regulatory finding, and a missed name mismatch is how a mule
account gets opened.

Full automation is the wrong goal. A model that is confidently wrong on a loan principal
is worse than no model, because nobody checks it. The useful goal is a system that is
**right most of the time and honest about the rest**, so the humans look at the documents
that need looking at.

That is what the numbers below are measuring: not just accuracy, but whether the
confidence score can be trusted to decide what a human sees.

## What it does

| | |
|---|---|
| **Ingest** | pdfplumber text layer; PyMuPDF rasterization; tesseract OCR fallback with per-word confidence |
| **Classify** | keyword rules first, model only when the rules are not decisive |
| **Extract** | local LLM with JSON-schema-constrained decoding, one schema per document type |
| **Correct** | two rules applied to the model's answer: wording such as "Not declared" in an empty field is stored as a blank, and a name printed in parts is put given names first. The model's own answer is kept beside the result |
| **Validate** | PAN format and holder type, IFSC, Aadhaar Verhoeff checksum, date logic, utility-bill recency, EMI reconciliation, name check against one supplied reference name (skipped when there is none, as with console uploads) |
| **Score** | weighted blend of model confidence, validator outcome and OCR quality |
| **Route** | above threshold auto-approves; below it, or any validator failure, goes to a human |
| **Explain** | every field carries its source page, a verbatim evidence span and its confidence |
| **Audit** | append-only hash-chained log of every extraction, correction and decision |
| **Ask** | hybrid retrieval over a regulation corpus, cited answers, explicit refusals |

## Architecture

```mermaid
flowchart TB
    PDF[PDF document] --> ING

    subgraph ING[Ingest]
        direction TB
        TXT[pdfplumber<br/>text layer] -->|thin or empty| RAS[PyMuPDF<br/>rasterize]
        RAS --> OCR[tesseract OCR<br/>per-word confidence]
        TXT -->|sufficient| MASK
        OCR --> MASK[Aadhaar checksum<br/>then mask to last 4]
    end

    MASK --> CLS{Keyword rules<br/>decisive?}
    CLS -->|yes, most documents| SCH[Per-type Pydantic schema]
    CLS -->|no| LLMC[Model classifier<br/>closed set]
    LLMC --> SCH

    SCH --> EXT[Local LLM<br/>schema-constrained JSON]
    EXT --> FIX[Correction rules<br/>empty wording · name order]
    FIX --> VAL[Rule validators<br/>PAN · IFSC · Verhoeff · dates<br/>EMI · reference name]
    VAL --> SCORE[Confidence blend<br/>model + validator + OCR]

    SCORE --> GATE{Above threshold<br/>and no failures?}
    GATE -->|yes| AUTO[Auto-approved]
    GATE -->|no| QUEUE[Human review queue]

    QUEUE --> REV[Reviewer: page image<br/>beside extracted fields]
    REV --> ACT[Approve · Override · Escalate]

    AUTO --> ART[Audit-ready JSON]
    ACT --> ART
    ACT --> LOG[(Append-only audit log<br/>hash-chained)]
    ART --> LOG

    subgraph RAG[Compliance Q&A]
        direction TB
        Q[Question] --> HYB[BM25 + vector]
        HYB --> RRF[Reciprocal Rank Fusion]
        RRF --> EVG{Evidence above<br/>threshold?}
        EVG -->|no| REFUSE[Insufficient evidence<br/>refused before the model runs]
        EVG -->|yes| ANS[Cited answer]
        ANS --> CHK[Resolve every citation<br/>against retrieved chunks]
    end

    LOG --> RAG
```

## Results

Every number in this first table comes from an actual run over the 70-document labelled corpus,
before v1.1. The Q&A rows come from question sets of their own. Full tables, definitions and
caveats are in **[EVAL_RESULTS.md](EVAL_RESULTS.md)**.

<!-- RESULTS_START -->

| Metric | Result |
|---|---|
| Field extraction F1, all documents | **95.9%** |
| Field extraction F1, text layer | 98.2% |
| Field extraction F1, OCR'd scans | 88.7% |
| Document type classification | 100.0% (100.0% by keyword rules, no model call) |
| Injected defects (21) detected | 100.0% (21/21) |
| Injected defects (21) caught by routing | **100.0%** |
| Extraction errors on documents with no injected defect | **Of the 49 documents with no injected defect, 20 had an extraction error; routing caught 9 and auto-approved 11 (45% caught)** |
| Wasted review rate | 0.0% (vs 18.4% counted naively) |
| Auto-approved without a human | 57.1% (40/70). **11 of 40 auto-approved documents contain a wrong field: "Not declared" or "Not applicable" read as a name (8), passport names in reversed order (3)** |
| Confidence calibration error (ECE) | 0.028 |
| Compliance Q&A citation precision, on the 15 summaries | 94.2% |
| Correct refusals on unanswerable questions, on the 15 summaries | **100.0%** |
| Fabricated citations, on the 15 summaries | 0.0% |
| The same Q&A on 11 real documents: correct answers | **14 of 30** |
| The same Q&A on 11 real documents: correct refusals on unanswerable questions | **6 of 10** |
| The same Q&A on 11 real documents: answers citing something never shown | 5 of 40 |
| Mean model latency per document | 93.5s |
| Total API spend | **$0.00** |

Run on 70 documents with `gemma3:4b` (prompt `extract_v1@1`, OCR `tesseract`, commit `15009de`) at temperature 0.0 with a fixed seed, so these figures reproduce rather than drift.

Two of these deserve reading together. The gap between the text-layer and OCR rows is what scanning costs, measured rather than assumed. And the injected-defect rows cover only defects a rule was written to catch, so read them with the row below: it shows how routing handled errors nobody planted.

<!-- RESULTS_END -->

### The same Q&A on real documents

The published Q&A numbers come from **15 short summaries written for this project**. On 26 December
2026 the same Q&A, unchanged, was asked 40 new questions on **11 real documents** from LIC, National
Insurance, Tata AIG, PNB Housing, AU Small Finance Bank, Cent Bank Home Finance, IRDAI and RBI.
**It did much worse.**

| | 15 summaries (published) | 11 real documents |
|---|---|---|
| Questions | 36, of which 6 have no answer | 40, of which 10 have no answer |
| Correct answers | not measured | **14 of 30** |
| Correct refusals, when there is no answer | 100.0% (6 of 6) | **6 of 10** |
| Refused although the answer is there | 0.0% (0 of 30) | 3 of 30 |
| Search found the right source | 100.0% (right document) | 24 of 30 (right page) |
| Citations | 94.2% of cited documents were right | 18 of 27 answers cite a right page |
| Answers citing something never shown | 0.0% (0 of 36) | 5 of 40 |

By language, correct answers were 13 of 26 in English, 1 of 2 in Hindi and 0 of 2 in Telugu.

- **13 answers were wrong**, and 4 more answered a question that has no answer. The worst one made
  up a 30-day deadline for the RBI Ombudsman, with a citation.
- **The search missed the fact in 9 of the 16 failures.** In the other 7 the model had it and still
  got it wrong, for example by reading the wrong row of a fee table.
- **The evidence threshold refused nothing.** Every refusal came from the model.
- **This is one run of 40 questions on 11 documents**, with only 3 questions each in Hindi and
  Telugu. Q16, Q20 and Q25 are close calls: depending on how they are marked, the correct count is
  12 to 15 of 30.
- **Nobody checked it by hand.** From the project owner: "Marks were suggested by one AI and reviewed
  by another. I accepted them without checking each one myself." Questions and expected answers were
  drafted by one AI and checked against the PDFs by another. They have not been checked by a person.
- **Nothing has been fixed.** The known problems are listed with the results, and any fix has to be
  tested on new questions, not these 40.

Every wrong answer, and why it failed, is in
**[EVAL_RESULTS_PUBLIC_DOCS.md](EVAL_RESULTS_PUBLIC_DOCS.md)**.

### v1.1: two correction rules, tested on new documents

The 11 auto-approved documents with a wrong field had two causes. Where a form prints wording such
as "Not declared" in an empty field, the model returned it as a value. Where a passport prints the
surname first, the model sometimes kept that order. v1.1 has a rule for each, applied after the
model has answered. The model's own answer is kept beside the result with the name of the rule,
and the console shows both.

The rules were designed on the documents above, so they were tested on 70 new ones, generated
after the rules were committed. **The new documents are still synthetic, and made by the same
author.** Their mix is different, so these scores cannot be compared with the table above. The
comparison is between the old and new versions, on the same documents and the same model answers:

<!-- V1.1_START -->

| | Old version | New version |
|---|---|---|
| Auto-approved documents | 39 of 70 | 42 of 70 |
| **Auto-approved documents with a wrong field** | **11 of 39** | **6 of 42** |
| Field F1 | 93.8% | 95.6% |
| Fields with a value | 503 right, 20 wrong, 25 invented, 1 missed | 504 right, 19 wrong, 7 invented, 1 missed |
| New errors caused by the fix | | 1 |

Of the 32 empty fields, 8 were stored as blank by the old version and 26 by the new one: 25 of 26 with wording the rule covers, and 1 of 6 with wording it does not. Of the 14 passport names, 8 were right before and 9 after: 9 of 11 in layouts the rule covers, and 0 of 3 in the one it does not.

<!-- V1.1_END -->

What this shows:

- **The rule for empty fields did the work.** It changed 18 fields, all correctly, and cleared 6 of
  the 11 documents. Most of that wording was known when the rule was written, so this shows that
  the rule works, not that its list is complete.
- **The rule for names is barely tested.** It changed one name, correctly, in a document that was
  going to a person anyway. The model reversed only 1 of the 8 names in the usual passport layout,
  so none of the improvement comes from this rule.
- **The fix caused one new error.** The old version stored "N/A" as a claim's nominee. A validator
  flagged that, so a person saw the document. The new version stores a blank, nothing is flagged,
  and the document is auto-approved with "No treatment taken" as the hospital, which is wording the
  rule does not cover.
- **6 of the 42 auto-approved documents still have a wrong field.** One is that new error. The other
  five are names: three printed as "SURNAME, GIVEN" on one line, which the rule does not cover, and
  two where the model left out the surname. The name check passed all five, because it ignores word
  order and accepts a partial match.

The full tables, and every field a rule changed, are in
**[EVAL_RESULTS_V1.1.md](EVAL_RESULTS_V1.1.md)**.

## Product decisions

The interesting parts of this project are the trade-offs, not the pipeline.

### Why a human in the loop, rather than chasing full automation

The failure that matters in BFSI document processing is not a missed field; it is a
**confidently wrong** field, because nobody re-checks a value the system reported as
certain. Routing exists to convert that failure mode into a cheaper one: a clean document
getting a second look.

So the routing rule favours **recall over precision**: any validator
failure goes to a human, whatever the score. That is a design choice, not a tuned setting.
Checking a flagged document is assumed to take a reviewer about two minutes, the same
assumption the review-effort estimate uses. Letting a name mismatch through can mean a
regulatory finding, and possibly a mule account.

### What happened when I checked whether the confidence threshold does anything

This is the finding I would lead with in an interview, because it is the one that nearly
went unnoticed.

The design intent was conventional: blend the model's confidence with validator outcomes
and OCR quality, then route anything below a threshold to a human. I set the threshold to
0.70 and wrote a justification about picking it from the calibration curve.

Then I swept it. **Every threshold from 0.50 to 0.90 produces an identical split.** The
threshold is inert: no document in this corpus is routed because of its confidence score.
Thirty documents are forced to review by a hard rule (a failed validator, a failed
Aadhaar checksum, an ingestion error), and the remaining forty all score between
0.933 and 0.990, so the threshold would have to exceed 0.93 before it changed a single
decision. The deterministic validators are doing all of the routing work.

Three consequences, all of them reported rather than papered over:

1. **It reframes the 100% on injected defects.** Every defect injected into this
   corpus is one a deterministic rule can catch: a malformed PAN, a broken checksum, an
   instalment that does not reconcile. Perfect recall is a property of the corpus meeting
   the validators, not evidence that the confidence score works. The honest headline is
   "the rules caught all 21 defects planted for them to catch".
2. **The score missed the errors the rules did not catch.** Of the 49 documents with no
   injected defect, 20 had an extraction error; routing caught 9 and auto-approved 11 (45%
   caught). Those 11 documents passed every rule that applied, scored 0.933 or higher
   (0.9625 to 0.9900), and the score did not flag them.
3. **The threshold stays as a fallback.** It costs nothing and is the only thing that would
   catch a document where every validator passes but the model reported low confidence or
   OCR quality was poor. It did not help with these 11, which scored well above it.

I deliberately did **not** raise the threshold to ~0.95 to make it look active. Tuning a
number until it appears to be doing something, with no evidence that the documents it
would newly flag are actually defective, is reverse-engineering a justification.

### The confidence score is also poorly calibrated on its own, which is why it is a blend

The model's self-reported confidence has almost no discriminative power: 540 of 542
graded fields (541 with a value, plus one wrongly left blank) land in the 0.9 to 1.0 band with a mean of 0.996, while actual accuracy in
that band is 94.8%. It says "certain" about nearly everything.

This is why the score is a blend rather than the model's word alone. The weights in
`config.yaml` are 0.45 for the model's self-report, 0.40 for the validator outcome and
0.15 for OCR quality. Routing does not rest on that blend, though: a validator failure
sends a document to a human whatever its score, and the threshold sweep above shows the
validators doing all of the routing work. The blended score reaches an Expected Calibration
Error of 0.028 against 0.048 for the raw self-report.

That lower error does not mean the score separates right from wrong. Among the 25 asserted
fields that failed validation, the 10 wrong ones were all on scans and scored just under
0.60, and the 15 correct ones were all on native text and scored 0.60. Both groups got the
same validator score, so OCR quality is what separated them.

The general lesson: a small model's stated confidence is a number, not a measurement.
Treating it as a measurement without checking is how a routing system ends up
auto-approving its own mistakes.

### Why citations, and why refusal is a feature

An uncited answer to a compliance question is worse than no answer, because it cannot be
checked and it carries the authority of the system. So the Q&A path has two guards:

1. **Before the model runs**, the retrieval evidence score is compared to a threshold. Too
   weak, and the refusal is returned without a model call. The decision is deterministic
   and cannot be talked out of by a persuasive generation.
2. **After the model runs**, every citation is resolved against the chunks actually
   retrieved. A citation pointing at something that was never in context is a fabrication,
   and it is reported as one rather than displayed as a source.

The evidence threshold is the midpoint of the gap between 10 on-topic and 6 clearly
off-topic questions, which was an easy test. In the labelled set, the three harder
unanswerable questions scored 0.325 to 0.427, above the 0.32 threshold. The model refused
those, not the gate. Details in `config.yaml`.

**On real documents neither guard was enough.** The threshold refused none of the 40 questions, and
5 answers cited an excerpt the model was never shown. The second guard did report those.

### Latency versus cost, and why that trade looks unusual here

Running locally inverts the usual calculus. There is no per-document cost, so cost
discipline stops being about tokens and becomes about **wall clock and memory**.

That changed two decisions. Document classification uses keyword rules first and calls the
model only when the rules are not decisive, because a PAN card announces itself with
"Income Tax Department" and paying a model to read a letterhead buys nothing. And the
model was chosen by measurement under the machine's real memory ceiling rather than by
parameter count: the bakeoff in [ASSUMPTIONS.md](ASSUMPTIONS.md) found that the candidate
with fewer weights on disk used **more** memory resident, and that a 7B model did not
finish the sample at all on 8 GB because it swapped.

The local model was not compared with a hosted one. Slower and less accurate extraction
would be expected, but neither was measured. What the choice bought is data residency and
zero marginal cost.

### Why the response cache is committed

Temperature is 0 with a fixed seed, and every model response is cached keyed on
`(doc_hash, prompt_version, model, params)`. The cache is **committed to the repository** as
evidence of what the model said. In the private repository it also lets the results be replayed
without running a model. **Here it cannot**, because the documents it answers are
[not included](#what-is-not-in-this-repository). Changing a prompt changes the key, so cached
answers can never be silently attributed to a prompt that did not produce them.

## Honesty rules this project holds itself to

Portfolio projects are where metrics go to get inflated, so these are the guards.

- **A stub does not write the results file by default.** The model-free backend writes
  `EVAL_RESULTS_BASELINE.md` instead of `EVAL_RESULTS.md`. This prevents accidents, not
  intent: the evaluator's `--out` and `--backend` options can override it. The filenames differ rather than relying on a banner, because a banner can be stripped
  or skimmed past.
- **Estimates are never dressed as measurements.** The review-effort comparison is an
  estimate. Its per-document minute assumptions are stated inline every time the figure
  appears, and the measured share of documents routed to review is never blended with the
  assumed human timings into one number.
- **A derived figure says so.** The hosted-API cost comparison is measured local token
  counts multiplied by published list prices. ClauseIQ spent nothing, and the figure is
  labelled as derived wherever it appears.
- **Every artifact carries provenance**: mode, model, prompt version, OCR engine and git
  commit. Any number can be traced to the run and the code that produced it.
- **The corpus asserts its own properties.** The generator refuses to emit a "scanned"
  document that still has a text layer, because a scan with recoverable text would mean
  the OCR path was never exercised and the OCR metrics were quietly text-layer metrics.

## Privacy: Aadhaar handling

Aadhaar numbers are masked down to the last four digits in extracted text, in page images,
and in the copy kept of an uploaded PDF.

**Text.** Page text is Verhoeff-verified while the number is still present, then **redacted before
the text is returned**. Everything that reads the text, the language model included, sees only
`XXXX XXXX 1234`. The model therefore cannot extract or echo a full number, because it
never receives one. Ground-truth labels store the masked form too, so even the
evaluation set holds only the last four digits.

This is the difference between redacting at ingestion and redacting at display: the latter
leaves the full value in storage, in logs, in backups and in everything derived from them.

**Page images.** `src/clauseiq/ingest/masking.py` finds the number with OCR, covers its
first eight digits and any QR code, then reads the page again to check. Writing it cannot
read is covered too. If a page looks as though it holds a number that was never located, the
whole page is replaced by a "Page hidden" placeholder and the document goes to a human.

**Uploads.** The original file is not kept. What is saved is a PDF rebuilt from the masked
page images, and the original's SHA-256 is recorded in the artifact and the audit log, so a
file shown later can be proved to be, or not to be, the one that was processed.

`make privacy` checks text, databases, images, PDFs and file names, and takes a few minutes
because it reads every image. There is no CI set up.

**What this does not cover.** [The audit](docs/audit-2026-12-25.md) lists every known limit, and
[masking-explained.md](docs/masking-explained.md) explains the whole thing in plain language.
The main ones:

- A number under a stamp, or handwritten, can be missed when nothing near it says Aadhaar. So
  can one on a very poor scan. No real card has been tried, only this corpus and drawn ones.
- OCR reads English only. Text in other scripts, photographs and signatures are often covered
  because they cannot be read.
- Input PDFs that `make data` writes to `data/raw/` contain full numbers, because a real Aadhaar
  document does. They are made up, start with 0 or 1, which UIDAI never issues, and git ignores
  them. Every page is marked SYNTHETIC.
- While a scanned page is being read, OCR holds it in a temporary file for a moment.

## Two surfaces, one pipeline

`src/clauseiq/` is a **library**, not a web service. Both the console and the API call the
same `clauseiq.service` layer, so they cannot drift apart in behaviour:

```
clauseiq.service  ──┬──> Streamlit console (:8501)
                    └──> FastAPI backend   (:8000, optional)
                               │
                         Ollama (:11434)
```

The service layer returns **plain JSON-ready dicts**, which is the decision that makes the
split cheap. `clauseiq.client.ApiClient` mirrors it method for method and shape for shape,
so the console switches between in-process and over-HTTP with one config line and no page
changes. Had the layer returned rich objects, every page would have needed a second
rendering path for deserialised data, and the split would have added a layer without
adding a capability. A test compares the two surfaces' method names, so adding an
operation to one and forgetting the other fails the suite.

The API is worth having for the reasons an API is usually worth having: other systems can
integrate with it, it has generated OpenAPI docs at `/docs`, and it is the shape a real
deployment needs when several clients share one pipeline. It is **not** required to use
ClauseIQ, and the default stays in-process because that has the fewest moving parts.

Default is `api.mode: local`. The console says which mode it is in, and falls back to
local with a visible warning if `remote` is set and the API is down.

## Repository layout

```
src/clauseiq/
  config.py          Single source of tunables, with load-time invariant checks
  schemas.py         Single source of truth: field specs drive prompt, schema, validators, eval
  privacy.py         Aadhaar masking chokepoint and leak scanner
  entities.py        Normalised entity IDs (fraud-ring data capture)
  prompts.py         Versioned prompt loading
  ingest/            Text layer, rasterization, OCR engines, script detection, classifier
  extract/           Backends (ollama / heuristic / anthropic), response cache, correction rules,
                     orchestration
  validate/          Deterministic rule validators
  scoring/           Confidence blend and routing
  rag/               Chunking, hybrid retrieval, cited answers
  review/            Human review queue
  audit/             Append-only hash-chained log
  evaluation/        Kind-aware matching and metric computation
  service.py         Operations layer: the console and the API both call this
  api/               FastAPI backend (24 routes, including the generated docs pages)
  client.py          HTTP client mirroring service.py, for the console's remote mode
app/                 Streamlit console (5 pages)
scripts/             preflight, generate_corpus, bakeoff, extract_all, evaluate, check_privacy,
                     generate_holdout, run_holdout, evaluate_holdout for v1.1,
                     and run_public_docs, public_docs_sheet, check_hindi_figures for the
                     real documents
tests/               708 tests
data/reference/      15 paraphrased regulatory summaries with effective dates
data/holdout/        The v1.1 test set: labels, model answers and results (not the PDFs)
data/public_docs/    Real documents: source list, 40 questions and marks (not the PDFs)
website/             A public site that replays recorded results, with a small live part
                     (its one test is in EVAL_RESULTS_LIVE.md)
prompts/             Versioned prompt files
```

## Commands

```bash
make setup      # Python 3.11 venv via uv, dependencies, OCR engine, preflight
make preflight  # environment checks; run this first when anything misbehaves
make data       # make 70 marked documents (seeded, byte-identical between runs); rewrites data/labels
make index      # build the retrieval index
make extract    # run the pipeline over all 70 documents
make eval       # regenerate EVAL_RESULTS.md
make test       # 708 tests. A fresh clone skips 21: 14 until the website is built, 7 for files not here
make privacy    # scan text, databases, images, PDFs and file names for an unmasked Aadhaar
make run        # launch the console
make report     # build ClauseIQ_Report.pdf from the measured results
make bakeoff    # measure candidate local models and pick a default
make holdout-eval  # score the saved v1.1 runs again

make api        # FastAPI backend on :8000, interactive docs at /docs
make dev        # BOTH: API on :8000 and the console on :8501 in remote mode
make stop       # stop whatever `make dev` started
```

`make extract` followed by `make eval` overwrites the published table above with different figures:
the documents are not the same ones, and the v1.1 rules are applied. The published figures cannot be
repeated from this repository. `git checkout data/labels README.md EVAL_RESULTS.md data/out` brings
the published files back.

`make docker-build` and `make docker-run` exist but are **untested**: the Docker daemon was
not running on the build machine, so the image has never actually been built. The supported
path is `make run`. See ASSUMPTIONS.md for everything else that was and was not verified.

## The console

Five pages. Screenshots: see `docs/screenshots/` (placeholders until captured).

1. **Upload & Extract** — run a document through the pipeline; every field shown with its
   confidence, validator verdict, source page and evidence span.
2. **Review Queue** — lowest confidence first, page image beside the extracted fields,
   colour-coded confidence, override with a mandatory reason, approve or escalate.
3. **Compliance Q&A** — cited answers with every retrieved excerpt expandable, and
   fabricated citations called out explicitly.
4. **Audit Log** — the append-only record, with a hash-chain verification button.
5. **Metrics** — tables and headline figures read from the last evaluation run. Some
   explanatory text is fixed.

## Demo script

Five minutes, in this order:

1. **`make preflight`** — show that it checks Ollama actually honours schema-constrained
   decoding, not merely that the server answers. That check is why extraction from a 4B
   model is reliable.
2. **Upload & Extract** on a two-page loan agreement. Point at the evidence span on each
   field, then at `emi_amount` on a document where the instalment does not reconcile with
   the principal, rate and tenure. The arithmetic catches what the model cannot.
3. **Review Queue** — open a flagged document, show the page image beside the fields,
   correct a value with a reason.
4. **Audit Log** — find that correction, with before, after, who and why. Press *Verify
   hash chain*. Mention that SQLite triggers reject UPDATE and DELETE, and the chain
   catches edits made around the triggers.
5. **Compliance Q&A** — ask "How often must KYC be refreshed for a high risk customer?"
   and follow a citation. Then ask "What is the capital of France?" and show the refusal,
   noting it happened before any model call.
6. **Metrics** — the calibration tab. Show that the model says it is certain about nearly
   everything, then explain that the threshold sweep found the review threshold changes
   nothing here: the validators do the routing.

## Limitations

Stated plainly, because a portfolio project that claims no limitations is not credible.

- **The corpus is synthetic and templated.** Real BFSI documents are messier: worse scans,
  inconsistent layouts, handwriting, regional language text, stamps over text. Accuracy
  here is an upper bound.
- **The local 4B model was not compared with a hosted model.** Lower accuracy would be
  expected, but it was not measured. EVAL_RESULTS.md splits accuracy by text
  source so the OCR cost is visible separately.
- **The regulation corpus is 15 paraphrased summaries**, not the instruments themselves,
  and is explicitly non-authoritative. On 11 real documents the Q&A answered 14 of 30 questions
  correctly. A corpus of thousands of circulars has not been tried.
- **Every injected defect is one a deterministic rule can catch**, so the 100% on
  injected defects (21) measures the validators, not the confidence score. The score missed
  11 documents with a wrong field: they passed every rule that applied, scored 0.933 or
  higher, and were not flagged. See EVAL_RESULTS.md section 9.
- **v1.1 still approves some wrong fields.** On 70 new documents, 6 of the 42 it auto-approved had
  one, and all 6 scored 0.935 or higher. Five are names that the name check accepts although they
  are in the wrong order or missing the surname.
- **The review-effort comparison is an estimate**, not an observed productivity result. No
  human was timed, and the time saving ignores the cost of the 11 auto-approved documents
  that contain a wrong field.
- **The cross-encoder reranker is disabled on this platform.** It returns NaN for every
  pair despite clean weights, so it self-disables and retrieval falls back to fusion
  ranking. The evidence gate never depended on it.
- **Single-machine, single-user.** No authentication, no concurrency control, no retention
  job. The audit log is append-only but nothing rotates or archives it. **Neither the API
  nor the console has a login.** Both listen on 127.0.0.1 only, and the API refuses requests
  from any website other than the local console. That suits a local tool. Serving other
  machines would need a proxy with a login in front.

## Licence and data

Code is for portfolio demonstration. **All data is synthetic**, apart from the public documents
described below: every person, number, address, amount and date is fabricated with Faker's
`en_IN` locale, seeded for reproducibility. No real personal data appears anywhere in this
repository. The real documents in the Q&A test are public, belong to their publishers, and are
linked but not copied here.

The reference corpus paraphrases regulatory themes in our own words with no verbatim text.
It is **not legal advice and not authoritative**. Anyone making a compliance decision
should read the actual RBI Master Direction, IRDAI circular, or the DPDP Act and its rules.
