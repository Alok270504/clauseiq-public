---
doc_id: irdai-12-health-claim-documents
title: Health claim documentation and common deficiencies
regulator: IRDAI
instrument: Health insurance claims practice
effective_date: 2024-05-29
version: "1.0"
topics: [insurance, health, claims, documents, deficiency]
---

# Health claim documentation and common deficiencies

A health insurance claim is assessed on a documentary record, and most disputes are
traceable to that record rather than to the medical facts.

The core set comprises the completed claim form signed by the claimant, the policy
reference, the treating hospital's discharge summary, the itemised bill with payment
receipts, investigation reports supporting the diagnosis, and the identification of the
insured person. Where the claim is for an accident, additional contemporaneous evidence of
the incident is expected. Where the payout is to be made by transfer, bank account details
including the branch identifier are required.

The recurring deficiencies are mundane and mostly mechanical. The name on the claim form
differs from the name on the policy, usually because of an expansion or omission of a
middle name rather than fraud. The date of the incident is inconsistent with the date of
admission or with the date the claim was intimated. The amount claimed exceeds the sum
insured or the applicable sub-limit. The branch identifier for the payout account is
malformed. A required field is simply blank.

Each of these is detectable without clinical judgement, which is what makes the claims
intake process a good candidate for automation with a human in the loop. The system can
determine that a name does not match or that a date sequence is impossible; it should not
determine whether a treatment was medically necessary.

A deficiency should be raised once, completely, rather than in sequence, because serial
requisitions extend the settlement clock and are the principal source of policyholder
complaint in this area.
