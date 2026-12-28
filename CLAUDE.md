# CLAUDE.md — ClauseIQ

Guidance for anyone (human or agent) working in this repository.

**This is a clean copy of a private repository.** Some files named here are left out, and commit numbers
lead nowhere: see [the README](README.md#what-is-not-in-this-repository).

## What this is

ClauseIQ extracts audit-ready structured data from Indian BFSI documents (KYC, loan
agreements, insurance claims), scores its own confidence, routes low-confidence work to a
human reviewer, and answers compliance questions over a regulation corpus with citations.

**All inference runs locally via Ollama.** No document content leaves the machine. That is
a deliberate architectural choice, not a limitation: it is the DPDP Act 2023
data-residency argument made concrete.

## Commands

```bash
make setup      # venv (Python 3.11 via uv), deps, OCR engine, preflight
make preflight  # environment checks; run this first when anything misbehaves
make data       # regenerate the synthetic corpus and ground-truth labels
make index      # build the RAG index (ChromaDB + BM25)
make extract    # run the pipeline over the whole corpus
make eval       # regenerate EVAL_RESULTS.md (read the warning below first)
make holdout-eval  # score the saved v1.1 runs again, into EVAL_RESULTS_V1.1.md
make test       # pytest
make privacy    # scan text, databases, images, PDFs and file names for unmasked Aadhaar (minutes)

make run        # Streamlit console only (pipeline in-process) <- the usual way
make api        # FastAPI backend only, on :8000
make dev        # BOTH, console calling the API over HTTP
make stop       # stop whatever `make dev` started
```

**`make extract` then `make eval` overwrites the published results** in `EVAL_RESULTS.md` and the
README, and they cannot be repeated from this copy: `make data` makes marked documents that differ
from the original ones. `make data` also rewrites `data/labels`.

**The v1.1 holdout in `data/holdout` has been used.** Its results count because the rules were
frozen before it existed. A rule that is changed afterwards needs a new holdout.

**The 40 questions in `data/public_docs/questions.json` have been used too.** The Q&A got 14 of 30
right on real documents, and its known problems are listed in `EVAL_RESULTS_PUBLIC_DOCS.md`. Any fix
to the Q&A, the evidence threshold or the citation reader must be tested on new questions.

Full run instructions, for the terminal and for Claude Code, are in `RUNNING.md`.

**Starting a server from Claude Code** needs `nohup ... &` and
`--server.headless true`, or the session blocks and Streamlit prompts for an email.

## Architecture

```
PDF -> ingest -> classify -> extract -> validate -> score -> route -> artifact
                                                               |
                                                     review queue (SQLite)
                                                               |
                                                   append-only audit log
```

| Module | Responsibility |
|---|---|
| `src/clauseiq/config.py` | Loads `config.yaml`, validates invariants |
| `src/clauseiq/schemas.py` | **Single source of truth.** Field specs drive prompts, validators, eval |
| `src/clauseiq/privacy.py` | The one definition of an Aadhaar number, and text masking |
| `src/clauseiq/entities.py` | Normalised entity IDs (fraud-ring data capture) |
| `src/clauseiq/ingest/` | pdfplumber text, PyMuPDF raster, tesseract OCR fallback, page-image masking |
| `src/clauseiq/extract/` | Backends (ollama/mock/anthropic), prompt assembly, response cache, rules that correct the answer |
| `src/clauseiq/validate/` | Deterministic rule validators |
| `src/clauseiq/scoring/` | Confidence blend and routing |
| `src/clauseiq/rag/` | Chunking, hybrid retrieval, reranking, cited answers |
| `src/clauseiq/rag/public_docs.py` | Real public PDFs in a separate index, for `EVAL_RESULTS_PUBLIC_DOCS.md` only |
| `src/clauseiq/ingest/hindi_text.py` | Hindi PDF text: words from OCR, figures from the PDF, never a guessed figure |
| `src/clauseiq/review/` | Review queue |
| `src/clauseiq/audit/` | Hash-chained append-only audit log |
| `src/clauseiq/service.py` | **Operations layer.** Console and API both call this; returns plain dicts |
| `src/clauseiq/api/` | FastAPI backend, a thin transport layer over `service.py` |
| `src/clauseiq/client.py` | HTTP client mirroring `service.py`, for the console's remote mode |

## Conventions

- **Type hints and docstrings on everything public.** Docstrings say *why*, not *what*.
- **No tunable constants in code.** They go in `config.yaml`. If a reviewer could ask
  "why that number?", it belongs there with a comment.
- **Prompts are versioned files** in `prompts/`, never string literals in Python. The
  version is recorded in every artifact so a result can be traced to the prompt that
  produced it.
- **Logging, not printing**, inside `src/`. Scripts may print.
- Line length 100. Run `make test` before committing.

## Rules that must not be broken

0. **Nothing here may pass for a real document.** Every generated page is marked SYNTHETIC and every
   Aadhaar number starts with 0 or 1 (`tests/test_synthetic_marks.py`). Never commit a page image or
   PDF without the mark, or an unmasked PAN, passport or account number in a result file.
1. **Never persist a full Aadhaar number.** Text goes through `privacy.redact_aadhaar_in_text`
   and page images through `ingest.masking.mask_page`, both at ingestion. Never write an
   uploaded original to disk; keep its SHA-256. Do not write a second pattern for what a
   number looks like: use `privacy.find_aadhaar`. `make privacy` must stay clean.
   The only exception is `data/privacy_false_alarms.json`: 4 reviewed hits in two local files,
   ignored only while the file, its SHA-256, and every hit's place and count match, and printed on
   every run. Never add an entry without looking at the page and asking the project owner first.
   Besides the input PDFs, the check skips one folder, `website/node_modules` (installed tools, never
   committed or published), and says so on every run. Do not widen that to other folders.
   Mask images only after extraction OCR has read the untouched page, or results change.
2. **Never fabricate a metric.** Every number in `EVAL_RESULTS.md` and `README.md` comes
   from an actual run. The model-free backend writes `EVAL_RESULTS_BASELINE.md` by default;
   do not use `--out` or `--backend` to get around that.
3. **Never present an estimate as a measurement.** The manual-review baseline is an
   estimate with stated assumptions; it is labelled as such everywhere it appears and is
   never blended into a measured figure.
4. **Never copy regulatory text verbatim.** `data/reference/` holds summaries written in
   our own words, with effective dates. Real PDFs, their text and exact quotes stay in
   `data/public_docs/local/`, which git ignores.
5. **The audit log is append-only.** SQLite triggers reject UPDATE and DELETE. Rows carry
   a `prev_hash` chain. Do not add a code path that rewrites history. A review decision and
   its audit entry are saved in one transaction, and a trigger rejects one without the other.
6. **Both servers listen on 127.0.0.1.** There is no login. The API also refuses requests
   from other websites (`api/access.py`).

## The two surfaces

`src/clauseiq/` is a library, not a web service. The console imports it directly by
default; the FastAPI app is an optional second surface over the same `service.py`.

**If you add an operation, add it to `service.py` and to `client.py`.** A test compares
their public method names, so forgetting one fails the suite rather than surfacing as an
`AttributeError` in whichever mode nobody tried.

`service.py` returns **plain JSON-ready dicts, never rich objects**. That is what lets the
console swap local for remote with one config line. Returning `ExtractedDocument` or
`Answer` from there would force every page to grow a second rendering path for
deserialised data.

Only `api.mode`, `api.base_url`, `api.host` and `api.port` can be overridden by
environment variables (`CLAUSEIQ_API_*`). Anything affecting a **result** stays in
`config.yaml`, so a number can always be traced to a file under version control rather
than to someone's shell.

## The public website

`website/` is a separate site that replays recorded results, with a small live part. It imports nothing
from `src/clauseiq/` at run time. How to build, check, publish and withdraw it is in `website/README.md`.
Committing or merging publishes nothing: it goes live only when someone runs the deploy command.
Ask the owner first.

- **`website/publish.json` is the allowlist.** Nothing may be read for the site, or published, unless
  it is listed there. Never publish `data/raw`, `data/public_docs/local`, real PDFs, their quotes or
  full answers.
- **Every number comes from a committed results file**, through `website/scripts/build_data.py`.
  `tests/test_website.py` works them out again.
- Identity numbers, company names and official headings are hidden in the data and in the pictures.
  Look at every new picture before publishing it.
- **The live part uses Cloudflare's models, not the one tested here.** Its one test is in
  `EVAL_RESULTS_LIVE.md`. The 36 recorded questions and the 12 sample pages have now been used for it,
  so any change to `website/live/settings.json` needs new questions and new pages. Keep Live and
  Recorded labelled apart, and never apply one's scores to the other.
- **Free plan only.** Never add a payment method, a paid-only model, uploads, or any storage or logging
  of what visitors type. The daily cap stays below Cloudflare's free limit.
- On the website, the owner's name may appear only in the footer's credit line. Their email, username
  and local paths may not appear anywhere in this repository.

## Modes

`llm.backend` in `config.yaml`:

- **`ollama`** — local inference. The default, and the only backend exercised.
- **`heuristic`** (alias `mock`) — a deterministic label-matching extractor, no model at
  all. Keeps the console usable with nothing loaded, and doubles as an honest baseline. It
  reads only document text, never ground-truth labels. **A run with this backend writes
  `EVAL_RESULTS_BASELINE.md`, not `EVAL_RESULTS.md`, unless `--out` or `--backend`
  overrides it.**
- **`anthropic`** — documented extension point, deliberately untested (the project is
  zero-cost by design).

**Replay**: with `llm.cache_enabled: true`, real Ollama responses are cached under
`data/cache/` keyed on `(doc_hash, prompt_version, model, params)`. The committed ones answer the
original documents, which are not here, so they are evidence and never replayed.

## Gotchas discovered the hard way

- `ANTHROPIC_BASE_URL` is **deliberately stripped** from the ambient environment in
  `config.load_dotenv_if_present()`. Tools such as Claude Code export it to point at their
  own gateway; inheriting it would silently redirect traffic and make behaviour depend on
  which terminal launched the app.
- Use `import pymupdf`, not `import fitz` (deprecated).
- Ollama's JSON schema support is what makes extraction reliable. `make preflight` asserts
  the server actually honours it rather than just answering.
- Pydantic emits `$defs`/`$ref`; `schemas._inline_refs` flattens them before handing the
  schema to Ollama so constrained decoding never depends on `$ref` resolution.
- The default `python3` on this machine is 3.14. Always use `.venv/bin/python`.
