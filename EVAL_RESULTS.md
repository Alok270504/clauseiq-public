# ClauseIQ evaluation results

Generated **2026-10-11 17:26 UTC** from an actual run. The tables come from artifacts on disk; some numbers in the surrounding text are typed in. The review-effort comparison is an estimate and is labelled as one.

## Run provenance

| | |
|---|---|
| Backend | `ollama` |
| Model | `gemma3:4b` |
| Prompt version | `extract_v1@1` |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2` |
| OCR engine | `tesseract` |
| Temperature / seed | `0.0` / `42` (reproducible) |
| Documents | 70 |
| Corpus reference date | `2026-10-05` |
| Commit | `15009de` |
| Machine | Darwin arm64, Python 3.11.0 |

Temperature is 0 with a fixed seed, so re-running `make eval` reproduces these figures rather than drifting.

## Headline

| Metric | Value |
|---|---|
| Field extraction F1 (all documents) | **95.9%** |
| Field extraction F1 (text-layer only) | 98.2% |
| Field extraction F1 (OCR'd scans) | 88.7% |
| Document type classification | 100.0% |
| Injected defects (21) detected | 100.0% |
| Injected defects (21) caught by routing | 100.0% |
| Extraction errors on documents with no injected defect | **Of the 49 documents with no injected defect, 20 had an extraction error; routing caught 9 and auto-approved 11 (45% caught)** |
| Auto-approved without a human | 57.1%. **11 of 40 auto-approved documents contain a wrong field: "Not declared" or "Not applicable" read as a name (8), passport names in reversed order (3)** |
| Routed to human review | 42.9% |
| Compliance Q&A citation precision | 94.2% |
| Correct refusals on unanswerable questions | 100.0% |
| Mean model latency per document | 93.5s |
| API spend | **$0.00** |

## 1. Field extraction

Comparison is **kind-aware**: amounts, rates and integers are compared numerically, dates as calendar dates, names on a normalised form. The model returns `25,00,000` where the document prints `Rs. 25,00,000` and `60` where it prints `60 months`; both are correct readings, and string equality would have measured its willingness to echo currency prefixes rather than its ability to extract a loan principal.

`Wrong` means a value was asserted but disagreed with the label. It counts against precision *and* recall. `TN` means both the prediction and the label were empty, which is the correct reading of a document with a missing field; true negatives are reported but excluded from precision and recall, so a system that extracts nothing cannot score well.

**Overall**

| | Precision | Recall | F1 | TP | Wrong | FP | FN | TN |
|---|---|---|---|---|---|---|---|---|
| `all documents` | 95.0% | 96.8% | 95.9% | 514 | 16 | 11 | 1 | 6 |

**By document type**

| | Precision | Recall | F1 | TP | Wrong | FP | FN | TN |
|---|---|---|---|---|---|---|---|---|
| `insurance_claim` | 94.4% | 96.9% | 95.6% | 186 | 5 | 6 | 1 | 2 |
| `kyc_aadhaar` | 100.0% | 100.0% | 100.0% | 40 | 0 | 0 | 0 | 0 |
| `kyc_address_proof` | 100.0% | 100.0% | 100.0% | 29 | 0 | 0 | 0 | 1 |
| `kyc_pan` | 97.2% | 97.2% | 97.2% | 35 | 1 | 0 | 0 | 0 |
| `kyc_passport` | 92.9% | 92.9% | 92.9% | 39 | 3 | 0 | 0 | 0 |
| `loan_agreement` | 93.9% | 96.4% | 95.1% | 185 | 7 | 5 | 0 | 3 |

**By text source**

| | Precision | Recall | F1 | TP | Wrong | FP | FN | TN |
|---|---|---|---|---|---|---|---|---|
| `ocr` | 89.1% | 88.4% | 88.7% | 114 | 14 | 0 | 1 | 3 |
| `text_layer` | 96.9% | 99.5% | 98.2% | 400 | 2 | 11 | 0 | 3 |

<details><summary>Per-field detail</summary>

**By field**

| | Precision | Recall | F1 | TP | Wrong | FP | FN | TN |
|---|---|---|---|---|---|---|---|---|
| `aadhaar_number` | 100.0% | 100.0% | 100.0% | 8 | 0 | 0 | 0 | 0 |
| `address` | 100.0% | 100.0% | 100.0% | 13 | 0 | 0 | 0 | 1 |
| `annual_interest_rate` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `bank_name` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `bill_date` | 100.0% | 100.0% | 100.0% | 6 | 0 | 0 | 0 | 0 |
| `borrower_name` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `claim_amount` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `claim_date` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `claim_number` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `co_applicant_name` | 70.6% | 100.0% | 82.8% | 12 | 0 | 5 | 0 | 3 |
| `consumer_number` | 100.0% | 100.0% | 100.0% | 6 | 0 | 0 | 0 | 0 |
| `date_of_birth` | 100.0% | 100.0% | 100.0% | 24 | 0 | 0 | 0 | 0 |
| `date_of_expiry` | 100.0% | 100.0% | 100.0% | 7 | 0 | 0 | 0 | 0 |
| `date_of_issue` | 100.0% | 100.0% | 100.0% | 7 | 0 | 0 | 0 | 0 |
| `emi_amount` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `father_name` | 100.0% | 100.0% | 100.0% | 9 | 0 | 0 | 0 | 0 |
| `full_name` | 90.0% | 90.0% | 90.0% | 27 | 3 | 0 | 0 | 0 |
| `gender` | 100.0% | 100.0% | 100.0% | 8 | 0 | 0 | 0 | 0 |
| `hospital_or_garage` | 95.0% | 95.0% | 95.0% | 19 | 1 | 0 | 0 | 0 |
| `ifsc_code` | 77.5% | 77.5% | 77.5% | 31 | 9 | 0 | 0 | 0 |
| `incident_date` | 95.0% | 95.0% | 95.0% | 19 | 1 | 0 | 0 | 0 |
| `insured_name` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `loan_account_number` | 95.0% | 95.0% | 95.0% | 19 | 1 | 0 | 0 | 0 |
| `nominee_name` | 66.7% | 92.3% | 77.4% | 12 | 0 | 6 | 1 | 1 |
| `pan_number` | 88.9% | 88.9% | 88.9% | 8 | 1 | 0 | 0 | 0 |
| `passport_number` | 100.0% | 100.0% | 100.0% | 7 | 0 | 0 | 0 | 0 |
| `place_of_issue` | 100.0% | 100.0% | 100.0% | 7 | 0 | 0 | 0 | 0 |
| `policy_number` | 100.0% | 100.0% | 100.0% | 19 | 0 | 0 | 0 | 1 |
| `principal_amount` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `sanction_date` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `service_provider` | 100.0% | 100.0% | 100.0% | 6 | 0 | 0 | 0 | 0 |
| `sum_insured` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |
| `tenure_months` | 100.0% | 100.0% | 100.0% | 20 | 0 | 0 | 0 | 0 |

</details>

## 2. Document classification

Accuracy **100.0%** (70/70). The keyword rules decided 100.0% of documents and the model was consulted for 0.0%.

| Method | Documents | Correct | Accuracy |
|---|---|---|---|
| `rules` | 70 | 70 | 100.0% |

| Text source | Documents | Correct | Accuracy |
|---|---|---|---|
| `ocr` | 18 | 18 | 100.0% |
| `text_layer` | 52 | 52 | 100.0% |

Rules-first is a cost and latency decision: a PAN card announces itself with "Income Tax Department", and paying a model to read a letterhead buys nothing. The fallback exists for degraded scans where the letterhead is mangled.

## 3. Injected defects (21)

Each defective document carries exactly one injected defect. Detection requires the **specific** signal for that defect to fire, not merely that the document was routed to review for some reason, so an unrelated flag cannot be credited as a detection.

Injected defects (21) detected: **100.0%** (21/21). Of the 49 documents with no injected defect, 20 had an extraction error; routing caught 9 and auto-approved 11 (45% caught).

| Defect | Detected | Total | Rate |
|---|---|---|---|
| `emi_mismatch` | 3 | 3 | 100.0% |
| `expired_document` | 3 | 3 | 100.0% |
| `future_dated` | 2 | 2 | 100.0% |
| `invalid_aadhaar_checksum` | 3 | 3 | 100.0% |
| `invalid_ifsc` | 3 | 3 | 100.0% |
| `invalid_pan` | 3 | 3 | 100.0% |
| `missing_required_field` | 2 | 2 | 100.0% |
| `name_mismatch` | 2 | 2 | 100.0% |

Of the 49 documents carrying **no injected defect**, 9 were still routed to review. That number is worth decomposing rather than reporting as noise:

| | Documents | |
|---|---|---|
| Flagged, and the extraction really was wrong | **9** | a correct catch: the system found its own error |
| Flagged with a perfect extraction | 0 | the only genuinely wasted review |

So the wasted-review rate is **0.0%**, not the 18.4% a naive reading would report. A document with no *injected* defect can still have a *wrong extraction*, and flagging that is exactly what review is for.

Warranted flags: `insurance_claim_008`, `insurance_claim_009`, `insurance_claim_014`, `loan_agreement_002`, `loan_agreement_005`, `loan_agreement_006`, `loan_agreement_008`, `loan_agreement_014`, `loan_agreement_018`.

**All nine share one root cause, and it is the most valuable thing this evaluation found.** It is an OCR error, not a model error. All nine documents are scans, and tesseract read the digit `0` in the IFSC code as the letter `O`, producing `KKBKOATSN1U` where the document prints `KKBK0ATSN1U`. The model then copied the OCR text faithfully and reported confidence 1.0 on all nine, so its own confidence gave no warning. The IFSC validator caught all nine, because the fifth character of a valid IFSC is reserved and must be the digit zero. Without that rule the errors would have passed silently into a payout account field.

`future_dated` covers two shapes: a loan sanction date in the future, and a claim intimated before the incident it describes. Both are date-integrity failures.

## 4. Routing: auto-approval versus human review

- Auto-approved: **40/70** (57.1%). **11 of 40 auto-approved documents contain a wrong field: "Not declared" or "Not applicable" read as a name (8), passport names in reversed order (3).** No rule caught these errors, so nobody was asked to look at them.
- Routed to review: **30/70** (42.9%)

Scored against the injected defects (21):

| | |
|---|---|
| Recall: injected defects (21) caught | **100.0%** |
| Precision: flagged documents that had an injected defect | 70.0% |
| Injected defect, routed to review | 21 |
| Injected defect, auto-approved | 0 |
| No injected defect, routed to review | 9 |
| No injected defect, auto-approved | 40 |

**Of the 49 documents with no injected defect, 20 had an extraction error; routing caught 9 and auto-approved 11 (45% caught).** The table above does not show this, because it only counts injected defects.

Recall is the metric that matters here and precision is deliberately the one sacrificed: a defect reaching a customer file costs far more than a clean document getting a second look. Low precision is the price of high recall, and it is the right trade in this direction.

## 5. Confidence calibration

Accuracy within each confidence band. A well-calibrated score has accuracy tracking confidence down the diagonal; Expected Calibration Error is the weighted mean gap.

**Blended confidence** (the score the routing threshold uses). ECE **0.028** over 542 graded fields.

Those 542 are the 541 fields where the model gave a value (correct, wrong or invented, as in section 1) plus 1 it wrongly left blank, which is graded as wrong.

| Confidence band | Fields | Accuracy | Mean confidence |
|---|---|---|---|
| 0.50 to 0.60 | 10 | 0.0% | 0.590 |
| 0.60 to 0.70 | 15 | 100.0% | 0.600 |
| 0.80 to 0.90 | 50 | 94.0% | 0.879 |
| 0.90 to 1.00 | 467 | 96.8% | 0.968 |

**Model self-reported confidence alone.** ECE **0.048**.

| Confidence band | Fields | Accuracy | Mean confidence |
|---|---|---|---|
| 0.80 to 0.90 | 2 | 100.0% | 0.800 |
| 0.90 to 1.00 | 540 | 94.8% | 0.996 |

## 6. Compliance Q&A

36 labelled questions: 30 answerable from the reference corpus and 6 deliberately unanswerable, of which three are off-domain and three are plausibly in-domain but genuinely absent.

| Metric | Value | What it measures |
|---|---|---|
| Retrieval recall | 100.0% | a gold document appeared among the retrieved chunks |
| Citation precision | 94.2% | of the documents an answer cited, the share that were gold |
| Gold document cited | 100.0% | answered questions citing at least one gold document |
| Unresolvable citations | 0.0% | answers citing a chunk that was never retrieved, i.e. fabricated |
| Uncited answers | 0 | answers with no citation at all |
| Keyword recall proxy | 100.0% | answer contains at least one of the question's listed keywords |
| Refusal accuracy | **100.0%** | unanswerable questions correctly refused |
| False refusal rate | 0.0% | answerable questions wrongly refused |
| Mean latency, answers served from cache | 0.7s | not model speed: about 29s per question when the model actually runs |

**Keyword recall is a proxy, not a correctness score.** An answer counts as a hit if it contains any one of the question's listed keywords, and some of those are common words such as "not" or "name". It is not a minimum for correctness: a wrong answer can score a hit. Answer correctness has not been measured.

**Not every refusal came from the evidence gate.** It refused 3 of the 6 unanswerable questions before the model ran. The other 3, the harder in-domain ones, scored 0.325 to 0.427, above the 0.32 threshold, and it was the model that refused them.

Unresolvable citations are the metric worth watching: a citation pointing at a chunk that was never in context is fabricated, and the system reports those rather than displaying them as sources.

## 7. Latency, throughput and cost

| | |
|---|---|
| Mean model latency per document | 93.5s |
| Median / p95 | 79.6s / 179.2s |
| Fastest / slowest | 38.0s / 272.7s |
| Generation throughput | 5.4 tokens/s |
| Mean tokens in / out | 997.8 / 503.0 |
| **API spend** | **$0.00** |

All inference ran locally. No API was called and nothing was billed.

For scale, the same token volume on a hosted frontier model at published list prices would be about **$0.98** for this corpus ($0.0140 per document, $14.05 per thousand). DERIVED ESTIMATE, not incurred spend: measured local token counts multiplied by published list prices. Shown to size the cost local inference avoids.

Model latency is preserved through the response cache, so these figures describe real inference even when a re-run serves cached answers.

## 8. Review effort: ESTIMATE

> **This section is an estimate, not a measurement.** No human was timed reviewing these documents. Only the share routed to review is measured; the minutes per document are assumptions, stated below and configurable in `config.yaml`.

| Assumption | Value |
|---|---|
| Manual review, per document | 7.0 minutes (ASSUMED) |
| Assisted review, per routed document | 2.0 minutes (ASSUMED) |
| Documents | 70 (measured) |
| Documents needing attention | 30 (measured) |

Source of the assumptions: Analyst estimate for this project, not an industry benchmark and not measured. 7 min assumes manual keying of ~12 fields plus a cross-check; 2 min assumes confirming pre-filled fields and correcting flagged ones.

| | Minutes |
|---|---|
| Fully manual | 490 |
| With ClauseIQ | 60 |
| Difference | 430 (87.8%) |

Human minutes per document are assumed, not observed: no human was timed reviewing these documents. Only the share of documents routed to review is measured. Treat the reduction as the arithmetic consequence of the stated assumptions, not as an observed productivity result.

**The time saving ignores the cost of the 11 auto-approved documents that contain a wrong field.** Nobody reviews them, so finding and fixing those errors later is not counted.

## 9. Does the confidence threshold do anything?

The review threshold decides what a human sees, so whether it earns its place is worth checking rather than assuming. Routing was re-derived at each candidate threshold over this same run.

| Threshold | Auto-approved | Injected defects (21) caught | Injected defects missed | Routing precision | False alarms |
|---|---|---|---|---|---|
| 0.50 | 57.1% | 100.0% | 0 | 70.0% | 18.4% |
| 0.55 | 57.1% | 100.0% | 0 | 70.0% | 18.4% |
| 0.60 | 57.1% | 100.0% | 0 | 70.0% | 18.4% |
| 0.65 | 57.1% | 100.0% | 0 | 70.0% | 18.4% |
| 0.70 **(configured)** | 57.1% | 100.0% | 0 | 70.0% | 18.4% |
| 0.75 | 57.1% | 100.0% | 0 | 70.0% | 18.4% |
| 0.80 | 57.1% | 100.0% | 0 | 70.0% | 18.4% |
| 0.85 | 57.1% | 100.0% | 0 | 70.0% | 18.4% |
| 0.90 | 57.1% | 100.0% | 0 | 70.0% | 18.4% |

At every threshold, 11 of 40 auto-approved documents contain a wrong field: "Not declared" or "Not applicable" read as a name (8), passport names in reversed order (3). Of the 49 documents with no injected defect, 20 had an extraction error; routing caught 9 and auto-approved 11 (45% caught).

**Finding: on this corpus the threshold is inert.** Every value from 0.50 to 0.90 produces an identical split, so no document is routed *because of* its confidence score.

The reason is visible in the data. 30 of the documents are forced to review by a hard rule: a failed validator, a failed Aadhaar checksum, an ingestion error or an empty extraction. The remaining 40 all score between 0.933 and 0.990, so the threshold would have to exceed 0.93 before it changed a single decision. **The deterministic validators are doing all the routing work.**

This is reported rather than quietly fixed, for three reasons.

1. **It explains the 100% on injected defects honestly.** Every defect injected into this corpus is one a deterministic rule can catch: a malformed PAN, a broken checksum, an instalment that does not reconcile. Perfect recall here is a property of the corpus meeting the validators, not evidence that the confidence score works.
2. **The score missed the errors the rules did not catch.** 11 documents with a wrong field passed every rule that applied, scored 0.933 or higher (0.9625 to 0.9900), and the score did not flag them.
3. **The threshold stays in place as a fallback.** It costs nothing, and it is the only thing that would catch a document where every validator passes but the model reported low confidence or OCR quality was poor. It did not help with these 11, which scored well above it.

Raising the threshold to roughly 0.95 would begin routing the lowest-confidence documents that currently auto-approve. That was deliberately **not** done: tuning a number until it looks busy, with no evidence that the documents it would newly flag are actually defective, would be reverse-engineering a justification.

## How to reproduce

```bash
make setup     # Python 3.11 venv, dependencies, OCR engine, preflight checks
make data      # regenerate the synthetic corpus (seeded, so byte-identical)
make index     # build the retrieval index
make extract   # run the pipeline over all documents
make eval      # regenerate this file
```

All inference is local. Responses are cached under `data/cache/`, so a re-run on the original machine reproduces the extraction results without calling a model. **Reproducing them from a fresh clone is untested.** It needs tesseract: without it, setup falls back to a different OCR engine, the scanned text changes, and those documents miss the cache.

Synthetic data throughout. Every name, identifier and amount is fabricated. Aadhaar numbers are masked down to the last four digits in text, page images and saved PDFs. The input PDFs hold the full (synthetic) number.
