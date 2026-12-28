"""Run one version of the pipeline over the v1.1 holdout set, or check the model first.

    git worktree add --detach <folder> <commit>        # one checkout for each version
    python scripts/run_holdout.py check-model <old checkout>
    python scripts/run_holdout.py old <old checkout>
    python scripts/run_holdout.py new <new checkout>
    python scripts/evaluate_holdout.py

**Each version runs from its own commit**, given in ``config.yaml``, so what is compared is two
commits and not a switch inside one of them. This script only points them at the holdout
folders, in memory.

**The model is asked once per document**, by the old version. The rules act after the model has
answered and the prompt is the same in both versions, so the new one reads the answers the old
one saved. It has no way to reach the model, so a missing answer is an error and not a new call.

**Nothing is run twice.** Every answer and result is saved as soon as it exists, and a finished
document is skipped, so a run that is interrupted carries on. A document that got no answer,
because the model timed out or was stopped, is not counted as finished and is asked again.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
HOLDOUT: dict[str, Any] = yaml.safe_load((REPO_ROOT / "config.yaml").read_text())["holdout"]


def git(folder: Path, *command: str) -> str:
    return subprocess.run(
        ["git", "-C", str(folder), *command], capture_output=True, text=True, check=True
    ).stdout.strip()


def load_version(checkout: Path, version: str, paths: dict[str, Path]):
    """Import the pipeline from ``checkout``, with its data folders pointed at ``paths``."""
    wanted = str(HOLDOUT[f"{version}_version"])
    found, changes = git(checkout, "rev-parse", "HEAD"), git(checkout, "status", "--porcelain")
    if not found.startswith(wanted) or changes:
        raise SystemExit(f"{checkout} must be a clean checkout of {wanted}, not {found[:7]}"
                         + (" with changes" if changes else ""))
    sys.path.insert(0, str(checkout / "src"))
    from clauseiq.config import load_config, load_dotenv_if_present
    from clauseiq.extract import extract_document
    from clauseiq.extract.backends import get_backend

    load_dotenv_if_present()
    load_config().data["paths"].update(
        {name: str(REPO_ROOT / path) for name, path in paths.items()})
    return extract_document, get_backend("ollama")


def save(path: Path, data: Any) -> None:
    """Write in one step, so that a run stopped halfway leaves no partial file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    partial.replace(path)


def run(version: str, checkout: Path, folder: Path, shard: str) -> int:
    if version == "new":
        os.environ["OLLAMA_HOST"] = "127.0.0.1:9"       # nothing listens there
    answers = folder / "answers"
    extract_document, backend = load_version(
        checkout, version, {"cache": answers, "pages": folder / "pages"})
    part, parts = map(int, shard.split("/"))
    labels = [json.loads(p.read_text()) for p in sorted((folder / "labels").glob("[!_]*.json"))]
    labels = labels[part::parts]
    unanswered = 0
    for i, label in enumerate(labels, start=1):
        doc_id, target = label["doc_id"], folder / version / f"{label['doc_id']}.json"
        if target.exists():
            continue
        asked, saved = backend.cache.misses, len(list(answers.rglob("*.json")))
        started = time.perf_counter()
        doc = extract_document(
            folder / "raw" / f"{doc_id}.pdf", doc_id=doc_id, backend=backend,
            reference_name=label["reference_name"],
        )
        asked = backend.cache.misses - asked
        # Every answer is saved, so fewer new files than questions means one got no answer.
        # (Only the old version asks, and it runs as a single process.)
        if asked and (version == "new" or len(list(answers.rglob("*.json"))) - saved < asked):
            unanswered += 1
            print(f"[{i}/{len(labels)}] {doc_id}: NO ANSWER {doc.errors}", flush=True)
            continue
        save(target, doc.as_dict())
        with (folder / "runs.jsonl").open("a") as log:
            log.write(json.dumps({
                "version": version, "doc_id": doc_id, "commit": doc.git_sha,
                "model_calls": asked, "seconds": round(time.perf_counter() - started, 1),
                "finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }) + "\n")
        print(f"[{i}/{len(labels)}] {doc_id}: done, {asked} model call(s), "
              f"{time.perf_counter() - started:.0f}s", flush=True)
    print(f"{version}: {len(labels) - unanswered} of {len(labels)} finished", flush=True)
    return 1 if unanswered else 0


def check_model(checkout: Path, folder: Path) -> int:
    """Ask the model again about a few original documents, and compare with the saved answers.

    The original run did not record which build of the model it used, so this is the only
    direct evidence that today's model behaves like the one behind the published results.
    """
    extract_document, backend = load_version(checkout, "old", {})
    rows = []
    for doc_id in HOLDOUT["model_check_documents"]:
        # Away from the saved answers, so that the model really is asked.
        backend.cache.root = saved = REPO_ROOT / folder / "model_check" / doc_id
        doc = extract_document(
            Path("data/raw") / f"{doc_id}.pdf", doc_id=doc_id, backend=backend, save_images=False)
        answer = next(saved.rglob("*.json"), None)
        if answer is None:
            print(f"{doc_id}: NO ANSWER {doc.errors}", flush=True)
            return 1
        # The file name is a hash of the prompt and settings, so the same name means the same
        # question was asked.
        original = REPO_ROOT / "data/cache" / answer.relative_to(saved)
        now, then = json.loads(answer.read_text()), json.loads(original.read_text())
        rows.append({
            "doc_id": doc_id,
            "identical": now["parsed"] == then["parsed"],
            "values_that_differ": [
                {"field": name, "original": then["parsed"][name]["value"], "now": f["value"]}
                for name, f in now["parsed"].items() if f["value"] != then["parsed"][name]["value"]
            ],
            "seconds": round(now["latency_s"], 1), "seconds_originally": round(then["latency_s"], 1),
        })
        print(json.dumps(rows[-1]), flush=True)
    host = "http://127.0.0.1:11434/api/"
    with urllib.request.urlopen(host + "version") as r:
        ollama_version = json.load(r)["version"]
    with urllib.request.urlopen(host + "tags") as r:
        [model] = [m for m in json.load(r)["models"] if m["name"] == backend.model]
    save(folder / "model_check.json", {
        "model": model["name"], "digest": model["digest"], "ollama_version": ollama_version,
        "documents": rows,
    })
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Run one version over the v1.1 holdout set.")
    ap.add_argument("what", choices=("check-model", "old", "new"))
    ap.add_argument("checkout", type=Path, help="a clean checkout of that version")
    ap.add_argument("--shard", default="0/1", help="only part of the documents, e.g. 0/3")
    ap.add_argument("--folder", type=Path, default=Path(HOLDOUT["folder"]))
    args = ap.parse_args()
    checkout = args.checkout.resolve()
    os.chdir(REPO_ROOT)             # so that results hold relative paths, not a user's folder
    if args.what == "check-model":
        return check_model(checkout, args.folder)
    return run(args.what, checkout, args.folder, args.shard)


if __name__ == "__main__":
    raise SystemExit(main())
