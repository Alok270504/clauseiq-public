# How ClauseIQ masks Aadhaar numbers

An Aadhaar number has 12 digits. ClauseIQ keeps only the last four. The first eight are
hidden in the text, in page images and in the saved copy of an uploaded PDF.

## The steps, and why each one exists

1. **Read the text, then mask it.** The number's built-in checksum is tested while the full
   number is still there. Then it becomes `XXXX XXXX 1234`. *Why:* the language model only
   ever sees the masked text, so it cannot repeat a number it was never given.
2. **Find the number in the picture.** OCR reads the page upright and turned. A line at a
   slant is read at its own angle. *Why:* masking the text does nothing to the picture, and a
   photocopied card is often pasted in crooked.
3. **Cover the first eight digits, and any QR code.** *Why:* the last four are enough to check
   the document. Older Aadhaar cards carry the full number in the QR code.
4. **Read the page again.** *Why:* the number may be printed twice. The page is trusted only
   when a fresh read finds nothing.
5. **Cover what could not be read.** *Why:* if nobody could read it, nobody knows that it is
   not a number.
6. **If in doubt, hide the whole page** and send the document to a person. *Why:* hiding a page
   by mistake is a nuisance. Showing a number by mistake cannot be undone.
7. **Save a rebuilt PDF, not the original.** *Why:* a PDF can also hold the number in comments,
   form fields and attachments. The original's SHA-256 fingerprint is kept, so the same file
   can be recognised later.
8. **Check the result.** `make privacy` reads the project's text, databases, images and PDFs,
   and fails if it finds a number. *Why:* it tests what happened, not what was intended.

## What it can't catch

- A number partly under a stamp, or handwritten, when nothing nearby says Aadhaar.
- Very poor scans, such as a faint fax. If OCR misreads a digit, the checksum cannot confirm
  the number, and a label beside it is the only clue left.
- Some unusual files, such as a second barcode on a page, or slanted text drawn as shapes.
- It reads English only. Hindi text, photos and signatures are often covered because they
  cannot be read, not because they hold a number.
- `make privacy` reads images with the same code, so it shares these blind spots.

It has been tested on made-up documents and drawn cards, never on a real card. The full list
of known limits is in [the audit](audit-2026-12-25.md).

## Five questions an interviewer might ask

**Why mask when the document arrives, and not when it is displayed?**
Masking on display leaves the full number in the database, the logs and the backups, and one
forgotten screen leaks it. Masking on arrival leaves nothing to leak.

**How do you tell an Aadhaar number from any other 12 digits?**
By how it is written, by the word Aadhaar beside it, and by its checksum, which every real
number passes. About one random number in ten passes too, so a few others get masked. That is
the cheaper mistake.

**Why rebuild the PDF and not just black out the number?**
A black box can sit on top of text that is still there. A PDF made only of masked pictures has
nothing underneath. The price is that its text cannot be selected, and the original can no
longer be examined for tampering.

**How do you know this did not change your accuracy figures?**
The model's text comes from the untouched page, and pictures are masked afterwards. All 70
documents were run again from saved model answers, and every result matched.

**Would you use this on real customers' documents?**
Not yet. Reviewers who tried to break it found holes in the first version, and the ones that
mattered were fixed. It still needs real cards, with permission, OCR for Indian languages, a
login, and a measured miss rate.
