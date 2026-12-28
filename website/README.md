# The ClauseIQ website

A site that replays recorded results, with two things to try live. React, TypeScript, Vite and
Tailwind make finished pages, and one Cloudflare Worker serves them with a small API. There are no
uploads, sign-in, tracking or stored questions.

```bash
npm install --ignore-scripts      # tools go in this folder only
npm run data                      # does not work in this copy: the PDFs it redraws are not included
npm run build                     # finished pages in dist/
npm test                          # the API
npm start                         # http://127.0.0.1:8787, on this machine only (live parts need a login)
node scripts/check-browser.mjs    # uses the running site like a visitor would
node scripts/lighthouse.mjs 3     # real scores on Lighthouse's standard phone
node scripts/shots.mjs            # pictures of every page, in shots/
node scripts/shots-live.mjs       # pictures of the live parts, with real replies (about 60 units)
```

The built content is in `content/`, so everything else here works without `npm run data`.

The browser scripts use the site on this machine. Put `SITE=https://...` in front to use the live one.

The numbers, the allowlist, the wording and the privacy rules are tested in
`tests/test_website.py`, with the rest of the project (`make test`).

## What may be published

`publish.json` lists every file the site may read and every file it may publish. The build stops if
`dist/` holds anything else, and a test watches which files the data builder opens. To add a
document, add it there, run `npm run data`, and **look at every new picture** before building.

- Values are hidden in `scripts/build_data.py` before anything is written, and painted over in the
  pictures. Nothing is hidden in the browser.
- The PDFs in `data/raw` are read to redraw the pages and to find where a quoted line is printed.
  They are never copied. A line is marked only if it is on the page exactly once, word for word.
- The site keeps old builds in `.build/` and deletes nothing.

## The live parts

A visitor can ask a question, answered from the 15 summaries, or have a model read one of the 12 sample
pages. Cloudflare runs the models. They are not the model tested on the Mac.

- **Everything they depend on is in `live/settings.json`**: models, instructions, search and limits. It
  was fixed before the one test in [EVAL_RESULTS_LIVE.md](../EVAL_RESULTS_LIVE.md). Changing it needs a
  new test on new questions and pages.
- `live/vectors.json` holds the summaries as numbers for the search. After changing a summary, run
  `npm run data` and `node scripts/embed.mjs`. A test fails if the two do not match.
- **Limits:** 3 requests a minute, 20 questions and 5 pages a day for each visitor, and 6,000 of
  Cloudflare's 10,000 free units a day for everybody. One Durable Object counts. It keeps the date, the
  units and a count for each scrambled address, and is emptied at midnight UTC.
- **The key that scrambles addresses is a secret.** Here it is in `.dev.vars`, which git ignores. On
  Cloudflare it is set with `wrangler secret put`. Without it, the live parts stay off.
- **Never add a payment method or a paid plan.** On the free plan, going over is an error, not a bill.
- Nothing a visitor types is stored or logged. A model's reply is shown only if it names text it was
  given, and every value read from a page is compared with the record by ordinary code.

## Publishing it

Committing or merging publishes nothing. Someone has to run this, in this folder:

```bash
npm run build && npm test                            # and `make test` and `make privacy`, one level up
npx wrangler deploy --dry-run --outdir .build/upload # shows what would be sent, and sends nothing
npx wrangler deploy                                  # sends dist/ and the Worker to Cloudflare
openssl rand -hex 32 | npx wrangler secret put VISITOR_KEY   # once, after the first deploy with live parts
```

It sends whatever was last built in `dist/`, from whichever branch is checked out. Build first.

**To turn the live AI off, and on again.** Both take effect at once, need no build, and leave the rest of
the site as it is. While it is off, visitors see the recorded results.

```bash
npx wrangler secret delete VISITOR_KEY                       # off
openssl rand -hex 32 | npx wrangler secret put VISITOR_KEY   # on, with a new key that is never shown
```

**Do not count on going back to the version before the live parts.** Cloudflare refuses a rollback past
the point where a Durable Object was added
([its rules](https://developers.cloudflare.com/workers/versions-and-deployments/rollbacks/), read on 27
December 2026). Turn the live AI off instead.

To take it offline, `npx wrangler delete` removes the Worker and its files from Cloudflare. Nothing
on this machine is deleted, and `npx wrangler deploy` puts the site back.

## The API

| Address | What it returns |
|---|---|
| `GET /api/health` | That it is up, and whether the live models are available |
| `GET /api/documents` | The 12 documents, without their fields |
| `GET /api/documents/loan-1` | One document |
| `GET /api/questions` | The 36 recorded questions |
| `POST /api/ask` | The recorded answer to `{"question": "..."}`, or "Not in this demo." |
| `GET /api/metrics` | The recorded results |
| `POST /api/live/ask` | A live answer to `{"question": "..."}`, with the text the model was given |
| `POST /api/live/page` | A live reading of `{"slug": "loan-1"}`, beside the recorded fields |

The two live addresses accept requests only from the site's own pages.

Limits on what a visitor may send are at the top of `worker/api.ts` and in `live/settings.json`.
