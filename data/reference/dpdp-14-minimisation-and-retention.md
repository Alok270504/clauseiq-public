---
doc_id: dpdp-14-minimisation-and-retention
title: Data minimisation, accuracy and erasure
regulator: MeitY
instrument: Digital Personal Data Protection Act, 2023
effective_date: 2023-08-11
version: "1.0"
topics: [dpdp, minimisation, retention, erasure, accuracy, masking]
---

# Data minimisation, accuracy and erasure

A data fiduciary must process only the personal data necessary for the specified purpose.
Minimisation is a design constraint rather than a reporting obligation: the question is
not whether excess data was misused but whether it was collected at all.

The fiduciary is responsible for the completeness, accuracy and consistency of the data it
processes, particularly where the data is used to make a decision affecting the individual
or is disclosed onward. In an extraction pipeline this responsibility attaches to the
extracted values, not merely to the source document: a value read incorrectly from a
correct document is inaccurate data.

Personal data must be erased once the purpose is no longer served and retention is not
required by law. Where the individual withdraws consent, erasure follows unless another
lawful basis applies. A fiduciary that engages a processor must ensure the processor
erases as well, which requires knowing where copies went.

Two design patterns follow directly and are worth stating plainly. First, an identifier
that is needed for matching but not for display should be stored in a reduced form, such
as retaining only the last digits of a long identifier, so that a breach exposes less
than a full record. Second, redaction performed at the point of ingestion is materially
stronger than redaction performed at the point of display, because the latter leaves the
full value in storage, in logs, in backups and in anything derived from them.

Security safeguards are required, and a personal data breach must be notified to the
regulator and to affected individuals. Notification obligations are a poor substitute for
not holding the data, which is the point minimisation is making.
