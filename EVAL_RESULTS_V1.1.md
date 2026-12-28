# Results v1.1: two correction rules, tested on new documents

Written by `scripts/evaluate_holdout.py` from the runs saved in `data/holdout`. The original results in [EVAL_RESULTS.md](EVAL_RESULTS.md) are unchanged.

**The test set is synthetic.** It is 70 new documents made by `scripts/generate_holdout.py`, by the same author as the rules.

**Do not compare these scores with the ones in EVAL_RESULTS.md.** The mix of documents is different. Old and new are compared here on the same documents and the same model answers, and that is the only comparison this file supports.

## Result

| | Old version | New version |
|---|---|---|
| Auto-approved documents | 39 of 70 | 42 of 70 |
| **Auto-approved documents with a wrong field** | **11 of 39** | **6 of 42** |
| Field F1 | 93.8% | 95.6% |
| Fields with a value | 503 right, 20 wrong, 25 invented, 1 missed | 504 right, 19 wrong, 7 invented, 1 missed |
| New errors caused by the fix | | 1 |

"Invented" is a value stored for a field the document leaves empty. This table is for all 70 documents, including the wording and the passport layout the rules do not cover.

## Empty fields, by what is printed in them

| Printed | Fields | Stored as blank, old | Stored as blank, new | Wrong and auto-approved, old | Wrong and auto-approved, new |
|---|---|---|---|---|---|
| N/A | 5 | 0 | 5 | 1 | 0 |
| Nil | 4 | 0 | 4 | 0 | 0 |
| None | 4 | 0 | 4 | 3 | 0 |
| Not declared, Not applicable and similar | 5 | 0 | 5 | 2 | 0 |
| a dash | 4 | 3 | 3 | 0 | 0 |
| blank | 4 | 4 | 4 | 0 | 0 |
| wording the rule does not cover | 6 | 1 | 1 | 0 | 1 |
| **covered by the rule** | **26** | **7** | **25** | **6** | **0** |
| **not covered** | **6** | **1** | **1** | **0** | **1** |
| **all** | **32** | **8** | **26** | **6** | **1** |

Fields left empty by an injected defect are not in this table. About one in five of the others uses wording the rule does not cover. That share was chosen, and the headline depends on it.

## Passport names, by layout

| Printed as | Fields | Name right, old | Name right, new | Wrong and auto-approved, old | Wrong and auto-approved, new |
|---|---|---|---|---|---|
| Given Names, then Surname | 1 | 1 | 1 | 0 | 0 |
| Last Name, then First Name | 2 | 0 | 0 | 1 | 1 |
| Surname, then Given Name(s) | 8 | 7 | 8 | 0 | 0 |
| SURNAME, GIVEN on one line | 3 | 0 | 0 | 3 | 3 |
| **covered by the rule** | **11** | **8** | **9** | **1** | **1** |
| **not covered** | **3** | **0** | **0** | **3** | **3** |
| **all** | **14** | **8** | **9** | **4** | **4** |

## New errors caused by the fix

Reviewed by a person in the old version, and auto-approved with a wrong field in the new one: `holdout_insurance_claim_006`.

Documents routed differently:

| Document | Old | New | Reasons for review, old | Reasons for review, new | Wrong fields now |
|---|---|---|---|---|---|
| `holdout_insurance_claim_006` | review | auto-approved | nominee_name: name 'N/A' contains no alphabetic content | none | hospital_or_garage |
| `holdout_insurance_claim_013` | review | auto-approved | ifsc_code: IFSC 'NOT AVAILABLE' does not match AAAA0XXXXXX (5th char must be 0) | none | none |
| `holdout_loan_agreement_016` | review | auto-approved | co_applicant_name: name 'N/A' contains no alphabetic content | none | none |

## Still wrong in documents the new version auto-approved

| Document | Field | Stored | Right value | Cause |
|---|---|---|---|---|
| `holdout_insurance_claim_006` | `hospital_or_garage` | No treatment taken | (blank) | empty field read as a value, uncovered wording |
| `holdout_kyc_address_proof_001` | `full_name` | Smt. Amara Luke | Smt. Amara Luke Shukla | another mistake |
| `holdout_kyc_passport_002` | `full_name` | DYAL, HARSH | Harsh Dyal | passport name in the wrong order, uncovered layout |
| `holdout_kyc_passport_005` | `full_name` | GUNEET MAANAS | Guneet Maanas Menon | another mistake |
| `holdout_kyc_passport_007` | `full_name` | PAL CHOUDHURI, JACOB | Jacob Pal Choudhuri | passport name in the wrong order, uncovered layout |
| `holdout_kyc_passport_012` | `full_name` | WALI, PATRICK | Patrick Wali | passport name in the wrong order, uncovered layout |

<details><summary>All 19 fields a rule changed</summary>

| Document | Field | Rule | Model's answer | Stored | Right before | Right now |
|---|---|---|---|---|---|---|
| `holdout_insurance_claim_002` | `nominee_name` | `empty_wording` | Not available | (blank) | no | yes |
| `holdout_insurance_claim_003` | `nominee_name` | `empty_wording` | NONE | (blank) | no | yes |
| `holdout_insurance_claim_004` | `hospital_or_garage` | `empty_wording` | N.A. | (blank) | no | yes |
| `holdout_insurance_claim_005` | `nominee_name` | `empty_wording` | NONE | (blank) | no | yes |
| `holdout_insurance_claim_006` | `nominee_name` | `empty_wording` | N/A | (blank) | no | yes |
| `holdout_insurance_claim_007` | `nominee_name` | `empty_wording` | None | (blank) | no | yes |
| `holdout_insurance_claim_012` | `nominee_name` | `empty_wording` | Not available | (blank) | no | yes |
| `holdout_insurance_claim_013` | `ifsc_code` | `empty_wording` | Not available | (blank) | no | yes |
| `holdout_insurance_claim_016` | `nominee_name` | `empty_wording` | Not given | (blank) | no | yes |
| `holdout_insurance_claim_019` | `nominee_name` | `empty_wording` | NIL | (blank) | no | yes |
| `holdout_kyc_pan_001` | `father_name` | `empty_wording` | NIL | (blank) | no | yes |
| `holdout_kyc_pan_004` | `father_name` | `empty_wording` | Not available | (blank) | no | yes |
| `holdout_kyc_passport_013` | `full_name` | `name_order` | CHAHAL SHIVANI | SHIVANI CHAHAL | no | yes |
| `holdout_loan_agreement_004` | `co_applicant_name` | `empty_wording` | NIL | (blank) | no | yes |
| `holdout_loan_agreement_006` | `co_applicant_name` | `empty_wording` | NA | (blank) | no | yes |
| `holdout_loan_agreement_007` | `co_applicant_name` | `empty_wording` | NA | (blank) | no | yes |
| `holdout_loan_agreement_009` | `co_applicant_name` | `empty_wording` | None | (blank) | no | yes |
| `holdout_loan_agreement_014` | `co_applicant_name` | `empty_wording` | NIL | (blank) | no | yes |
| `holdout_loan_agreement_016` | `co_applicant_name` | `empty_wording` | N/A | (blank) | no | yes |

</details>

## Is it the same model as in the original run?

Before the holdout, 3 original documents were sent to the model again, and 2 came back exactly as they did in the original run.

| Original document | Answer | Values that differ |
|---|---|---|
| `kyc_passport_004` | identical | none |
| `loan_agreement_009` | different | `principal_amount`: 25,00,000 then, Rs. 25,00,000 now; `emi_amount`: 64,565 then, Rs. 64,565 now |
| `insurance_claim_001` | identical | none |

- **The two values that differ are the same amounts** with "Rs." in front. They score as right either way.
- **The digest could not be compared with the original run**, which did not record one. Today's is `68ceab7e468a`.
- **An older copy looks like the same model.** Ollama had kept its record of a copy downloaded on 11 October 2026, digest `c30276f7dffe`. The prompt template and the settings are the same files. Of the 444 parts of the language model, 438 have the same size and precision, and 99.95% of their bytes match. The other 6 differ in size or precision. At most 19 of the 70 original answers came from that copy, because the other 51 were made before it was downloaded.
- **None of this affects old against new**, because both versions used the same answers.

## How it was run

- **Old version:** commit `1d071e7`. **New version:** commit `0ca6210`, committed before the holdout was generated and not changed since.
- The holdout, its labels, and the scripts that run and score it were committed before the model was first asked about it.
- Each version was run once, from a clean checkout of its own commit. The model was called 70 times for the holdout, by the old version. The new version used the same saved answers.
- Model `gemma3:4b` (digest `68ceab7e468a`, Ollama 0.40.25), prompt `extract_v1@1`, OCR `tesseract`, temperature 0.0, seed 42.
- The model took 80 minutes in all, 68 seconds per document on average.

## Limits

- **Synthetic, and by the same author as the rules.** The wording and name formats are ones the author thought of. Documents from somebody else would be a stronger test.
- **The page layouts are the original ones.** Only the names, values, wording and passport name rows are new.
- **The numbers are small.** One document more or less moves these percentages a lot.
- **Given names first is a convention.** Some families, for example many Telugu ones, put the family name first in everyday use. The rule would reorder those too.
