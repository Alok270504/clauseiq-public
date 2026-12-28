# ClauseIQ. Local-first document intelligence for Indian BFSI.
#
# Everything runs on this machine. No API key and no spend.

.DEFAULT_GOAL := help
SHELL := /bin/bash

PY        := .venv/bin/python
PIP       := uv pip install --python .venv/bin/python
PYTHON311 := 3.11

.PHONY: help setup venv deps ocr preflight data index extract eval test privacy run \
        api dev stop threshold-sweep demo-pack demo demo-check report clean clean-all \
        docker-build docker-run docker-up docker-down lint all holdout-eval

help: ## Show this help
	@echo "ClauseIQ"
	@echo ""
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'
	@echo ""
	@echo "First run:  make setup && make data && make index && make run"

setup: venv deps ocr preflight ## Full first-time setup
	@echo ""
	@echo "Setup complete. Next: make data && make index && make run"

venv: ## Create the Python 3.11 virtualenv
	@command -v uv >/dev/null 2>&1 || { \
		echo "uv is required: https://docs.astral.sh/uv/getting-started/installation/"; \
		exit 1; }
	@test -d .venv || uv venv --python $(PYTHON311) .venv
	@echo "venv: $$($(PY) --version)"

deps: ## Install Python dependencies
	$(PIP) -r requirements.txt

ocr: ## Ensure an OCR engine is available
	@# tesseract is preferred; RapidOCR is the pip-only fallback so setup never
	@# depends on an hour-long Homebrew source build.
	@if command -v tesseract >/dev/null 2>&1; then \
		echo "ocr: tesseract $$(tesseract --version 2>&1 | head -1 | awk '{print $$2}')"; \
	elif $(PY) -c "import rapidocr_onnxruntime" >/dev/null 2>&1; then \
		echo "ocr: RapidOCR (tesseract absent). For better word spacing: brew install tesseract"; \
	else \
		echo "ocr: installing the RapidOCR fallback"; \
		$(PIP) "rapidocr-onnxruntime>=1.3,<2"; \
	fi

preflight: ## Check the environment (run this first when anything misbehaves)
	$(PY) scripts/preflight.py

data: ## Regenerate the synthetic corpus and ground-truth labels (seeded)
	$(PY) scripts/generate_corpus.py --clean

index: ## Build the retrieval index (ChromaDB + BM25)
	$(PY) -c "import sys; sys.path.insert(0,'src'); \
from clauseiq.rag.index import build_index; \
ix = build_index(force=True); print(f'indexed {ix.collection.count()} chunks')"

extract: ## Run the pipeline over the whole corpus
	$(PY) scripts/extract_all.py

eval: ## Regenerate EVAL_RESULTS.md from an actual run
	$(PY) scripts/evaluate.py

holdout-eval: ## Score the saved v1.1 holdout runs again (EVAL_RESULTS_V1.1.md)
	$(PY) scripts/evaluate_holdout.py

bakeoff: ## Measure candidate local models and pick a default
	$(PY) scripts/bakeoff.py

test: ## Run the test suite
	$(PY) -m pytest tests/ -q

privacy: ## Scan every output surface for an unmasked Aadhaar
	$(PY) scripts/check_privacy.py

run: ## Launch the Streamlit console (in-process pipeline; this is all you need)
	.venv/bin/streamlit run app/main.py

api: ## Launch the FastAPI backend on :8000 (docs at /docs)
	@# Only needed for programmatic access, or to run the console in remote mode.
	@# The console works without this: api.mode defaults to local.
	.venv/bin/uvicorn clauseiq.api.app:app \
		--host $$($(PY) -c "import sys;sys.path.insert(0,'src');from clauseiq.config import load_config;print(load_config().get('api.host'))") \
		--port $$($(PY) -c "import sys;sys.path.insert(0,'src');from clauseiq.config import load_config;print(load_config().get('api.port'))") \
		--app-dir src --reload

dev: ## Run BOTH services: API on :8000 and console on :8501
	@# Starts the API in the background, waits for it to answer, then runs the console
	@# in the foreground so Ctrl+C stops the console and the trap cleans up the API.
	@echo "starting the API on :8000..."
	@.venv/bin/uvicorn clauseiq.api.app:app --port 8000 \
		--host $$($(PY) -c "import sys;sys.path.insert(0,'src');from clauseiq.config import load_config;print(load_config().get('api.host'))") \
		--app-dir src > /tmp/clauseiq-api.log 2>&1 & echo $$! > /tmp/clauseiq-api.pid
	@trap '$(MAKE) --no-print-directory stop' EXIT INT TERM; \
	for i in $$(seq 1 40); do \
		if curl -fsS -m 2 http://localhost:8000/health >/dev/null 2>&1; then \
			echo "API ready at http://localhost:8000/docs"; break; fi; \
		sleep 1; \
		if [ $$i -eq 40 ]; then \
			echo "the API did not come up; see /tmp/clauseiq-api.log"; exit 1; fi; \
	done; \
	echo "starting the console on :8501 in remote mode..."; \
	CLAUSEIQ_API_MODE=remote .venv/bin/streamlit run app/main.py \
		--server.port 8501 --browser.gatherUsageStats false

stop: ## Stop background services started by `make dev`
	@if [ -f /tmp/clauseiq-api.pid ]; then \
		kill $$(cat /tmp/clauseiq-api.pid) 2>/dev/null || true; \
		rm -f /tmp/clauseiq-api.pid; echo "API stopped"; fi
	@pkill -f "streamlit run app/main.py" 2>/dev/null && echo "console stopped" || true

all: data index extract eval test ## Full pipeline from scratch

clean: ## Remove generated artifacts (keeps the corpus and the response cache)
	rm -rf data/out data/pages data/chroma data/clauseiq.db
	find . -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache

clean-all: clean ## Also remove the corpus and the cached model responses
	@echo "This deletes the response cache, so the next eval must re-run the model."
	rm -rf data/raw data/labels data/cache

docker-build: ## Build the container image
	docker build -t clauseiq:latest .

docker-run: ## Run the console in Docker, reaching Ollama on the host
	@# The model stays on the host: the container talks to it over the host gateway.
	docker run --rm -p 127.0.0.1:8501:8501 \
		-e OLLAMA_HOST=http://host.docker.internal:11434 \
		-v "$$(pwd)/data:/app/data" \
		clauseiq:latest

docker-up: ## Run API and console as two containers (docker compose)
	docker compose up --build

docker-down: ## Stop the compose stack
	docker compose down

lint: ## Compile-check every source file
	$(PY) -m compileall -q src app scripts tests && echo "all files compile"

threshold-sweep: ## Check whether the review threshold changes any decision
	$(PY) scripts/threshold_sweep.py

report: ## Build the project report PDF from the measured results
	@# The tables are read from data/out/metrics.json, so the PDF
	@# cannot drift from the run it reports on.
	$(PY) scripts/build_report.py

demo-pack: ## Rebuild the public demo payload from the current run
	$(PY) scripts/build_demo_pack.py

demo: ## Run the public read-only demo locally, exactly as it deploys
	@# Same env the host sets, so what you see here is what visitors see.
	CLAUSEIQ_DEMO=1 CLAUSEIQ_DEMO_READ_ONLY=1 CLAUSEIQ_LLM_BACKEND=heuristic \
		.venv/bin/streamlit run app/main.py

demo-check: ## Verify the demo runs on the slim dependency set (no torch/chromadb)
	@# Builds a throwaway venv from requirements-demo.txt and boots both services
	@# against it. This is what catches a module-level ML import that would make the
	@# free-tier deployment die with an out-of-memory kill.
	@set -e; \
	TMP=$$(mktemp -d); \
	echo "building a slim venv in $$TMP..."; \
	uv venv --python $(PYTHON311) $$TMP/venv >/dev/null 2>&1; \
	uv pip install --python $$TMP/venv/bin/python -r requirements-demo.txt >/dev/null 2>&1; \
	echo "checking the import graph..."; \
	PYTHONPATH=src $$TMP/venv/bin/python -c "import clauseiq.demo, clauseiq.service, clauseiq.api.app; import sys; \
heavy=[m for m in ('torch','sentence_transformers','chromadb','cv2','ollama') if m in sys.modules]; \
assert not heavy, heavy; print('  no heavy imports')"; \
	echo "booting the API..."; \
	CLAUSEIQ_DEMO=1 CLAUSEIQ_LLM_BACKEND=heuristic PYTHONPATH=src \
		$$TMP/venv/bin/uvicorn clauseiq.api.app:app --port 8799 --app-dir src >$$TMP/api.log 2>&1 & \
	API=$$!; \
	for i in $$(seq 1 25); do sleep 1; \
		if curl -fsS -m 2 -o /dev/null http://localhost:8799/health 2>/dev/null; then break; fi; \
	done; \
	curl -fsS http://localhost:8799/demo | $(PY) -c "import json,sys; d=json.load(sys.stdin); print(f\"  demo enabled={d['enabled']} read_only={d['read_only']} artifacts={d['artifacts']}\")"; \
	kill $$API 2>/dev/null || true; rm -rf $$TMP; \
	echo "demo-check passed"
