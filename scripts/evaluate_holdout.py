"""Score the v1.1 holdout runs, and write EVAL_RESULTS_V1.1.md and the README's v1.1 section.

Old and new are compared only with each other, on the same documents. The holdout has a
different mix of documents from the original corpus, so none of this can be set beside the
scores in EVAL_RESULTS.md.

This file was committed together with the holdout, before the model was first asked about any
of it, so the way it is scored could not be chosen after seeing the answers. Every number it
writes comes from ``data/holdout``. Field scoring is the same code the original results use.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from clauseiq.config import load_config  # noqa: E402
from clauseiq.evaluation.matching import values_match  # noqa: E402
from clauseiq.evaluation.metrics import field_metrics  # noqa: E402
from clauseiq.schemas import spec  # noqa: E402

VERSIONS = ("old", "new")
UNCOVERED_WORDING = "wording the rule does not cover"
UNCOVERED_LAYOUT = "SURNAME, GIVEN on one line"
README_START, README_END = "<!-- V1.1_START -->", "<!-- V1.1_END -->"


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def compare(artifact: dict, label: dict) -> dict[str, dict[str, Any]]:
    """Every field of one document: what was stored, what is right, and whether they match."""
    stored = {f["name"]: f for f in artifact["fields"]} \
        if artifact["doc_type"] == label["doc_type"] else {}
    out = {}
    for f in spec(label["doc_type"]).fields:
        got, want = (stored.get(f.name) or {}).get("value"), label["fields"][f.name]
        right = bool(stored) and values_match(f.kind, got, want).matched
        out[f.name] = {"got": got, "want": want, "right": right,
                       "rule": (stored.get(f.name) or {}).get("changed_by_rule"),
                       "model_value": (stored.get(f.name) or {}).get("model_value")}
    return out


def cause(name: str, field: dict[str, Any], label: dict) -> str:
    """Why a field is wrong, in the terms the two rules are about."""
    info = label["holdout"]
    blank = info["empty_fields"].get(name)
    if blank and field["got"]:
        covered = blank["wording"] != UNCOVERED_WORDING
        return f"empty field read as a value, {'covered' if covered else 'uncovered'} wording"
    if (info["passport_layout"] and name == "full_name" and field["got"]
            and sorted(field["got"].casefold().replace(",", " ").split())
            == sorted(field["want"].casefold().split())):
        covered = info["passport_layout"] != UNCOVERED_LAYOUT
        return f"passport name in the wrong order, {'covered' if covered else 'uncovered'} layout"
    return "another mistake"


def score(runs: dict[str, dict[str, dict]], labels: dict[str, dict]) -> dict[str, Any]:
    fields = {v: {d: compare(runs[v][d], labels[d]) for d in labels} for v in VERSIONS}
    auto = {v: [d for d in labels if not runs[v][d]["requires_review"]] for v in VERSIONS}

    def wrong(version: str, doc_id: str) -> list[str]:
        return [n for n, f in fields[version][doc_id].items() if not f["right"]]

    out: dict[str, Any] = {}
    for v in VERSIONS:
        bad = [d for d in auto[v] if wrong(v, d)]
        causes: dict[str, int] = {}
        for d in bad:
            for c in {cause(n, fields[v][d][n], labels[d]) for n in wrong(v, d)}:
                causes[c] = causes.get(c, 0) + 1
        out[v] = {
            "fields": field_metrics(list(runs[v].values()), labels)["overall"],
            "documents": len(labels), "auto_approved": len(auto[v]),
            "auto_approved_with_wrong_field": len(bad), "doc_ids": bad,
            "documents_by_cause": dict(sorted(causes.items())),
        }

    def table(rows: dict[str, list[tuple[str, str]]]) -> list[dict[str, Any]]:
        """For each row, a list of fields given as (document, field)."""
        return [{
            "row": row, "fields": len(items),
            **{f"{v}_right": sum(fields[v][d][n]["right"] for d, n in items) for v in VERSIONS},
            **{f"{v}_auto_approved_wrong": sum(
                not fields[v][d][n]["right"] and d in auto[v] for d, n in items)
               for v in VERSIONS},
        } for row, items in rows.items()]

    wording: dict[str, list[tuple[str, str]]] = {}
    layout: dict[str, list[tuple[str, str]]] = {}
    for d, label in labels.items():
        for n, blank in label["holdout"]["empty_fields"].items():
            if not blank["from_defect"]:
                wording.setdefault(blank["wording"], []).append((d, n))
        if label["holdout"]["passport_layout"]:
            layout.setdefault(label["holdout"]["passport_layout"], []).append((d, "full_name"))

    def split(rows: dict[str, list[tuple[str, str]]], outside: str) -> dict[str, Any]:
        inside = [x for row, items in rows.items() if row != outside for x in items]
        parts = table({"covered by the rule": inside, "not covered": rows.get(outside, []),
                       "all": inside + rows.get(outside, [])})
        return {"rows": table({k: rows[k] for k in sorted(rows, key=lambda k: (k == outside, k))}),
                "totals": parts}

    out["empty_fields"] = split(wording, UNCOVERED_WORDING)
    out["passport_names"] = split(layout, UNCOVERED_LAYOUT)

    out["changed_by_rule"] = [
        {"doc_id": d, "field": n, "rule": f["rule"], "model_value": f["model_value"],
         "stored": f["got"], "right_before": fields["old"][d][n]["right"], "right_now": f["right"]}
        for d in labels for n, f in fields["new"][d].items() if f["rule"]]
    out["new_errors"] = {
        "fields": [
            {"doc_id": d, "field": n, "old": fields["old"][d][n]["got"], "new": f["got"],
             "right_value": f["want"], "rule": f["rule"]}
            for d in labels for n, f in fields["new"][d].items()
            if fields["old"][d][n]["right"] and not f["right"]],
        # The fix can also do harm by letting a document through that a person used to see.
        "documents_no_longer_reviewed_with_a_wrong_field": [
            d for d in auto["new"] if d not in auto["old"] and wrong("new", d)],
    }
    out["routed_differently"] = [
        {"doc_id": d, "old": "auto-approved" if d in auto["old"] else "review",
         "new": "auto-approved" if d in auto["new"] else "review",
         "old_reasons": runs["old"][d]["review_reasons"],
         "new_reasons": runs["new"][d]["review_reasons"], "wrong_fields_now": wrong("new", d)}
        for d in labels if (d in auto["old"]) != (d in auto["new"])]
    out["still_wrong_in_auto_approved"] = [
        {"doc_id": d, "field": n, "stored": fields["new"][d][n]["got"],
         "right_value": fields["new"][d][n]["want"],
         "cause": cause(n, fields["new"][d][n], labels[d])}
        for d in auto["new"] for n in wrong("new", d)]
    return out


# ---------------------------------------------------------------------------
# Writing it up
# ---------------------------------------------------------------------------

def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def cell(value: Any) -> str:
    return "(blank)" if value is None else str(value).replace("|", "\\|")


def n_errors(m: dict[str, Any]) -> int:
    e = m["new_errors"]
    return len(e["fields"]) + len(e["documents_no_longer_reviewed_with_a_wrong_field"])


def headline(m: dict[str, Any]) -> list[str]:
    old, new = m["old"], m["new"]
    counts = [
        "{true_positive} right, {wrong_value} wrong, {false_positive} invented, "
        "{false_negative} missed".format(**v["fields"]) for v in (old, new)]
    return [
        "| | Old version | New version |", "|---|---|---|",
        f"| Auto-approved documents | {old['auto_approved']} of {old['documents']} | "
        f"{new['auto_approved']} of {new['documents']} |",
        f"| **Auto-approved documents with a wrong field** | "
        f"**{old['auto_approved_with_wrong_field']} of {old['auto_approved']}** | "
        f"**{new['auto_approved_with_wrong_field']} of {new['auto_approved']}** |",
        f"| Field F1 | {pct(old['fields']['f1'])} | {pct(new['fields']['f1'])} |",
        f"| Fields with a value | {counts[0]} | {counts[1]} |",
        f"| New errors caused by the fix | | {n_errors(m)} |",
    ]


def breakdown(title: str, what: str, part: dict[str, Any]) -> list[str]:
    out = [f"| {title} | Fields | {what}, old | {what}, new | "
           "Wrong and auto-approved, old | Wrong and auto-approved, new |",
           "|---|---|---|---|---|---|"]
    for rows, bold in ((part["rows"], ""), (part["totals"], "**")):
        for r in rows:
            cells = [r["row"], r["fields"], r["old_right"], r["new_right"],
                     r["old_auto_approved_wrong"], r["new_auto_approved_wrong"]]
            out.append("| " + " | ".join(f"{bold}{c}{bold}" for c in cells) + " |")
    return out


def render(m: dict[str, Any]) -> str:
    run, check = m["run"], m["model_check"]
    lines = [
        "# Results v1.1: two correction rules, tested on new documents", "",
        "Written by `scripts/evaluate_holdout.py` from the runs saved in `data/holdout`. The "
        "original results in [EVAL_RESULTS.md](EVAL_RESULTS.md) are unchanged.", "",
        "**The test set is synthetic.** It is 70 new documents made by "
        "`scripts/generate_holdout.py`, by the same author as the rules.", "",
        "**Do not compare these scores with the ones in EVAL_RESULTS.md.** The mix of documents "
        "is different. Old and new are compared here on the same documents and the same model "
        "answers, and that is the only comparison this file supports.", "",
        "## Result", "", *headline(m), "",
        "\"Invented\" is a value stored for a field the document leaves empty. This table is for "
        "all 70 documents, including the wording and the passport layout the rules do not cover.",
        "",
        "## Empty fields, by what is printed in them", "",
        *breakdown("Printed", "Stored as blank", m["empty_fields"]), "",
        "Fields left empty by an injected defect are not in this table. About one in five of the "
        "others uses wording the rule does not cover. That share was chosen, and the headline "
        "depends on it.", "",
        "## Passport names, by layout", "",
        *breakdown("Printed as", "Name right", m["passport_names"]), "",
        "## New errors caused by the fix", "",
    ]
    errors = m["new_errors"]
    if not n_errors(m):
        lines += ["None. No field that was right in the old version is wrong in the new one, and "
                  "no document with a wrong field was let through that used to be reviewed.", ""]
    if errors["fields"]:
        lines += ["Right in the old version and wrong in the new one:", "",
                  "| Document | Field | Old | New | Right value |", "|---|---|---|---|---|"]
        lines += [f"| `{e['doc_id']}` | `{e['field']}` | {cell(e['old'])} | {cell(e['new'])} | "
                  f"{cell(e['right_value'])} |" for e in errors["fields"]] + [""]
    if errors["documents_no_longer_reviewed_with_a_wrong_field"]:
        lines += ["Reviewed by a person in the old version, and auto-approved with a wrong field "
                  "in the new one: " + ", ".join(
                      f"`{d}`" for d in errors["documents_no_longer_reviewed_with_a_wrong_field"])
                  + ".", ""]
    if m["routed_differently"]:
        lines += ["Documents routed differently:", "",
                  "| Document | Old | New | Reasons for review, old | Reasons for review, new | "
                  "Wrong fields now |", "|---|---|---|---|---|---|"]
        lines += [f"| `{r['doc_id']}` | {r['old']} | {r['new']} | "
                  f"{cell('; '.join(r['old_reasons']) or 'none')} | "
                  f"{cell('; '.join(r['new_reasons']) or 'none')} | "
                  f"{', '.join(r['wrong_fields_now']) or 'none'} |"
                  for r in m["routed_differently"]] + [""]
    else:
        lines += ["Every document was routed the same way in both versions.", ""]

    lines += ["## Still wrong in documents the new version auto-approved", ""]
    if m["still_wrong_in_auto_approved"]:
        lines += ["| Document | Field | Stored | Right value | Cause |", "|---|---|---|---|---|"]
        lines += [f"| `{e['doc_id']}` | `{e['field']}` | {cell(e['stored'])} | "
                  f"{cell(e['right_value'])} | {e['cause']} |"
                  for e in m["still_wrong_in_auto_approved"]] + [""]
    else:
        lines += ["Nothing.", ""]

    changed = m["changed_by_rule"]
    lines += [
        f"<details><summary>All {len(changed)} fields a rule changed</summary>", "",
        "| Document | Field | Rule | Model's answer | Stored | Right before | Right now |",
        "|---|---|---|---|---|---|---|",
        *(f"| `{c['doc_id']}` | `{c['field']}` | `{c['rule']}` | {cell(c['model_value'])} | "
          f"{cell(c['stored'])} | {'yes' if c['right_before'] else 'no'} | "
          f"{'yes' if c['right_now'] else 'no'} |" for c in changed), "", "</details>", "",
        "## Is it the same model as in the original run?", "",
    ]
    same = [d for d in check["documents"] if d["identical"]]
    lines += [
        f"Before the holdout, {len(check['documents'])} original documents were sent to the model "
        f"again, and {len(same)} came back exactly as they did in the original run.", "",
        "| Original document | Answer | Values that differ |", "|---|---|---|",
        *(f"| `{d['doc_id']}` | {'identical' if d['identical'] else 'different'} | "
          + ("; ".join(f"`{v['field']}`: {cell(v['original'])} then, {cell(v['now'])} now"
                       for v in d["values_that_differ"]) or "none") + " |"
          for d in check["documents"]), "",
        *check.get("notes", []), "",
        "## How it was run", "",
        f"- **Old version:** commit `{run['old_version']}`. **New version:** commit "
        f"`{run['new_version']}`, committed before the holdout was generated and not changed since.",
        "- The holdout, its labels, and the scripts that run and score it were committed before "
        "the model was first asked about it.",
        f"- Each version was run once, from a clean checkout of its own commit. The model was "
        f"called {run['model_calls']} times for the holdout, by the old version. The new version "
        "used the same saved answers.",
        f"- Model `{run['model']}` (digest `{check['digest'][:12]}`, Ollama "
        f"{check['ollama_version']}), prompt `{run['prompt_version']}`, OCR `{run['ocr_engine']}`, "
        f"temperature {run['temperature']}, seed {run['seed']}.",
        f"- The model took {run['model_minutes']:.0f} minutes in all, {run['model_mean_s']:.0f} "
        "seconds per document on average.", "",
        "## Limits", "",
        "- **Synthetic, and by the same author as the rules.** The wording and name formats are "
        "ones the author thought of. Documents from somebody else would be a stronger test.",
        "- **The page layouts are the original ones.** Only the names, values, wording and "
        "passport name rows are new.",
        "- **The numbers are small.** One document more or less moves these percentages a lot.",
        "- **Given names first is a convention.** Some families, for example many Telugu ones, "
        "put the family name first in everyday use. The rule would reorder those too.", "",
    ]
    return "\n".join(lines)


def fill_readme(m: dict[str, Any]) -> bool:
    """Write the headline into README.md between its markers, so it cannot drift from the run."""
    path = REPO_ROOT / "README.md"
    text = path.read_text()
    if README_START not in text or README_END not in text:
        return False
    e, p = m["empty_fields"]["totals"], m["passport_names"]["totals"]
    block = [
        README_START, "", *headline(m), "",
        f"Of the {e[2]['fields']} empty fields, {e[2]['old_right']} were stored as blank by the "
        f"old version and {e[2]['new_right']} by the new one: {e[0]['new_right']} of "
        f"{e[0]['fields']} with wording the rule covers, and {e[1]['new_right']} of "
        f"{e[1]['fields']} with wording it does not. Of the {p[2]['fields']} passport names, "
        f"{p[2]['old_right']} were right before and {p[2]['new_right']} after: "
        f"{p[0]['new_right']} of {p[0]['fields']} in layouts the rule covers, and "
        f"{p[1]['new_right']} of {p[1]['fields']} in the one it does not.", "", README_END,
    ]
    start, end = text.index(README_START), text.index(README_END) + len(README_END)
    path.write_text(text[:start] + "\n".join(block) + text[end:])
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Score the v1.1 holdout runs.")
    ap.add_argument("--folder", type=Path, help="default: holdout.folder in config.yaml")
    ap.add_argument("--out", type=Path, help="default: EVAL_RESULTS_V1.1.md and README.md")
    args = ap.parse_args()
    cfg = load_config()
    folder = args.folder or REPO_ROOT / str(cfg.get("holdout.folder"))

    def load(name: str) -> dict[str, dict]:
        rows = [json.loads(p.read_text()) for p in sorted((folder / name).glob("*.json"))
                if not p.name.startswith("_")]
        return {r["doc_id"]: r for r in rows}

    labels, runs = load("labels"), {v: load(v) for v in VERSIONS}
    for v in VERSIONS:
        if missing := sorted(set(labels) - set(runs[v])):
            print(f"the {v} version has not finished: {len(missing)} missing, {missing[:3]}")
            return 1

    m = score(runs, labels)
    log = [json.loads(line) for line in (folder / "runs.jsonl").read_text().splitlines()]
    seconds = [a["model_latency_s"] for a in runs["old"].values()]
    first = next(iter(runs["old"].values()))
    m["model_check"] = json.loads((folder / "model_check.json").read_text())
    m["run"] = {
        "documents": len(labels),
        **{f"{v}_version": "+".join(sorted({a["git_sha"] for a in runs[v].values()}))
           for v in VERSIONS},
        "model": first["model"], "prompt_version": first["prompt_version"],
        "ocr_engine": ", ".join(sorted({p["ocr_engine"] for a in runs["old"].values()
                                        for p in a["pages"] if p["ocr_engine"]})),
        "temperature": cfg.get("llm.temperature"), "seed": cfg.get("llm.seed"),
        "model_calls": sum(r["model_calls"] for r in log),
        "model_minutes": sum(seconds) / 60, "model_mean_s": sum(seconds) / len(seconds),
        "finished": max(r["finished"] for r in log),
    }
    (folder / "metrics.json").write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n")
    target = args.out or REPO_ROOT / "EVAL_RESULTS_V1.1.md"
    target.write_text(render(m))
    print("\n".join(headline(m)))
    print(f"\nwrote {target.name} and {folder.name}/metrics.json")
    if not args.out:
        print("updated README.md" if fill_readme(m) else "README.md has no v1.1 markers")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
