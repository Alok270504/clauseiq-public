"""Preflight checks.

Run before anything else. Each check reports PASS, WARN or FAIL with the exact
remediation command, because the failure modes here (an Ollama server that answers but
ignores schema-constrained decoding, a missing tesseract binary) otherwise surface much
later as mysteriously bad extraction quality rather than as an error.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"
_SYMBOL = {PASS: "  ok  ", WARN: " warn ", FAIL: " FAIL "}

results: list[tuple[str, str, str]] = []


def record(name: str, status: str, detail: str = "") -> None:
    results.append((name, status, detail))
    print(f"[{_SYMBOL[status]}] {name}" + (f"\n          {detail}" if detail else ""))


def check_python() -> None:
    v = sys.version_info
    if (v.major, v.minor) == (3, 11):
        record("Python 3.11", PASS, f"{sys.version.split()[0]} at {sys.executable}")
    else:
        record(
            "Python 3.11", WARN,
            f"running {v.major}.{v.minor}; project targets 3.11. "
            "Recreate with: uv venv --python 3.11 .venv",
        )


def check_config() -> None:
    try:
        from clauseiq.config import load_config

        cfg = load_config()
        record(
            "config.yaml", PASS,
            f"backend={cfg.get('llm.backend')} model={cfg.get('llm.model')} "
            f"threshold={cfg.get('scoring.review_threshold')}",
        )
    except Exception as exc:
        record("config.yaml", FAIL, f"{type(exc).__name__}: {exc}")


def check_tesseract() -> None:
    binary = shutil.which("tesseract")
    if not binary:
        record(
            "tesseract (OCR)", FAIL,
            "not found. Install with: brew install tesseract\n"
            "          Without it, scanned image-only PDFs cannot be read at all.",
        )
        return
    try:
        out = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=20
        ).stdout.splitlines()[0]
        record("tesseract (OCR)", PASS, f"{out} at {binary}")
    except Exception as exc:
        record("tesseract (OCR)", WARN, f"found at {binary} but {type(exc).__name__}: {exc}")


def check_ollama() -> None:
    """Verify the server answers, the model exists, and schema decoding is honoured."""
    try:
        from clauseiq.config import load_config

        cfg = load_config()
    except Exception:
        record("Ollama", FAIL, "config could not be loaded, skipping")
        return

    backend = str(cfg.get("llm.backend"))
    if backend != "ollama":
        record("Ollama", WARN, f"llm.backend is {backend!r}; Ollama checks skipped")
        return

    model = str(cfg.get("llm.model"))
    try:
        import ollama

        client = ollama.Client()
        tags = client.list()
        available = [m.get("model") or m.get("name") for m in tags.get("models", [])]
        available = [a for a in available if a]
    except Exception as exc:
        record(
            "Ollama server", FAIL,
            f"cannot reach the server ({type(exc).__name__}: {exc}).\n"
            "          Start it with: ollama serve",
        )
        return

    record("Ollama server", PASS, f"{len(available)} model(s) installed")

    if model in available or any(a.split(":")[0] == model.split(":")[0] for a in available):
        record(f"Ollama model {model}", PASS)
    else:
        record(
            f"Ollama model {model}", FAIL,
            f"not installed. Pull it with: ollama pull {model}\n"
            f"          Installed: {', '.join(sorted(available)) or 'none'}",
        )
        return

    # The check that matters: does constrained decoding actually bind the output?
    try:
        schema = {
            "type": "object",
            "properties": {"answer": {"type": "integer"}},
            "required": ["answer"],
        }
        resp = client.chat(
            model=model,
            messages=[{"role": "user", "content": "What is two plus two? Reply as JSON."}],
            format=schema,
            options={"temperature": 0.0, "num_predict": 64, "seed": 42},
        )
        import json

        payload = json.loads(resp["message"]["content"])
        if isinstance(payload.get("answer"), int):
            record(
                "Ollama JSON-schema decoding", PASS,
                f"schema honoured (returned {payload['answer']})",
            )
        else:
            record(
                "Ollama JSON-schema decoding", FAIL,
                f"schema not honoured; got {payload!r}. Upgrade Ollama: brew upgrade ollama",
            )
    except Exception as exc:
        record(
            "Ollama JSON-schema decoding", FAIL,
            f"{type(exc).__name__}: {exc}\n"
            "          Structured extraction requires schema support. Upgrade: brew upgrade ollama",
        )


def check_imports() -> None:
    required = [
        ("pdfplumber", "PDF text layer"), ("pymupdf", "page rasterization"),
        ("pytesseract", "OCR bridge"), ("reportlab", "synthetic PDF generation"),
        ("faker", "synthetic data"), ("chromadb", "vector store"),
        ("sentence_transformers", "embeddings"), ("rank_bm25", "lexical retrieval"),
        ("streamlit", "console"), ("pandas", "metrics"),
    ]
    missing = []
    for mod, why in required:
        try:
            __import__(mod)
        except Exception:
            missing.append(f"{mod} ({why})")
    if missing:
        record(
            "Python packages", FAIL,
            "missing: " + ", ".join(missing) + "\n          Install with: make setup",
        )
    else:
        record("Python packages", PASS, f"all {len(required)} present")


def check_memory() -> None:
    """8GB is the known constraint on the development machine; warn, do not fail."""
    try:
        total_gb = int(
            subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True)
            .stdout.strip()
        ) / (1024**3)
    except Exception:
        return
    try:
        from clauseiq.config import load_config

        model = str(load_config().get("llm.model"))
    except Exception:
        model = "?"
    if total_gb < 10:
        record(
            "Memory headroom", WARN,
            f"{total_gb:.0f}GB RAM. Model {model} plus embeddings plus Streamlit is "
            "workable but tight.\n          Set rag.rerank_enabled: false in config.yaml "
            "to free ~200MB if the console feels slow.",
        )
    else:
        record("Memory headroom", PASS, f"{total_gb:.0f}GB RAM")


def main() -> int:
    print("ClauseIQ preflight\n" + "=" * 72)
    check_python()
    check_imports()
    check_config()
    check_tesseract()
    check_ollama()
    check_memory()

    failures = [r for r in results if r[1] == FAIL]
    warnings = [r for r in results if r[1] == WARN]
    print("=" * 72)
    print(
        f"{len(results) - len(failures) - len(warnings)} passed, "
        f"{len(warnings)} warning(s), {len(failures)} failure(s)"
    )
    if failures:
        print("\nBlocking issues:")
        for name, _, detail in failures:
            print(f"  - {name}: {detail.splitlines()[0] if detail else ''}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
