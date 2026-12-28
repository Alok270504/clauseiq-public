# Assumptions

**About this copy:** some files named here are not in this repository, and the commit numbers belong
to a private one. The README says [what is left out](README.md#what-is-not-in-this-repository).

Decisions taken during the build, with reasoning. Where a decision departs from the
original brief, that is stated explicitly.

## Departures from the original brief

### 1. Local open-source inference instead of the Anthropic API

**Brief said:** LLM structured extraction via the Anthropic API.
**Built:** local inference via Ollama.
**Why:** the project owner chose open-source models and zero spend. This turned out to
strengthen the product story rather than weaken it: documents are
processed on the machine rather than sent to a vendor, so the DPDP Act 2023 data-residency
argument is architectural rather than contractual. The software is not network-silent: the
embedding library contacts Hugging Face, and `make run` leaves Streamlit's usage statistics
on. No code was found that sends document content; this has not been confirmed by capturing
network traffic.

**Cost consequence:** a full evaluation run costs **nothing**. The brief's "under $5"
ceiling is met with room to spare.

**Accuracy consequence:** a 4B-parameter local model would be expected to extract less
accurately than a hosted one, but no hosted model was run, so this was not measured. The product answer is the
human-in-the-loop review queue: the system is designed to know what it does not know.

An `anthropic` backend adapter ships as a documented extension point so the model remains
swappable, but it is **untested** because exercising it would cost money.

### 2. PyMuPDF instead of pdf2image for rasterization

`pdf2image` requires the `poppler` system package. PyMuPDF has no such dependency and
ships arm64 wheels, so tesseract is the only system package involved. `make setup` uses it if
it is already installed and otherwise falls back to RapidOCR; it does not install tesseract.

## Environment facts that shaped the build

| Fact | Consequence |
|---|---|
| 8 GB RAM | The binding constraint. A 7B model (4.7 GB) alongside embeddings and Streamlit will swap, so the default is a 4B. `rag.rerank_enabled: false` frees ~200 MB. |
| Ollama already installed with 7 models (22 GB) | Zero downloads, zero cost. |
| `tesseract` and `poppler` absent | tesseract installed via Homebrew (approved). poppler avoided entirely. |
| Default `python3` is 3.14.7 | The venv is pinned to 3.11 explicitly via `uv`. Never invoke bare `python3`. |
| `ANTHROPIC_BASE_URL` exported by the host tooling | Stripped unless `.env` sets it explicitly. See CLAUDE.md gotchas. |
| Ollama honours JSON-schema constrained decoding | Verified in preflight. This is what makes structured extraction from a small model reliable. |

## Synthetic data

- **Everything is fake.** `Faker` with the `en_IN` locale, seeded at 42 for
  reproducibility. No real personal data appears anywhere in this repository.
- **Aadhaar numbers carry valid Verhoeff checksums** so the checksum validator is
  genuinely exercised. They **begin with 0 or 1**, which UIDAI never issues, so none can be a
  real person's. (The documents behind the original results had random numbers beginning 2-9.
  They are not in this repository.) Everything ClauseIQ produces holds only the
  **last 4 digits**: extracted text, labels, page images and saved PDFs. The input PDFs that
  `make data` writes to `data/raw/` hold the full number.
- **Every page is marked SYNTHETIC**, scans included. Without a model, the simple extractor reads
  413 of 548 fields correctly on the marked pages, and 414 on the unmarked originals.
- **Bank and loan account numbers are 11 digits**, deliberately not 12, so they can never
  be mistaken for an Aadhaar by the privacy leak scanner.
- **Regulation reference documents are summaries written from scratch**, not copied text,
  each carrying an effective date (data capture for the regulation-diff roadmap item).

## Corpus reproducibility, and the bug that nearly undermined it

The README claims the corpus is seeded and regenerates identically. When that claim was
actually tested it was **false**, and the failure was the quiet kind.

Every relative date in these documents came from the wall clock: a utility bill forty days
old, a passport expiring in six years, a sanction date within the last two years, and,
through Faker's `date_of_birth` helper, every customer's age. Regenerating the corpus six
days after it was first built produced documents with every date of birth shifted by six
days. Same seed, different corpus. Anyone running `make data` and then `make eval` would
have got numbers that did not match the published ones, with nothing to indicate why.

Three fixes, in `corpus.as_of_date`:

1. The generator's own date arithmetic is computed from the pinned reference date, with a
   hard error if it is not set rather than a silent fall back to today.
2. Dates of birth are derived from that same reference date instead of Faker's
   wall-clock helper.
3. The **validators** judge expiry and staleness against the same date. Otherwise a bill
   that is 60 days old today is 66 days old next week, and the same document silently
   moves from passing to failing, taking the evaluation numbers with it.

Two further changes make the output byte-reproducible rather than merely
content-reproducible: reportlab canvases are created with `invariant=True`, and the
rasterized pages have their PyMuPDF metadata cleared and a stable document ID. Two full
regenerations now produce all 70 PDFs byte-for-byte identical.

Four tests pin this, including one that greps the builders for any reintroduced
`date.today()`, because this is a regression that would otherwise return unnoticed.

## Metric honesty rules

- By default `EVAL_RESULTS.md` is written only by a real model run, and the model-free
  backend writes `EVAL_RESULTS_BASELINE.md`. `--out` and `--backend` can override this. The filenames differ so a stub number cannot be mistaken for a
  measured one even if a banner were stripped.
- The **manual-review baseline is an estimate**, not a measurement. Its per-document
  minute assumptions live in `config.yaml` under `eval.baseline` and are printed inline
  wherever the comparison appears. ClauseIQ's own review time is measured; the human
  baseline is not; the two are never combined into one blended claim.
- **Hosted-API cost is derived, not incurred.** Where `EVAL_RESULTS.md` quotes a dollar
  figure for a hosted equivalent, it is measured local token counts multiplied by
  published list prices, labelled as such. ClauseIQ spent nothing.
- Every artifact records `mode`, `model`, `prompt_version` and `git_sha`.

<!-- BAKEOFF_START -->
## Model selection (measured)

Candidates were measured rather than assumed, because the 8 GB ceiling makes "bigger is
better" potentially wrong: a model that swaps is both slower and less usable than a smaller
one that fits.

Sample: one text-layer document of each of the six document types
(`kyc_pan_001`, `kyc_aadhaar_001`, `kyc_passport_002`, `kyc_address_proof_001`, `loan_agreement_001`, `insurance_claim_001`). Text-layer only, so model quality is not
confounded with OCR quality. Accuracy is kind-aware field matching against the ground-truth
labels (`src/clauseiq/evaluation/matching.py`). Resident size is what `ollama ps` reports
while the model is loaded.

| Model | Field accuracy | Mean latency/doc | Tokens/s | Resident | Failures |
|---|---|---|---|---|---|
| `gemma3:4b` | 97.5% (39/40) | 87.6s | 5.1 | 3.6 GB | none |
| `phi3:mini` | 75.0% (30/40) | 204.8s | 1.9 | 5.6 GB | 1 |
| `qwen2.5:latest (7B)` | not measured | not measured | not measured | 4.7 GB on disk | **did not complete** |

**Configured default: `gemma3:4b`** — 97.5% on the sample
at 87.6s per document. Set `llm.model` in `config.yaml` to change it.

Three findings worth keeping:

1. **`phi3:mini` is smaller on disk and larger in memory.** 2.2 GB of weights against
   gemma3:4b's 3.3 GB, but 5.6 GB resident against 3.6 GB, because its very large context
   window makes the KV cache dominate. On a memory-constrained machine the download size
   tells you almost nothing about whether a model fits. It was also 2.3x slower and
   timed out on one document.

2. **`qwen2.5` 7B is not usable on this machine.** It did not finish six documents in about
   sixty-five minutes and was aborted, where gemma3:4b finished them in under nine. At
   4.7 GB of weights plus a KV cache on an 8 GB machine it swaps, and swapping dominates
   everything else. This is reported as a non-completion rather than as a slow time,
   because no accuracy figure was obtained. It may well be the most accurate of the three
   on a 16 GB machine; that is a different measurement than the one this project needs.

3. **The accuracy gap is large enough to decide the question on its own.** 97.5% against
   75.0% is not a tie that latency has to break.

This is a six-document sample chosen to pick a default cheaply. It is not the evaluation;
`EVAL_RESULTS.md` reports a full run over all 70 documents.
<!-- BAKEOFF_END -->

## What was verified, and what was not

Stated explicitly so nothing here is taken on trust.

**Verified by running it:**

- All 70 original documents extracted end to end, 0 failures (`make extract`).
- In this copy, 701 tests pass and 7 are skipped, because they need files that are left out
  (`make test`).
- `make eval` run twice produces byte-identical metrics once the timestamp is excluded,
  which is the reproducibility claim actually checked rather than asserted. The Q&A section
  was not part of that comparison.
- `make privacy` checks every file here, images and database tables included: clean. It skips
  `website/node_modules`, the installed website tools. In the private repository it also finds 4
  reviewed false alarms in files that are not here, listed in `data/privacy_false_alarms.json`.
  Before the masking was added it failed on all 16 Aadhaar page images.
- The v1.1 rules were tested once on 70 new synthetic documents, with 70 model calls. The scores
  come from the saved runs in `data/holdout`, and a test checks that they still match.
- The Q&A was asked 40 questions once on 11 real public documents. It answered 14 of 30 correctly.
  A test checks that the published counts still match the marks. **No person has checked** the
  questions or each mark: see `EVAL_RESULTS_PUBLIC_DOCS.md`.
- The masking was tried on 95 drawn documents and 72 random pages. Two documents were missed,
  neither with the word Aadhaar on it: one under a stamp, and one handwritten, where part of
  the number still showed. No real card has been tried.
- The Streamlit console was driven through **all five pages in a browser**, not merely
  started. The hash-chain verification button was clicked (chain verified over 145
  entries) and the compliance Q&A refusal path was exercised on an off-corpus question
  (refused at evidence score 0.03 against a 0.32 threshold, before any model call).
  Loading the pages this way is how the Metrics page's `KeyError` on a renamed metric was
  found; it would not have shown up in the test suite.
- The corpus generator asserts that every document marked as scanned has no extractable
  text layer, so the OCR path cannot silently go unexercised.

**NOT verified:**

- **The Docker image has never been built.** The Docker daemon was not running on this
  machine and starting it was out of scope. The Dockerfile is written and reviewed but
  unproven; treat `make docker-build` as untested. The supported path is `make run`.
- **The `anthropic` backend has never been executed.** It is a documented extension point,
  deliberately untested because the project is zero-cost by design.
- **Screenshots are placeholders.** `docs/screenshots/README.md` lists exactly what to
  capture; the pages themselves were confirmed working in a browser.

## Measurement caveats

- **Latency figures were taken on a loaded machine.** For much of this build Homebrew was
  compiling tesseract and its X11 dependency chain from source in the background, and the
  machine was swapping (5.9 GB of 7.2 GB swap in use at one point). The reported mean of
  93.5s per document is therefore an upper bound rather than a clean measurement. One
  extraction exceeded the original 300s timeout and returned all nulls, which is why
  `llm.timeout_s` is now 900: that document re-ran in 105s once pressure eased.
- **The review threshold turned out to be inert** on this corpus. See EVAL_RESULTS.md
  section 9. It is kept as a fallback and was deliberately not tuned to look active.
