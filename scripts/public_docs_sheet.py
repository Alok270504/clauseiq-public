"""Build the sheet for marking the answers to the public-document questions.

    python scripts/public_docs_sheet.py

Reads the saved answers and the suggested marks, and changes neither. ``marks.json`` holds one
entry per question: ``mark`` (correct, wrong or refused), ``doubtful`` and ``why``. The sheet is
for the project owner, who decides every final mark. Written before the run, so that how things
are counted was not chosen after seeing them.
"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from run_public_docs import read_rows  # noqa: E402

from clauseiq.config import load_config  # noqa: E402

LANGUAGES = ("English", "Hindi", "Telugu")
esc = html.escape


def outcome(question: dict[str, Any], mark: str) -> str:
    """The one box a question lands in."""
    if question["answerable"]:
        return {"correct": "correct answer", "wrong": "wrong answer",
                "refused": "refused, but the answer is there"}[mark]
    return "correct refusal" if mark == "refused" else "answered, but there is no answer"


def tally(questions: list[dict[str, Any]], answers: dict[int, dict[str, Any]],
          marks: dict[str, dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Counts for each language and for all, by outcome, search and citation."""
    out = {}
    for name in (*LANGUAGES, "All"):
        chosen = [q for q in questions if name in ("All", q["language"])]
        with_answer = [q for q in chosen if q["answerable"]]
        given = [q for q in with_answer if marks[str(q["id"])]["mark"] != "refused"]
        boxes = [outcome(q, marks[str(q["id"])]["mark"]) for q in chosen]
        out[name] = {
            "questions": len(chosen), "answerable": len(with_answer),
            **{box: boxes.count(box) for box in (
                "correct answer", "wrong answer", "refused, but the answer is there",
                "correct refusal", "answered, but there is no answer")},
            "right page found": sum(bool(answers[q["id"]]["right_page_found"])
                                    for q in with_answer),
            "answered": len(given),
            "citation correct": sum(bool(answers[q["id"]]["citation_correct"]) for q in given),
            "refused by the threshold": sum(answers[q["id"]]["refused_by"] == "evidence threshold"
                                            for q in chosen),
        }
    return out


def needs_a_look(question: dict[str, Any], mark: dict[str, Any]) -> bool:
    return mark["doubtful"] or outcome(question, mark["mark"]) not in (
        "correct answer", "correct refusal")


def card(q: dict[str, Any], a: dict[str, Any], m: dict[str, Any], quote: str) -> str:
    look, box = needs_a_look(q, m), outcome(q, m["mark"])
    page = lambda d, n: f"<a href='../pdf/{esc(d)}.pdf#page={n}' target='_blank'>{esc(d)}, page {n}</a>"  # noqa: E731,E501
    if q["answerable"]:
        expected = (f"<p>{esc(q['expected_answer'])}</p><p class='s'>Must include: "
                    f"{esc('; '.join(q['must_include']))}</p><p class='s'>{page(q['document'], q['page'])}"
                    f"</p><p class='q'>{esc(quote)}</p>")
        if q.get("marking_note"):
            expected += f"<p class='s'>{esc(q['marking_note'])}</p>"
        found = "yes" if a["right_page_found"] else "NO"
        cited = "yes" if a["citation_correct"] else ("no citation" if not a["citations"] else "NO")
    else:
        expected = f"<p>A refusal. {esc(q['why_not'])}</p>"
        found = cited = "does not apply"
    cites = "; ".join(f"{esc(c['document'])} p{c['page']}"
                      + ("" if c["in_excerpts"] else " (never shown to the model)")
                      + (" (accepted)" if c["accepted"] else "") for c in a["citations"]) or "none"
    excerpts = "".join(
        f"<li>{page(x['document'], x['page'])}{' <b>accepted page</b>' if x['accepted_page'] else ''}"
        f" <span class='s'>similarity {x['similarity']}</span><pre>{esc(x['text'])}</pre></li>"
        for x in a["excerpts"])
    refused = f"<p class='s'>Refused by the {esc(a['refused_by'])}.</p>" if a["refused"] else ""
    radios = "".join(
        f"<label><input type='radio' name='m{q['id']}' value='{v}' data-s='{int(v == m['mark'])}'> "
        f"{v}</label>" for v in ("correct", "wrong", "refused"))
    return (
        f"<article data-id='{q['id']}' data-mark='{m['mark']}'><header><b>Q{q['id']}</b>"
        f"<span class='t'>{q['language']}</span><span class='t {'bad' if look else 'good'}'>"
        f"{esc(box)}</span>{'<span class=t>doubtful</span>' if m['doubtful'] else ''}</header>"
        f"<h3>{esc(q['question'])}</h3>"
        + (f"<p class='s'>Meaning: {esc(q['meaning'])}</p>" if q.get("meaning") else "")
        + f"<div class='two'><section><h4>Expected</h4>{expected}</section><section>"
        f"<h4>Actual answer</h4><p class='a'>{esc(a['answer'])}</p>{refused}</section></div>"
        f"<p class='s'>Right page found by the search: <b>{found}</b>. Citation correct: "
        f"<b>{cited}</b>. Cited: {cites}.</p><p><b>Suggested mark: {m['mark']}.</b> {esc(m['why'])}"
        f"</p><details><summary>Excerpts the search gave the model</summary><ol>{excerpts}</ol>"
        f"</details><div class='m'>Your mark: {radios}<input class='n' type='text' "
        f"aria-label='Note for question {q['id']}' placeholder='Note'></div></article>")


STYLE = """body{font:16px/1.5 system-ui,sans-serif;color:#1c2024;background:#f6f7f9;margin:0;
padding:0 1rem 6rem}main{max-width:1000px;margin:0 auto}h1{font-size:1.6rem;margin-top:2rem}
h2{font-size:1.2rem;margin-top:2.2rem}h3{font-size:1.08rem;margin:.5rem 0 .2rem}h4{margin:.3rem 0;
font-size:.85rem;color:#5b6470}a{color:#0b57a4}article,.box{background:#fff;border:1px solid #d9dee4;
border-radius:8px;padding:1rem 1.2rem;margin:0 0 .9rem;overflow-wrap:anywhere}header{display:flex;
gap:.5rem;align-items:center;flex-wrap:wrap}.t{font-size:.78rem;border:1px solid #d9dee4;
border-radius:4px;padding:0 .45rem}.bad{background:#fde8e4;border-color:#e9b7ac}.good{background:
#e7f4ea;border-color:#b4d8bd}.two{display:grid;grid-template-columns:1fr 1fr;gap:1.2rem}.s{color:
#5b6470;font-size:.9rem;margin:.3rem 0}.q{background:#f1f4f7;padding:.4rem .6rem;font-size:.92rem}
.a{white-space:pre-wrap}pre{white-space:pre-wrap;font:inherit;font-size:.86rem;background:#f1f4f7;
padding:.5rem;margin:.3rem 0}.m{display:flex;gap:1rem;flex-wrap:wrap;align-items:center;border-top:
1px solid #d9dee4;padding-top:.7rem}.n{flex:1;min-width:10rem;font:inherit;padding:.3rem .5rem;
border:1px solid #c4ccd4;border-radius:4px}.w{overflow-x:auto}table{border-collapse:collapse;
width:100%}td,th{border-bottom:1px solid #d9dee4;padding:.35rem .6rem;text-align:left}footer{
position:fixed;inset:auto 0 0 0;background:#fff;border-top:1px solid #d9dee4;padding:.7rem 1rem;
display:flex;gap:1rem;justify-content:center;align-items:center}button{font:inherit;padding:.45rem
1rem;border:0;border-radius:6px;background:#0b57a4;color:#fff}textarea{width:100%;height:10rem;
font:inherit}@media(max-width:640px){.two{grid-template-columns:1fr}}"""

SCRIPT = """const K='clauseiq-marks',A=[...document.querySelectorAll('article')];let s={};
try{s=JSON.parse(localStorage.getItem(K))||{}}catch(e){}
const show=()=>{const v=Object.values(s);document.getElementById('c').textContent=
v.filter(x=>x.m).length+' of '+A.length+' decided'};
const save=()=>{try{localStorage.setItem(K,JSON.stringify(s))}catch(e){}show()};
A.forEach(a=>{const i=a.dataset.id,n=a.querySelector('.n');s[i]=s[i]||{};
a.querySelectorAll('[type=radio]').forEach(r=>{r.checked=s[i].m===r.value;
r.onchange=()=>{s[i].m=r.value;save()}});n.value=s[i].t||'';n.oninput=()=>{s[i].t=n.value;save()}});
show();document.getElementById('rest').onclick=()=>{A.forEach(a=>{const i=a.dataset.id;
if(!s[i].m){s[i].m=a.dataset.mark;a.querySelector('[value='+s[i].m+']').checked=true}});save()};
document.getElementById('get').onclick=()=>{const o=document.getElementById('out'),
t=o.querySelector('textarea'),ids=A.map(a=>a.dataset.id).sort((x,y)=>x-y),
g=i=>A.find(a=>a.dataset.id===i).dataset.mark,same=ids.filter(i=>s[i].m===g(i)),
diff=ids.filter(i=>s[i].m&&s[i].m!==g(i)),none=ids.filter(i=>!s[i].m),nt=ids.filter(i=>s[i].t);
t.value='Agree with the suggested mark: '+(same.join(', ')||'none')+'\\nChanged: '+
(diff.map(i=>'Q'+i+' to '+s[i].m).join(', ')||'none')+'\\nNot decided: '+(none.join(', ')||'none')+
'\\nNotes: '+(nt.map(i=>'Q'+i+': '+s[i].t).join(' | ')||'none');o.hidden=false;o.scrollIntoView();
t.select()};"""


def build(questions: list[dict[str, Any]], rows: list[dict[str, Any]],
          marks: dict[str, dict[str, Any]], quotes: dict[int, str]) -> str:
    answers = {r["id"]: r for r in rows}
    counts = tally(questions, answers, marks)
    names = list(counts["All"])
    head = "".join(f"<th>{n}</th>" for n in counts)
    body = "".join("<tr><td>" + n[0].upper() + n[1:] + "</td>"
                   + "".join(f"<td>{counts[g][n]}</td>" for g in counts) + "</tr>" for n in names)
    parts = [f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport"
content="width=device-width,initial-scale=1"><title>Mark the 40 answers</title><style>{STYLE}</style>
<main><h1>Mark the answers</h1><div class="box"><p>The marks are suggestions by an AI. You decide each
one. Nothing has been published.</p><div class="w"><table><tr><th>With the suggested marks</th>{head}
</tr>{body}</table></div><p class="s">"Right page found" counts questions that have an answer.
"Citation correct" counts those the model answered. Hindi and Telugu have 3 questions each, too few
for percentages.</p></div>"""]
    look = [q for q in questions if needs_a_look(q, marks[str(q["id"])])]
    rest = [q for q in questions if q not in look]
    for title, some in (("Wrong or doubtful", look), ("The rest", rest)):
        parts.append(f"<h2>{title} ({len(some)})</h2>")
        for language in LANGUAGES:
            chosen = [q for q in some if q["language"] == language]
            if chosen:
                parts.append(f"<h3>{language} ({len(chosen)})</h3>")
            parts += [card(q, answers[q["id"]], marks[str(q["id"])], quotes.get(q["id"], ""))
                      for q in chosen]
    parts.append(f"""<div id="out" class="box" hidden><h2>Your marks</h2><p>Copy this and paste it
back.</p><textarea readonly aria-label="Your marks"></textarea></div></main><footer><span id="c">
</span><button id="rest" type="button">Accept the suggestion for the rest</button><button id="get"
type="button">Collect my marks</button></footer><script>{SCRIPT}</script></html>""")
    return "".join(parts)


def main() -> int:
    cfg = load_config()
    folder = cfg.path_for("public_docs_run")
    questions = json.loads(cfg.path_for("public_docs_questions").read_text(encoding="utf-8"))
    marks = json.loads((folder / "marks.json").read_text(encoding="utf-8"))
    kept = folder.parent / "check" / "questions-final.json"
    quotes = {q["id"]: q.get("quote", "") for q in json.loads(kept.read_text(encoding="utf-8"))}
    rows = read_rows(folder / "answers.jsonl")
    out = folder / "marking-sheet.html"
    out.write_text(build(questions["questions"], rows, marks, quotes), encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
