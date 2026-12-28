# The live models on the website: one test

The website can answer a question live and read a sample page live, with models that Cloudflare runs.
This is the one test of them, on 27 December 2026. It says nothing about the system on the Mac, and
no result in `EVAL_RESULTS.md`, `EVAL_RESULTS_V1.1.md` or `EVAL_RESULTS_PUBLIC_DOCS.md` applies here.

From the project owner: "Marks were suggested by one AI and reviewed by another. I accepted them
without checking each one myself." The rules were fixed and committed before the run (`0e32624`), and
nothing the models depend on has changed since.

## Questions

The 36 recorded questions, asked once each. Model: Gemma 4 26B. Search: BGE Small.

| | Count |
|---|---|
| **Questions with an answer in the summaries** | **30** |
| Correct | 29 |
| Wrong | 0 |
| Wrongly refused | 1 (q12) |
| Citation states the answer, of those answered | 29 of 29 |
| **Questions with no answer in the summaries** | **6** |
| Correctly refused | 6 |
| Answered anyway | 0 |

**q12**, whether closing an account lets a bank delete the customer's file at once, was refused. The
search picked two other summaries, so the model was never given the one that says no.

## Reading a page

Page 1 of each of the 12 sample documents, read once each by Gemma 4 26B. All the fields are on it.

| | Count |
|---|---|
| Readable fields read correctly | 83 of 83 |
| Covered fields given a made-up value | 0 of 17 |

**Since the test:** On 28 December, the live model misread one amount on claim-4 in all three readings:
Rs. 37,200 as Rs. 37.200. It had read it correctly in this test.

20 of the 83 are partly covered, and only the part that can be seen was compared. 3 are empty. The rule
was to leave this feature out below 90%, or if any covered value was made up. It was only 12 documents.

## Why these numbers look better than they should

- **The questions are easy for it.** They were written from the same 15 short summaries that hold the
  answers, often in the same words. On real public documents, the system on the Mac got 14 of 30. The
  live models have never been tried on real documents.
- **The pages are clean and alike.** They are computer-made, from the same few templates as the practice
  pages. Real scans, stamps and handwriting were not tested.
- It was one run. A hosted model can change without notice, and can answer differently next time.

## How the models were chosen

On 28 practice questions and 22 practice pages. No practice question repeats or rewords any of the 36,
and no practice page is one of the 12.

- **Answers.** Granite 4.0 H Micro, the first choice, got 13 of the 18 answerable practice questions
  right, and one of the other five got no reply at all. Gemma got 17. Both refused what they should
  have, so Gemma replaced Granite.
- **Search.** With the four closest passages, the search often missed the one with the answer. Giving
  the model the two closest summaries whole fixed most of that. Three did no better.
- **Pages.** In practice the model filled a covered field with a neighbouring line on 2 of the first 9
  pages, and on one of them again after a first correction. It also once called a readable name covered. The instructions were made clearer twice.
  It did not happen on the last 5 practice bills, or in the test. It could still happen.

## Units used

Cloudflare's free plan gives 10,000 units a day. The site stops at 6,000.

| | Average | Most |
|---|---|---|
| One question | 10.5 | 11.9 |
| One page | 8.3 | 9.2 |

30 questions and 10 pages in a day would use about 400 units. The cap is about 570 questions or 720
pages. Units are worked out from the tokens each model reports and Cloudflare's published prices.

## Known problems

- The search can miss the right summary, and then the model refuses a question it could have answered.
- The numbered sources show which text the model says it used. That it used it is not checked.
- The limit for one visitor goes by network address. People who share one share the limit, and someone
  with many addresses can get past it. The daily cap still holds.

Any change to the models, the instructions, the search or the limits needs a new test on new questions
and new pages, not these. The replies and marks are in `website/live/results.json`.
