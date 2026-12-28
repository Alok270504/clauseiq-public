---
doc_id: rbi-kyc-07-address-proof
title: Proof of address and deemed documents
regulator: RBI
instrument: KYC Master Direction
effective_date: 2016-02-25
version: "1.1"
topics: [kyc, address, utility-bill, deemed-ovd]
---

# Proof of address and deemed documents

Where the officially valid document a customer presents does not carry their current
address, a limited class of other records is deemed acceptable as proof of address. This
is a narrow accommodation for a common practical problem: people move more often than
they replace identity documents.

The deemed class includes recent utility bills for services such as electricity,
telephone, piped gas and water, property or municipal tax receipts, pension payment
orders for retired employees where they carry the address, and accommodation allotment
letters from employers of a specified standing along with leave and licence agreements.

Recency is the operative constraint on utility bills. A bill is acceptable only if it is
not older than a short window, conventionally two months from issue. A bill that was valid
evidence when collected becomes stale, and a file relying on a bill now outside the window
is deficient even though nothing about it changed.

The accommodation is time-limited in a second sense. Where address proof is supplied
through a deemed document, the customer is expected to supply an officially valid document
carrying the current address within a defined period, commonly three months.

For an automated pipeline, two checks follow directly. The document type must be inside
the deemed class, and the document date must be inside the recency window relative to the
date of assessment rather than the date of upload. A system that validates the first and
not the second will accept stale evidence indefinitely.
