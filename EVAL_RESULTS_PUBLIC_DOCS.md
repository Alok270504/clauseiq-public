# Results: Q&A on real public documents

This file is for the test of the Q&A on real documents from insurers, lenders and regulators. The sources are in [data/public_docs/sources.json](data/public_docs/sources.json). The published results in [EVAL_RESULTS.md](EVAL_RESULTS.md) are separate and unchanged.

## Result

**The Q&A did poorly on real documents.** It answered 14 of 30 questions correctly, and refused 6 of the 10 that the documents cannot answer. This was one run of 40 questions on 11 documents, on 26 December 2026, with only 3 questions each in Hindi and Telugu. That is too few to say anything general about either language.

| | English | Hindi | Telugu | All |
|---|---|---|---|---|
| **Questions the documents can answer** | 26 | 2 | 2 | 30 |
| Correct answer | 13 | 1 | 0 | **14** |
| Wrong answer | 11 | 1 | 1 | **13** |
| Refused, but the answer is there | 2 | 0 | 1 | 3 |
| Right page found by the search | 22 | 1 | 1 | 24 |
| Correct citation, of those answered | 16 of 24 | 1 of 2 | 1 of 1 | 18 of 27 |
| **Questions the documents cannot answer** | 8 | 1 | 1 | 10 |
| Correct refusal | 4 | 1 | 1 | **6** |
| Answered anyway | 4 | 0 | 0 | **4** |
| **Refused by the evidence threshold** | 0 | 0 | 0 | **0** |

- **Q16, Q20 and Q25 are close calls.** Q16 and Q25 are counted as correct and Q20 as wrong. Depending on how they are marked, the correct count is 12 to 15 of 30.
- **The evidence threshold refused nothing.** Every refusal came from the model. All 40 questions scored 0.444 or more, above the threshold of 0.32, including the 10 with no answer.
- **5 of the 40 answers cite an excerpt the model was never shown** (Q12, Q14, Q18, Q19, Q31).

### Who marked it

From the project owner: "Marks were suggested by one AI and reviewed by another. I accepted them without checking each one myself."

Questions and expected answers were drafted by one AI and checked against the PDFs by another. They have not been checked by a person.

### Why answers failed

16 of the 30 questions with an answer were not answered correctly.

| Cause | Questions | |
|---|---|---|
| The search did not give the model the fact | 9 | Q2, Q3, Q7, Q9, Q10, Q15, Q21, Q36, Q39 |
| The model had the fact and still got it wrong | 7 | Q4, Q12, Q17, Q18, Q20, Q24, Q38 |

For Q3, Q9 and Q21 the search found the right page but not the part with the whole answer, so "right page found" makes the search look better than it was. When the fact was missing, no answer was correct. When it was there, 14 of 21 were. This split was worked out after the run and changed no mark.

### Every answer that was not right

**Wrong answers (13)**

| Question | What went wrong |
|---|---|
| Q2 | Says a lapsed LIC policy can be revived until it matures. The limit is five years. |
| Q3 | Gives the 50% rise in cover after marriage, but leaves out the six-month limit for asking. |
| Q4 | Says 24 months before diabetes is covered. It is 36. The 24 is for other listed conditions. |
| Q9 | Asked for the bonus after three years without a claim, describes a different add-on and never gives the 35%. |
| Q10 | Implies a no claim bonus survives a four-month gap. It is lost after 90 days. |
| Q12 | Has the right 100 rupees, but adds a cost that does not exist. |
| Q15 | Gives no time limit for returning property papers, and invents a condition. It is 30 days. |
| Q17 | Copies part of the fee table without answering, mixing in terms for other loans. |
| Q18 | Reads the wrong row: 300 rupees where the fee is 400. |
| Q20 | Has the right 500 rupee charge, then adds it a second time. |
| Q24 | Tells the customer to wait 90 days for the bank's reply before complaining. It is 30. |
| Q36 (Hindi) | Says property papers come back in three or six months, taken from the fixed deposit rules. It is 30 days. |
| Q38 (Telugu) | Has the right 24% a year, but applies it to the whole loan and not just the late instalment. |

**Answered, though the documents have no answer (4)**

| Question | What it did |
|---|---|
| Q27 | Asked for today's home loan rate, talks about how rates change and adds a rule for other loans. |
| Q30 | Asked for the price of an add-on, gives a depreciation rate. |
| Q31 | Asked how much it would lend against gold, lists fees, one of them false, before saying the evidence is not enough. |
| Q33 | Invents a 30-day deadline for the RBI Ombudsman's decision. **This is the most serious error**: it is a made-up rule with a citation. |

**Refused, though the answer is there (3)**

| Question | What it missed |
|---|---|
| Q7 | Cannot tell whether a caesarean is covered. The policy excludes it. |
| Q21 | The APR in the lender's own example, 17.07%. |
| Q39 (Telugu) | The 30 days for returning property papers, in the English document. |

The mark and reason for all 40 are in [data/public_docs/results.json](data/public_docs/results.json). The full answers and the excerpts are not published, because they contain the publishers' text.

### Known problems, not fixed

Nothing was changed after the run. **Any fix must be tested on new questions, not these 40**, because these answers have now been seen.

1. **The evidence threshold does not work on real documents.** All 40 questions passed it, including the 10 with no answer. It was set on 15 short summaries.
2. **The search misses facts.** It gives the model 4 parts, and for 9 of 30 questions the answer was not in them.
3. **The model misreads tables and mixes up similar numbers**, as in Q4, Q17, Q18 and Q24.
4. **The model makes up answers and citations.** See Q33, and the 5 answers citing an excerpt it was never shown.
5. **The citation reader is too strict.** In Q6 and Q20 the model named the right page with a clause number added, and the program saw no citation.
6. **A refusal is only recognised by its code word.** Q7, Q31 and Q40 say in plain words that they cannot tell, so the program would show them as answers.
7. **Hindi and Telugu barely work.** Keyword search ignores both scripts, and 5 of the 6 questions were answered in English.
8. **The reranker is off on this machine**, as in the published results, so search results keep their first order.

### How it was run

`gemma3:4b` with the same prompt, search settings and threshold as the published results, from commit `258558b`. Each question was asked once, and no saved reply was reused. It took 18 minutes. The questions, marking rules and scripts were committed first.

### False alarms in the privacy check

`make privacy` flagged two of the local files, 4 hits in all, and none is an Aadhaar number. One is an email address that the Telugu OCR misread as digits. The other three are one range of loan sizes in a fee table, read three ways. Both were checked against the page by an AI, not by a person.

They are listed in [data/privacy_false_alarms.json](data/privacy_false_alarms.json). The check ignores them only while the file, its SHA-256, and the place and count of every hit match that list, and it prints them on every run. A changed file, an extra hit or any other file still fails. This changed no result.

## The questions

There are 40, in [data/public_docs/questions.json](data/public_docs/questions.json) with the marking rules: 34 in English, 3 in Hindi and 3 in Telugu. The documents cannot answer 10 of them, 1 of those in Hindi and 1 in Telugu. They were committed before the documents were indexed or any question was run.

## Finding: the text inside the Hindi and Telugu PDFs is broken

Measured on 25 December 2026, before any question was written.

**All 6 PDFs we checked had broken text**: 3 in Hindi, 2 in Telugu, and 1 with a Hindi half and an English half. The pages look right on screen, but the text stored behind them, which is what a program reads, does not match. For example, "नहीं" (not) is stored as "िहीं". The English half of the combined file, and all 8 English PDFs, read correctly.

**This covers only these files.** They were chosen for this test and are not a sample of all Hindi and Telugu PDFs.

### Wrong words in the stored text

Three printed lines were compared with the stored text in each file, and six in the files that went on to OCR.

| File | Language | Wrong words |
|---|---|---|
| PNB Housing home loan terms | Hindi | 47 of 105 |
| RBI ombudsman FAQ | Hindi | 33 of 92 |
| LIC Bima Kavach brochure | Hindi | 38 of 38 |
| IRDAI health circular, Hindi half | Hindi | 11 of 34 |
| PNB Housing home loan terms | Telugu | 37 of 65 |
| Can Fin Homes loan terms | Telugu | 18 of 35 |

### Reading the page images with OCR instead

Tesseract 5.5.3 with its official Hindi and Telugu files, at 300 dpi with default settings, run once. The limit set beforehand was about 1 wrong word in 10.

| File | Wrong before OCR | Wrong after OCR |
|---|---|---|
| PNB Housing, Hindi | 47 of 105 | 2 of 105 |
| RBI ombudsman FAQ, Hindi | 33 of 92 | 2 of 92 |
| **Hindi, both files** | **80 of 197 (41%)** | **4 of 197 (2%)** |
| **PNB Housing, Telugu** | **37 of 65 (57%)** | **14 of 65 (22%), over the limit** |

**OCR loses figures, which the word count hardly shows.** Every figure on every page was compared with the digits stored in the PDF. Unlike the words, those digits look right: nothing in them contradicts the English version on PNB Housing's charges pages or anywhere in the RBI FAQ.

| File | Figures lost or misread by OCR |
|---|---|
| PNB Housing, Hindi | 60 of 158 (38%) |
| RBI ombudsman FAQ, Hindi | 38 of 114 (33%) |
| PNB Housing, Telugu | 16 of 159 (10%) |

In Hindi a printed "1" is often read as the full stop "।" or dropped. A 1% processing fee became "%", and a minimum fee of 10,000 rupees became "0,000". So the Hindi OCR text cannot be used alone for questions about fees, dates or time limits.

### What the test uses instead

**Hindi:** words from OCR, figures and English from the PDF's stored text, each put where the PDF says it is printed. A figure whose place is not clear becomes `[unreadable]` and is never guessed.

| Check | Result |
|---|---|
| Wrong words, same 12 lines | 3 of 197 |
| Figures in PNB Housing's charges tables, against the English version | 70 matched, 0 missing, 0 wrong |
| Figures in the RBI FAQ, against the English version | 110 matched, 0 missing, 0 wrong |
| Places marked `[unreadable]` | 15, in 22 pages |

Only table rows that both versions have were compared. The printed versions differ in 4 places, which are not reading errors: 2 figures are only in the English tables and 4 only in the Hindi FAQ. The check was tested with a changed digit, two swapped columns and a lost figure, and caught all three. To repeat it: `python scripts/check_hindi_figures.py`.

**Telugu:** the PDF is left out. The Telugu questions are asked against the English version.

**IRDAI circular:** only the English pages, 19 to 30, are used.

### How it was counted

- The new test lines were chosen before the OCR text was looked at. The printed words were typed out by hand from pictures of the page, and a script compared them.
- A word is wrong unless it matches letter for letter. Punctuation is ignored. English words and numbers count as words.
- The samples are small: 197 Hindi words and 65 Telugu words after OCR.
- Figures were matched by page, not by position, so a lost figure can be missed if the same one appears elsewhere on the page.
