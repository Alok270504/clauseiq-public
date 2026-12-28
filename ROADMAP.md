# Roadmap

Ten directions beyond the MVP. **None of these is built.** What *is* built is the data
capture each one needs, because the expensive part of adding a capability like this later
is almost never the model work: it is discovering that eighteen months of documents were
processed without recording the one field the new feature depends on, and that the
backfill is impossible because the source documents have been purged under a retention
policy.

Each item below states the capture that exists today and where to find it.

---

## 1. Self-improving extraction

Reviewer corrections become training signal: prompt refinement first, then a fine-tuned
extraction model per document type.

**Captured now.** Every override writes the model's original value, the human's
correction, the mandatory reason, the model and prompt version in force, the stated
confidence, the cited source span, and the OCR quality for that page.
`src/clauseiq/review/queue.py` → `override_field`, landing in the `audit_log` table with
`action = 'override'`.

Nothing extra was instrumented for this. The audit requirement already demands
before-and-after-with-reason, so the training set is a by-product of compliance.

**What is missing.** A labelled split, an offline eval showing the corrections generalise
rather than memorise, and a decision on prompt-level versus weight-level adaptation.

## 2. Fraud ring detection

Link applications that share an address, a phone number or a signature, and score the
resulting graph for collusion.

**Captured now.** Every extracted name, address and phone carries a normalised entity
identifier, so values that differ in formatting collide on the same key:
`Flat 4B, MG Road` and `flat 4-b mg rd` produce one identifier, as do `+91 98765 43210`
and `9876543210`. `src/clauseiq/entities.py`, surfaced as `entity_id` on every field.

The synthetic corpus deliberately seeds three customers at one address and two sharing a
phone number, so the graph has something real to find on day one.

**What is missing.** The graph store, a community-detection pass, and a scoring model.
Signature comparison needs item 7's page images.

## 3. Regulation diff engine

When a rule changes, flag the documents and decisions that relied on the old version.

**Captured now.** Every reference document carries `effective_date` and `version` in its
front matter, carried onto every chunk and therefore onto every citation
(`src/clauseiq/rag/corpus.py`). Every answer records which chunks it relied on.

**What is missing.** A corpus with more than one version of the same instrument, a diff
over chunk text, and the reverse index from a chunk to the decisions that cited it.

## 4. Vernacular documents

Telugu, Hindi and Tamil KYC and claims.

**Captured now.** Per-page script detection over the Unicode blocks for the nine major
Indian scripts, recorded as `script` and `language` on every page
(`src/clauseiq/ingest/pdf.py` → `detect_script`). Today every page reports `Latin`, which
is the correct answer for this corpus and establishes the field that a non-Latin corpus
would populate.

**What is missing.** Non-Latin OCR language packs, a multilingual embedding model, and
transliteration-aware name matching, which is the hard part: `Kumar`, `कुमार` and
`కుమార్` must collide.

## 5. Voice-first agent for field officers

A branch officer asks a compliance question out loud and gets a cited answer.

**Captured now.** Every query logs the asking role and the channel alongside the question,
the evidence score, whether it was refused, and the citations returned
(`src/clauseiq/rag/answer.py` → `_log_query`). The console already exposes role and
channel selectors, so the distribution is real rather than hypothetical.

**What is missing.** Speech recognition for Indian-accented English and the major Indian
languages, and an answer style suited to listening rather than reading. The refusal path
matters more in voice than on screen: a spoken answer carries more authority and its
citations are harder to check.

## 6. Real-time underwriting copilot

Pre-score loan risk as documents arrive.

**Captured now.** Loan financial fields land in a consistent tabular schema with
principal, rate, tenure, instalment and sanction date as typed, validated values, and the
EMI reconciliation already runs (`src/clauseiq/schemas.py`,
`src/clauseiq/validate/rules.py` → `validate_emi`).

**What is missing.** Everything that makes a risk model: bureau data, income
verification, obligations, and outcome labels. The extraction layer is the input to this,
not a shortcut past it.

## 7. Forgery and tamper detection

Flag a scanned document that has been edited.

**Captured now.** Every page is rasterized and retained as an image at a known DPI, with
the OCR engine used and its per-word confidence recorded
(`src/clauseiq/schemas.py` → `PageSignals`). The images are masked first, and the original
file is not kept, only its SHA-256. That hash can show whether a file presented later is the
one that was processed. It cannot show whether that file had already been edited, so a
tamper classifier would have to run during ingestion, while the original is in memory.

**What is missing.** The detection itself: JPEG-quantisation inconsistency, copy-move
detection, font and baseline analysis, and metadata forensics. Also a defensible
threshold, because accusing a customer of forgery is a serious act and the cost of a false
positive here is not symmetric with a missed one.

## 8. Account Aggregator verification

Verify a document against live consented bank data instead of trusting the paper.

**Captured now.** Every field records where it came from: the page, a verbatim source span
and the extraction confidence, so a field-level mismatch against an external source can be
traced to a specific place in a specific document rather than to "the system".

**What is missing.** The consent artefact itself. There is no consent field in the schema
today, and adding one is the first step: a verification performed outside the scope of the
customer's consent is worse than no verification. The DPDP summaries in
`data/reference/` set out why.

## 9. Explainable decision memos

Generate an auditor-ready memo explaining why a document was accepted or escalated.

**Captured now.** The full decision trace: inputs (page text, OCR engine and confidence),
the classifier's verdict, method and confidence, every field with its evidence span and
blended confidence, every validator that fired with its message, the routing decision with
its reasons, and the model, prompt version and commit that produced all of it. Every
extraction artifact in `data/out/` already contains this, and the audit log records it too.

**What is missing.** Only the rendering. This is the nearest item to shippable, which is
exactly why it is listed here rather than built: it would be a generation feature resting
on a trace that already exists.

## 10. Cross-institution federated benchmarks

Let banks compare extraction quality without sharing documents.

**Captured now.** The evaluation emits aggregate metrics per document type and per field,
keyed by model and prompt version and carrying no document content
(`data/out/metrics.json`). That file is already shareable: it contains counts and rates,
not records.

**What is missing.** A shared schema institutions agree on, differential-privacy noise on
small cells, and the governance to make any of it happen. The technical part is the easy
part.

---

## Why this list is in a file rather than in the product

Each of these is a different product with different buyers, and shipping any one of them
properly is more work than the whole MVP. The decision recorded here is the cheap half:
spend a little now so the expensive half stays possible later. Instrumentation is cheap
before the data exists and impossible after it has been discarded.
