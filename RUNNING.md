# Running ClauseIQ

Some files are left out of this repository, so a few commands do less than they did for the author. The
README says [which ones](README.md#what-is-not-in-this-repository).

## First, the thing that confuses people

ClauseIQ has **two surfaces over one pipeline**, and you do not need both.

```
                    ┌─────────────────────────────┐
                    │  clauseiq.service           │  the pipeline
                    │  (ingest → extract →        │  (a Python library,
                    │   validate → score → route) │   not a server)
                    └──────────┬──────────────────┘
                               │
              ┌────────────────┴────────────────┐
              │                                 │
   ┌──────────▼──────────┐          ┌───────────▼───────────┐
   │ Streamlit console   │          │  FastAPI backend      │
   │ :8501               │          │  :8000  (optional)    │
   └─────────────────────┘          └───────────────────────┘
                               │
                    ┌──────────▼──────────┐
                    │  Ollama :11434      │  ← the only service you MUST have
                    │  (serves gemma3:4b) │
                    └─────────────────────┘
```

`src/clauseiq/` is a **library**, not a web service. By default the console imports it and
runs the pipeline in its own process, so **one command is all you need**. The FastAPI
backend is a second, optional surface over exactly the same code, for programmatic access
or a multi-client deployment.

| What you want | What to run | Services |
|---|---|---|
| Just use the console | `make run` | Ollama + Streamlit |
| An API to call from code | `make api` | Ollama + FastAPI |
| Both, console talking to the API | `make dev` | Ollama + FastAPI + Streamlit |

**Ollama is the only hard dependency.** It is a background service on macOS, so it is
probably already running. Check with `curl localhost:11434/api/tags`.

---

## Path A: Terminal

### One-time setup

```bash
cd clauseiq-public
make setup       # Python 3.11 venv via uv, dependencies, OCR engine, preflight checks
```

If `make setup` reports a problem, `make preflight` tells you exactly what and how to fix
it. It checks that Ollama actually honours JSON-schema-constrained decoding, not merely
that it answers, because that is the check that makes extraction from a small model
reliable.

```bash
make data        # make 70 documents, each marked SYNTHETIC (under a minute, seeded)
make index       # build the RAG index (~2 min; downloads the embedding model once)
make extract     # run the pipeline over all 70 documents
```

**`make extract` is slow the first time.** The saved model answers belong to documents that are not
in this repository, so the model reads all 70. On an 8 GB Mac the model time alone was 109 minutes.
After that, your own answers are saved and replayed.

**`make extract` followed by `make eval` does not give the published numbers.** The documents are not
the same ones, and the two v1.1 correction rules are applied. It overwrites `EVAL_RESULTS.md` and the
README's table with the new figures, and `make data` rewrites `data/labels`. To bring the published
files back: `git checkout data/labels README.md EVAL_RESULTS.md data/out`.

### Then pick one

**Console only** (simplest, and what the project is designed around):

```bash
make run
```
Opens http://localhost:8501

**API only:**

```bash
make api
```
Interactive docs at http://localhost:8000/docs

**Both, with the console calling the API over HTTP:**

```bash
make dev
```
Starts the API on :8000, waits for its health check, then runs the console on :8501 in
remote mode. `Ctrl+C` stops the console and the trap cleans up the API. If something is
left running, `make stop`.

### Verify it works

```bash
curl localhost:8000/health | python3 -m json.tool     # which dependencies are up
curl -X POST localhost:8000/extract/corpus/kyc_pan_001 | python3 -m json.tool
curl -X POST localhost:8000/qa \
  -H 'Content-Type: application/json' \
  -d '{"question":"How often must KYC be refreshed for a high risk customer?"}'
```

Ask it something off-corpus to see the refusal path:

```bash
curl -X POST localhost:8000/qa \
  -H 'Content-Type: application/json' \
  -d '{"question":"What is the capital of France?"}'
```

That returns `"insufficient": true` and `"gated_before_model": true` — the refusal was
decided deterministically, without a model call.

### Stopping things

```bash
make stop                                  # whatever `make dev` started
pkill -f "streamlit run app/main.py"       # the console
pkill -f "uvicorn clauseiq"                # the API
```

---

## Path B: Claude Code

In Claude Code the mechanics are the same; the difference is that a long-running server
would block the session, so background it.

### Setup

Ask for it in plain language, or run the commands directly:

> Run `make setup`, then `make data`, then `make index`, then `make extract`.

Each is a normal foreground command and finishes on its own.

### Starting a server without blocking the session

A foreground `make run` never returns, so run it detached:

```bash
nohup .venv/bin/streamlit run app/main.py \
  --server.port 8501 --server.headless true \
  --browser.gatherUsageStats false > /tmp/clauseiq-console.log 2>&1 &
```

For the API:

```bash
nohup .venv/bin/uvicorn clauseiq.api.app:app \
  --host 127.0.0.1 --port 8000 --app-dir src > /tmp/clauseiq-api.log 2>&1 &
```

For both, with the console in remote mode, start the API first and then:

```bash
CLAUSEIQ_API_MODE=remote \
  CLAUSEIQ_API_BASE_URL=http://localhost:8000 \
  nohup .venv/bin/streamlit run app/main.py --server.port 8501 \
  --server.headless true --browser.gatherUsageStats false \
  > /tmp/clauseiq-console.log 2>&1 &
```

`--server.headless true` matters: without it Streamlit tries to open a browser and prompts
for an email on first run, which hangs a non-interactive session.

### Confirm it came up

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8501/_stcore/health
curl -s http://localhost:8000/health
```

Then open http://localhost:8501 in a browser, or ask Claude Code to show it in the
built-in browser pane.

### Reading logs and stopping

```bash
tail -40 /tmp/clauseiq-console.log
tail -40 /tmp/clauseiq-api.log
pkill -f "streamlit run app/main.py"; pkill -f "uvicorn clauseiq"
```

---

## Switching the console between local and remote

Three ways, in increasing precedence:

1. **`config.yaml`** — set `api.mode: local` or `remote`. This is the durable setting.
2. **Environment variable** — `CLAUSEIQ_API_MODE=remote`. Overrides the file, which is how
   one container image serves both roles.
3. Nothing else. Only `api.mode`, `api.base_url`, `api.host` and `api.port` can be
   overridden by the environment, on purpose: anything that affects a *result* stays in
   `config.yaml` so a number can always be traced to a file under version control rather
   than to someone's shell.

The console states which mode it is in, in the sidebar and in the configuration table on
the home page. If you set `remote` and the API is down, it falls back to local **with a
visible warning** rather than refusing to start.

---

## Which pages need what

| Page | Needs |
|---|---|
| Upload & Extract | Ollama running |
| Compliance Q&A | Ollama running, plus `make index` |
| Review Queue, Audit Log | `make extract` (populates SQLite) |
| Metrics | `make eval` (writes `data/out/metrics.json`) |

---

## Docker

```bash
make docker-build     # single image
make docker-up        # API + console as two containers (docker compose)
```

**Neither has ever been run.** The Docker daemon was not available on the development
machine, so the Dockerfile and `docker-compose.yml` are written and reviewed but unproven.
`make dev` is the supported way to run both services. The model deliberately stays on the
host in both files: the containers reach it at `host.docker.internal:11434`, so on Linux
you need `extra_hosts: ["host.docker.internal:host-gateway"]`.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `make preflight` fails on Ollama | Not running. `ollama serve`, or open Ollama.app. |
| Preflight says schema decoding is not honoured | Ollama is too old. `brew upgrade ollama`. Extraction quality depends on this. |
| First Q&A question takes ~30s longer | The embedding model loading into the process. Not a hang. |
| Extraction seems stuck | Normal. 40 to 180 seconds per document on local inference. Watch the log. |
| A document times out and returns all nulls | Memory pressure. Close other apps; `llm.timeout_s` is already 900. |
| Console slow, or the machine swaps | 8 GB is tight. Set `rag.rerank_enabled: false` to free ~200 MB. |
| Metrics page says no evaluation found | Run `make eval`. |
| Review Queue is empty | Run `make extract`. |
| Console says the API is unreachable | Start it with `make api`, or set `api.mode: local`. |
| Port already in use | `make stop`, or `lsof -ti:8501 \| xargs kill`. |

When in doubt: **`make preflight`**. It names the problem and the command that fixes it.
