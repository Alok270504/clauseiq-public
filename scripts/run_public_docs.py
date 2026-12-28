"""Ask the 40 questions on the real public documents, once.

    python scripts/run_public_docs.py index     # read, split and index the PDFs
    python scripts/run_public_docs.py ask       # ask every question that has no answer yet

**Nothing can be adjusted to the results.** Both steps refuse to start with uncommitted changes,
and ``ask`` refuses to carry on if the commit, the questions or the index differ from the ones it
started with.

**Each question is asked once.** An answer is written to disk as soon as it exists, with the
excerpts the search found, and a question that has one is skipped. A question the model gave no
reply to, because it timed out or was stopped, is logged as a failure and may be asked again.

The model's replies are not cached and no earlier reply is used. Everything goes to
``data/public_docs/local/run``, which git ignores, because the excerpts are the publishers' text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
# The search models are already on this machine. Without this, the library asks its website
# about them each time.
os.environ.setdefault("HF_HUB_OFFLINE", "1")

from clauseiq.config import load_config, load_dotenv_if_present  # noqa: E402


def git(*command: str) -> str:
    return subprocess.run(["git", "-C", str(REPO_ROOT), *command],
                          capture_output=True, text=True, check=True).stdout.strip()


def committed() -> str:
    """The current commit. Stops when anything is uncommitted."""
    changes = git("status", "--porcelain")
    if changes:
        raise SystemExit(f"commit or set aside these changes first:\n{changes}")
    return git("rev-parse", "HEAD")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def append(path: Path, row: dict[str, Any]) -> None:
    """Add one line and force it to disk, so that a crash cannot lose an answer."""
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def record(question: dict[str, Any], answer: Any) -> dict[str, Any]:
    """What is kept for one question. Marks are not decided here, only facts that can be counted."""
    accepted = {(d, p) for d, pages in question.get("accepted_pages", {}).items() for p in pages}
    found = {r.chunk.chunk_id: r.chunk for r in answer.retrieved}
    citations = []
    for c in answer.citations:
        chunk = found.get(c.chunk_id)
        citations.append({
            "as_written": str(c),
            # A citation of an excerpt the model was never given is made up.
            "in_excerpts": chunk is not None,
            "document": c.doc_id, "page": chunk.page if chunk else c.page,
            "page_number_right": chunk is not None and chunk.page == c.page,
            "accepted": chunk is not None and (chunk.doc_id, chunk.page) in accepted,
        })
    refused_by = None
    if answer.insufficient:
        refused_by = "evidence threshold" if answer.gated_before_model else "model"
    return {
        "id": question["id"], "language": question["language"], "question": question["question"],
        "answer": answer.text, "refused": answer.insufficient, "refused_by": refused_by,
        "right_page_found": any((r.chunk.doc_id, r.chunk.page) in accepted
                                for r in answer.retrieved) if accepted else None,
        "citation_correct": any(c["accepted"] for c in citations) if accepted else None,
        "citations": citations,
        "excerpts": [{
            "rank": n, "document": r.chunk.doc_id, "page": r.chunk.page, "chunk": r.chunk.index,
            "accepted_page": (r.chunk.doc_id, r.chunk.page) in accepted,
            "similarity": round(r.similarity, 4), "meaning_rank": r.vector_rank,
            "keyword_rank": r.bm25_rank, "reranked": r.rerank_score is not None,
            "text": r.chunk.text,
        } for n, r in enumerate(answer.retrieved, 1)],
        "top_score": round(answer.top_score, 4), "note": answer.error,
        "model": answer.model, "prompt": answer.prompt_version,
        "seconds": round(answer.latency_s, 1), "tokens_in": answer.prompt_tokens,
        "tokens_out": answer.completion_tokens,
        "asked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def ask_all(questions: list[dict[str, Any]], folder: Path, ask: Callable[[str], Any]) -> int:
    """Ask every question without a saved answer. Returns how many are still without one."""
    folder.mkdir(parents=True, exist_ok=True)
    answers, failures = folder / "answers.jsonl", folder / "failures.jsonl"
    done = {row["id"] for row in read_rows(answers)}
    missing = 0
    for question in questions:
        if question["id"] in done:
            continue
        reply = ask(question["question"])
        if reply.error and reply.insufficient:
            missing += 1
            append(failures, {"id": question["id"], "error": reply.error,
                              "at": datetime.now().astimezone().isoformat(timespec="seconds")})
            print(f"Q{question['id']}: no reply ({reply.error})", flush=True)
            continue
        row = record(question, reply)
        append(answers, row)
        print(f"Q{row['id']} saved, {row['seconds']}s", flush=True)
    return missing


def run_facts(commit: str, questions: Path, index: Path) -> dict[str, Any]:
    """What must stay the same for the whole run."""
    return {"commit": commit, "questions_sha256": sha256(questions),
            "index_sha256": sha256(index / "chunks.json")}


def start_or_resume(folder: Path, facts: dict[str, Any], details: dict[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "run.json"
    if not path.exists():
        path.write_text(json.dumps({**facts, **details}, indent=1) + "\n", encoding="utf-8")
        return
    started = json.loads(path.read_text(encoding="utf-8"))
    changed = [k for k, v in facts.items() if started[k] != v]
    if changed:
        raise SystemExit(f"this run started with a different {', '.join(changed)}; not continuing")


def main() -> int:
    ap = argparse.ArgumentParser(description="Ask the public-document questions, once.")
    ap.add_argument("step", choices=["index", "ask"])
    step = ap.parse_args().step
    load_dotenv_if_present()
    cfg, commit = load_config(), committed()

    from clauseiq.rag import public_docs

    if step == "index":
        began = time.perf_counter()
        index = public_docs.build_public_index()
        print(f"indexed {len(index.chunks)} parts of {len({c.doc_id for c in index.chunks})} "
              f"documents in {time.perf_counter() - began:.0f}s, from commit {commit[:7]}")
        return 0

    from clauseiq.extract.backends.ollama_backend import OllamaBackend
    from clauseiq.extract.cache import ResponseCache
    from clauseiq.rag.answer import answer_question

    path, folder = cfg.path_for("public_docs_questions"), cfg.path_for("public_docs_run")
    questions = json.loads(path.read_text(encoding="utf-8"))["questions"]
    index = public_docs.load_public_index()
    backend = OllamaBackend(cache=ResponseCache(enabled=False))
    digest = {m.model: m.digest for m in backend.client.list().models}.get(backend.model, "")
    start_or_resume(folder, run_facts(commit, path, cfg.path_for("public_docs_index")), {
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "model": backend.model, "model_digest": digest, "options": backend.options,
        "search": cfg.get("rag"), "questions": len(questions), "parts": len(index.chunks)})
    missing = ask_all(questions, folder, lambda q: answer_question(
        q, backend=backend, role="evaluator", channel="public-docs", log_query=False, index=index))
    print(f"finished: {len(questions) - missing} of {len(questions)} questions have an answer")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
