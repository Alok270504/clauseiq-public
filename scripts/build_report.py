"""Build the ClauseIQ project report as a PDF.

**The tables are read from ``data/out/metrics.json``**, section 11 from the v1.1 holdout's own
``metrics.json``, and section 8.1 from ``data/public_docs/results.json``. Some numbers in the prose are typed
into this file, so check them when a new run changes the results. The project's rule that no number may be fabricated does not stop at the repository boundary:
a PDF that gets emailed to people is exactly where a stale hand-copied figure would do the
most damage, because nobody reading it can check it against a run.

If the metrics file is
missing, the script refuses to produce a report rather than emitting one with gaps.

    make report          # -> ClauseIQ_Report.pdf
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import (
    Flowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
    TableStyle,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

# --- palette: restrained, print-safe ---
INK = colors.HexColor("#1b1f24")
MUTED = colors.HexColor("#5b6670")
RULE = colors.HexColor("#d4dae0")
ACCENT = colors.HexColor("#0f4c81")
GOOD = colors.HexColor("#1a7f37")
WARN = colors.HexColor("#9a6700")
BAD = colors.HexColor("#b42318")
BAND = colors.HexColor("#f4f6f8")

PAGE_W, PAGE_H = A4
MARGIN = 20 * mm


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

def build_styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    s: dict[str, ParagraphStyle] = {}

    s["title"] = ParagraphStyle(
        "title", parent=base["Title"], fontName="Helvetica-Bold", fontSize=30,
        leading=34, textColor=INK, alignment=TA_LEFT, spaceAfter=4,
    )
    s["subtitle"] = ParagraphStyle(
        "subtitle", parent=base["Normal"], fontName="Helvetica", fontSize=13,
        leading=18, textColor=MUTED, spaceAfter=18,
    )
    s["h1"] = ParagraphStyle(
        "h1", parent=base["Heading1"], fontName="Helvetica-Bold", fontSize=15,
        leading=19, textColor=ACCENT, spaceBefore=16, spaceAfter=7,
        keepWithNext=1,
    )
    s["h2"] = ParagraphStyle(
        "h2", parent=base["Heading2"], keepWithNext=1, fontName="Helvetica-Bold", fontSize=11,
        leading=15, textColor=INK, spaceBefore=11, spaceAfter=4,
    )
    s["body"] = ParagraphStyle(
        "body", parent=base["Normal"], fontName="Helvetica", fontSize=9.4,
        leading=13.6, textColor=INK, spaceAfter=7,
    )
    s["bullet"] = ParagraphStyle(
        "bullet", parent=s["body"], leftIndent=11, bulletIndent=2, spaceAfter=4,
    )
    s["caption"] = ParagraphStyle(
        "caption", parent=base["Normal"], fontName="Helvetica-Oblique", fontSize=8.1,
        leading=11.4, textColor=MUTED, spaceAfter=9,
    )
    s["cell"] = ParagraphStyle(
        "cell", parent=base["Normal"], fontName="Helvetica", fontSize=8.3, leading=11.2,
        textColor=INK,
    )
    s["cellb"] = ParagraphStyle(
        "cellb", parent=s["cell"], fontName="Helvetica-Bold",
    )
    s["kpi_n"] = ParagraphStyle(
        "kpi_n", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=17,
        leading=20, textColor=ACCENT, alignment=TA_CENTER,
    )
    s["kpi_l"] = ParagraphStyle(
        "kpi_l", parent=base["Normal"], fontName="Helvetica", fontSize=7.4,
        leading=9.4, textColor=MUTED, alignment=TA_CENTER,
    )
    s["callout"] = ParagraphStyle(
        "callout", parent=s["body"], fontSize=9.2, leading=13.4, leftIndent=8,
        rightIndent=8, spaceBefore=4, spaceAfter=4,
    )
    return s


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def pct(value: float | None, places: int = 1) -> str:
    return "n/a" if value is None else f"{value * 100:.{places}f}%"


def num(value: float | None, places: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{places}f}"


def display_path(path: Path) -> str:
    """Repo-relative when possible, absolute otherwise.

    ``--out`` and ``--metrics`` may legitimately point outside the repository, and
    Path.relative_to raises rather than degrading in that case.
    """
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT,
            capture_output=True, text=True, timeout=10,
        ).stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def git_author() -> str:
    try:
        return subprocess.run(
            ["git", "config", "user.name"], cwd=REPO_ROOT,
            capture_output=True, text=True, timeout=10,
        ).stdout.strip() or ""
    except Exception:
        return ""


class HRule(Flowable):
    """A thin horizontal rule."""

    def __init__(self, width: float, thickness: float = 0.6, color=RULE,
                 space_before: float = 2, space_after: float = 6) -> None:
        super().__init__()
        self.width = width
        self.thickness = thickness
        self.color = color
        self._sb = space_before
        self._sa = space_after
        self.height = thickness + space_before + space_after

    def draw(self) -> None:
        self.canv.setStrokeColor(self.color)
        self.canv.setLineWidth(self.thickness)
        self.canv.line(0, self._sa, self.width, self._sa)


class PipelineDiagram(Flowable):
    """The pipeline, drawn rather than described.

    Hand-drawn with primitives because the README's Mermaid diagram cannot be rendered
    here without adding a browser toolchain to a report generator, which would be a
    disproportionate dependency for one picture.
    """

    def __init__(self, width: float) -> None:
        super().__init__()
        self.width = width
        self.height = 112

    def _box(self, x, y, w, h, label, sub=None, fill=colors.white, border=RULE,
             bold=True, size=7.6):
        c = self.canv
        c.setFillColor(fill)
        c.setStrokeColor(border)
        c.setLineWidth(0.8)
        c.roundRect(x, y, w, h, 3, stroke=1, fill=1)
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawCentredString(x + w / 2, y + h - 11 if sub else y + h / 2 - 2.6, label)
        if sub:
            c.setFillColor(MUTED)
            c.setFont("Helvetica", 6.2)
            for i, line in enumerate(sub):
                c.drawCentredString(x + w / 2, y + h - 20 - i * 7.4, line)

    def _arrow(self, x1, y, x2, label=None):
        c = self.canv
        c.setStrokeColor(MUTED)
        c.setFillColor(MUTED)
        c.setLineWidth(0.8)
        c.line(x1, y, x2 - 3.2, y)
        c.setLineWidth(0)
        p = c.beginPath()
        p.moveTo(x2, y)
        p.lineTo(x2 - 4.4, y + 2.3)
        p.lineTo(x2 - 4.4, y - 2.3)
        p.close()
        c.drawPath(p, fill=1, stroke=0)
        if label:
            c.setFont("Helvetica", 5.8)
            c.drawCentredString((x1 + x2) / 2, y + 3.4, label)

    def draw(self) -> None:
        c = self.canv
        n = 5
        gap = 15
        bw = (self.width - gap * (n - 1)) / n
        top_y = 56
        bh = 40

        stages = [
            ("Ingest", ["text layer / OCR", "Aadhaar masked here"]),
            ("Classify", ["keyword rules first", "model only if unsure"]),
            ("Extract", ["schema-constrained", "local LLM"]),
            ("Validate", ["PAN / IFSC / Verhoeff", "dates / EMI / names"]),
            ("Score", ["confidence blend", "+ routing"]),
        ]
        x = 0
        for i, (label, sub) in enumerate(stages):
            self._box(x, top_y, bw, bh, label, sub)
            if i < n - 1:
                self._arrow(x + bw, top_y + bh / 2, x + bw + gap)
            x += bw + gap

        # Routing outcomes
        split_y = 8
        half = (self.width - gap) / 2
        self._box(0, split_y, half, 32, "Auto-approved", ["no human touches it"],
                  fill=colors.HexColor("#eef7f0"), border=GOOD)
        self._box(half + gap, split_y, half, 32, "Human review queue",
                  ["page image beside fields", "override needs a reason"],
                  fill=colors.HexColor("#fdf6e8"), border=WARN)

        # Connector from Score down to the two outcomes
        c.setStrokeColor(MUTED)
        c.setLineWidth(0.8)
        c.setDash(1, 2)
        c.line(self.width - bw / 2, top_y, self.width - bw / 2, 48)
        c.line(half / 2, 48, self.width - bw / 2, 48)
        c.line(half / 2, 48, half / 2, split_y + 32)
        c.line(half + gap + half / 2, 48, half + gap + half / 2, split_y + 32)
        c.setDash()


def table(rows: list[list[Any]], widths: list[float], styles: dict,
          header: bool = True, align_right_from: int = 1,
          zebra: bool = True) -> Table:
    """A table with the report's shared look."""
    body = []
    for r_i, row in enumerate(rows):
        out = []
        for c_i, cell in enumerate(row):
            if isinstance(cell, Paragraph):
                out.append(cell)
            else:
                style = styles["cellb"] if (header and r_i == 0) else styles["cell"]
                out.append(Paragraph(str(cell), style))
        body.append(out)

    t = Table(body, colWidths=widths, hAlign="LEFT", repeatRows=1 if header else 0)
    commands = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3.6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.6),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 0), (-1, -2), 0.35, RULE),
        ("ALIGN", (align_right_from, 0), (-1, -1), "RIGHT"),
    ]
    if header:
        commands += [
            ("BACKGROUND", (0, 0), (-1, 0), BAND),
            ("LINEBELOW", (0, 0), (-1, 0), 0.7, MUTED),
        ]
    if zebra:
        start = 1 if header else 0
        for i in range(start, len(body)):
            if (i - start) % 2 == 1:
                commands.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#fafbfc")))
    t.setStyle(TableStyle(commands))
    return t


def kpi_row(items: list[tuple[str, str]], width: float, styles: dict) -> Table:
    """A row of headline figures."""
    cells = [[Paragraph(v, styles["kpi_n"])] for v, _ in items]
    labels = [[Paragraph(l, styles["kpi_l"])] for _, l in items]
    col = width / len(items)
    t = Table(
        [[c[0] for c in cells], [l[0] for l in labels]],
        colWidths=[col] * len(items), hAlign="LEFT",
    )
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, 0), 9),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 9),
        ("TOPPADDING", (0, 1), (-1, 1), 0),
        ("BACKGROUND", (0, 0), (-1, -1), BAND),
        ("BOX", (0, 0), (-1, -1), 0.5, RULE),
        ("INNERGRID", (0, 0), (-1, -1), 0, colors.white),
        ("LINEAFTER", (0, 0), (-2, -1), 0.5, RULE),
    ]))
    return t


def callout(text: str, styles: dict, width: float, tone=ACCENT) -> Table:
    t = Table([[Paragraph(text, styles["callout"])]], colWidths=[width], hAlign="LEFT")
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), BAND),
        ("LINEBEFORE", (0, 0), (0, -1), 2.2, tone),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    return t


# ---------------------------------------------------------------------------
# Page furniture
# ---------------------------------------------------------------------------

def make_page_decorator(run: dict[str, Any]):
    footer = (
        f"ClauseIQ · {run['documents']} documents · {run['model']} · "
        f"commit {run['git_sha']} · generated from measured results"
    )

    def decorate(canvas: pdfcanvas.Canvas, doc) -> None:
        canvas.saveState()
        page = canvas.getPageNumber()
        if page > 1:
            canvas.setStrokeColor(RULE)
            canvas.setLineWidth(0.5)
            canvas.line(MARGIN, PAGE_H - MARGIN + 6, PAGE_W - MARGIN, PAGE_H - MARGIN + 6)
            canvas.setFont("Helvetica", 7)
            canvas.setFillColor(MUTED)
            canvas.drawString(MARGIN, PAGE_H - MARGIN + 10, "ClauseIQ")
            canvas.drawRightString(
                PAGE_W - MARGIN, PAGE_H - MARGIN + 10,
                "GenAI document intelligence for Indian BFSI",
            )
            canvas.line(MARGIN, MARGIN - 8, PAGE_W - MARGIN, MARGIN - 8)
            canvas.setFont("Helvetica", 6.6)
            canvas.drawString(MARGIN, MARGIN - 17, footer)
            canvas.drawRightString(PAGE_W - MARGIN, MARGIN - 17, str(page))
        canvas.restoreState()

    return decorate


# ---------------------------------------------------------------------------
# The Q&A on real documents, built from its own results file
# ---------------------------------------------------------------------------

def real_documents_section(
    rag: dict[str, Any], real: dict[str, Any], styles: dict, W: float,
) -> list:
    """The published Q&A figures beside the ones from real documents."""
    from xml.sax.saxutils import escape

    P = lambda t, k="body": Paragraph(t, styles[k])  # noqa: E731
    c, also, span = real["counts"], real["also_counted"], real["correct_answers_range"]
    a = c["All"]
    unanswerable = a["questions"] - a["answerable"]
    invented = len(also["cited_an_excerpt_never_shown"])
    missed = len(also["failed_because_the_search_missed_the_fact"])
    misread = len(also["failed_although_the_model_had_the_fact"])
    beside = [
        ["", "15 summaries (published)", f"{real['run']['documents']} real documents"],
        ["Questions", f"{rag['questions']}, of which {rag['unanswerable']} have no answer",
         f"{a['questions']}, of which {unanswerable} have no answer"],
        ["Correct answers", "not measured", f"<b>{a['correct answer']} of {a['answerable']}</b>"],
        ["Correct refusals, when there is no answer", pct(rag["refusal_accuracy"]),
         f"<b>{a['correct refusal']} of {unanswerable}</b>"],
        ["Refused although the answer is there", pct(rag["false_refusal_rate"]),
         f"{a['refused, but the answer is there']} of {a['answerable']}"],
        ["Search found the right source", f"{pct(rag['retrieval_recall'])} (right document)",
         f"{a['right page found']} of {a['answerable']} (right page)"],
        ["Citations", f"{pct(rag['citation_precision'])} of cited documents were right",
         f"{a['citation correct']} of {a['answered']} answers cite a right page"],
        ["Answers citing something never shown", pct(rag["unresolvable_citation_rate"]),
         f"{invented} of {a['questions']}"],
    ]
    names = ["English", "Hindi", "Telugu", "All"]
    keys = ["questions", "answerable", "correct answer", "wrong answer",
            "refused, but the answer is there", "correct refusal",
            "answered, but there is no answer", "right page found", "refused by the threshold"]
    by_language = [["", *names]] + [
        [escape(k[0].upper() + k[1:]), *(str(c[n][k]) for n in names)] for k in keys]
    wrong = [r for r in real["answers"]
             if r["outcome"] not in ("correct answer", "correct refusal")]
    listed = [["Question", "Result", "What went wrong"]] + [
        [f"Q{r['id']}" + ("" if r["language"] == "English" else f" ({r['language']})"),
         escape(r["outcome"]), escape(r["reason"])] for r in wrong]
    return [
        P("8.1 The same Q&amp;A on real documents", "h2"),
        P(f"The figures above come from 15 short summaries written for this project. The same "
          f"Q&amp;A, unchanged, was then asked {a['questions']} new questions on "
          f"{real['run']['documents']} real documents from insurers, lenders, IRDAI and RBI. The "
          f"run used commit {real['run']['commit'][:7]}, after v1.1, which did not change the Q&amp;A."),
        table(beside, [W * 0.34, W * 0.33, W * 0.33], styles, align_right_from=99),
        Spacer(1, 6),
        P(f"The search missed the fact in {missed} of the {missed + misread} failures. In the other "
          f"{misread} the model had it and still got it wrong. <b>The evidence threshold refused "
          f"nothing.</b> Every refusal came from the model."),
        table(by_language, [W * 0.44] + [W * 0.14] * 4, styles, align_right_from=1),
        Spacer(1, 6),
        callout(
            f"<b>This was one run of {a['questions']} questions on {real['run']['documents']} "
            f"documents</b>, with only 3 questions each in Hindi and Telugu. "
            f"{escape(span['why'])}. Depending on how they are marked, the correct count is "
            f"{span['lowest']} to {span['highest']} of {span['of']}. From the project owner: "
            f"\"{escape(real['marked_by'])}\" {escape(real['questions_checked'])}",
            styles, W, tone=WARN),
        Spacer(1, 6),
        P("Every answer that was not right", "h2"),
        table(listed, [W * 0.15, W * 0.24, W * 0.61], styles, align_right_from=99),
        P("The known problems are listed in EVAL_RESULTS_PUBLIC_DOCS.md in the repository. None "
          "has been fixed, and any fix has to be tested on new questions, not these.", "caption"),
    ]


# ---------------------------------------------------------------------------
# The v1.1 section, built from its own metrics file
# ---------------------------------------------------------------------------

def holdout_section(h: dict[str, Any], styles: dict, W: float) -> list:
    """Old version against new, on the holdout. Never set beside the original scores."""
    from xml.sax.saxutils import escape

    old, new = h["old"], h["new"]
    P = lambda t, k="body": Paragraph(t, styles[k])  # noqa: E731
    S = [
        P("11. v1.1: two correction rules, tested on new documents", "h1"),
        P("The auto-approved documents with a wrong field had two causes. Where a form prints "
          "wording such as \"Not declared\" in an empty field, the model returned it as a "
          "value. Where a passport prints the surname first, the model sometimes kept that "
          "order. v1.1 has a rule for each, applied after the model has answered. The model's "
          "own answer is kept beside the result with the name of the rule, and the console "
          "shows both."),
        P(f"The rules were designed on the documents measured in this report, so they were "
          f"tested on {h['run']['documents']} new ones, generated after the rules were "
          f"committed. Both versions used the same model answers. How the run was done, and "
          f"every field a rule changed, are in EVAL_RESULTS_V1.1.md in the repository."),
        callout(
            "<b>The new documents are synthetic too, and made by the same author.</b> Their "
            "mix is different, so these figures cannot be compared with the rest of this "
            "report. The only comparison is between the old and new versions.",
            styles, W, tone=WARN),
        Spacer(1, 8),
    ]

    def counts(v: dict[str, Any]) -> str:
        return ("{true_positive} right, {wrong_value} wrong, {false_positive} invented, "
                "{false_negative} missed").format(**v["fields"])

    errors = h["new_errors"]
    n_new = (len(errors["fields"])
             + len(errors["documents_no_longer_reviewed_with_a_wrong_field"]))
    S.append(table([
        ["", "Old version", "New version"],
        ["Auto-approved documents", f"{old['auto_approved']} of {old['documents']}",
         f"{new['auto_approved']} of {new['documents']}"],
        ["<b>Auto-approved documents with a wrong field</b>",
         f"<b>{old['auto_approved_with_wrong_field']} of {old['auto_approved']}</b>",
         f"<b>{new['auto_approved_with_wrong_field']} of {new['auto_approved']}</b>"],
        ["Field F1", pct(old["fields"]["f1"]), pct(new["fields"]["f1"])],
        ["Fields", counts(old), counts(new)],
        ["New errors caused by the fix", "", str(n_new)],
    ], [W * 0.40, W * 0.30, W * 0.30], styles))
    S.append(Spacer(1, 6))

    # Typed, like the prose elsewhere in this file. A test holds these facts to the metrics.
    S.append(P("What this shows", "h2"))
    for item in (
        "<b>The rule for empty fields did the work.</b> It changed 18 fields, all correctly, and "
        "cleared 6 of the 11 documents. Most of that wording was known when the rule was written, "
        "so this shows that the rule works, not that its list is complete.",
        "<b>The rule for names is barely tested.</b> It changed one name, correctly, in a "
        "document that was going to a person anyway. The model reversed only 1 of the 8 names in "
        "the usual passport layout, so none of the improvement comes from this rule.",
        "<b>The fix caused one new error.</b> The old version stored \"N/A\" as a claim's "
        "nominee. A validator flagged that, so a person saw the document. The new version stores "
        "a blank, nothing is flagged, and the document is auto-approved with \"No treatment "
        "taken\" as the hospital, which is wording the rule does not cover.",
        "<b>6 of the 42 auto-approved documents still have a wrong field.</b> One is that new "
        "error. The other five are names: three printed as \"SURNAME, GIVEN\" on one line, which "
        "the rule does not cover, and two where the model left out the surname. The name check "
        "passed all five, because it ignores word order and accepts a partial match.",
    ):
        S.append(Paragraph(item, styles["bullet"], bulletText="•"))
    S.append(Spacer(1, 4))

    for title, first, right, part, note in (
        ("Empty fields, by what is printed in them", "Printed", "Stored as blank",
         h["empty_fields"],
         "About one empty field in five uses wording the rule does not cover, to show where it "
         "stops working. That share was chosen, and the headline depends on it."),
        ("Passport names, by layout", "Printed as", "Name right", h["passport_names"], ""),
    ):
        rows = [[first, "Fields", f"{right}, old", f"{right}, new",
                 "Wrong and auto-approved, old", "Wrong and auto-approved, new"]]
        for group, tag in ((part["rows"], "{}"), (part["totals"], "<b>{}</b>")):
            rows += [[tag.format(c) for c in (
                escape(r["row"]), r["fields"], r["old_right"], r["new_right"],
                r["old_auto_approved_wrong"], r["new_auto_approved_wrong"])] for r in group]
        S.append(KeepTogether([
            P(title, "h2"),
            table(rows, [W * 0.30, W * 0.08] + [W * 0.155] * 4, styles),
            *([P(note, "caption")] if note else []),
        ]))

    left = h["still_wrong_in_auto_approved"]
    if left:
        rows = [["Document", "Field", "Stored", "Right value", "Cause"]] + [
            [escape(str(e["doc_id"]).removeprefix("holdout_")), escape(e["field"]),
             escape(e["stored"] or "(blank)"), escape(e["right_value"] or "(blank)"),
             escape(e["cause"])] for e in left]
        S.append(KeepTogether([
            P("Still wrong in documents the new version auto-approved", "h2"),
            table(rows, [W * 0.22, W * 0.18, W * 0.19, W * 0.17, W * 0.24], styles,
                  align_right_from=99)]))
    return S


# ---------------------------------------------------------------------------
# Report body
# ---------------------------------------------------------------------------

def build_story(
    m: dict[str, Any], styles: dict, author: str, holdout: dict[str, Any] | None = None,
    real: dict[str, Any] | None = None,
) -> list:
    W = PAGE_W - 2 * MARGIN
    run = m["run"]
    ex = m["extraction"]
    overall = ex["overall"]
    asserted = overall["true_positive"] + overall["wrong_value"] + overall["false_positive"]
    cls = m["classification"]
    dfx = m["defects"]
    rt = m["routing"]
    det = rt["as_defect_detector"]
    cal = m["calibration_blended"]
    cal_llm = m["calibration_llm"]
    perf = m["performance"]
    cost = m["cost"]
    base = m["review_effort_estimate"]
    rag = m.get("rag")
    sweep = m.get("threshold_sweep")

    from clauseiq.config import load_config

    weights = {k: float(v) for k, v in load_config().get("scoring.weights").items()}

    from xml.sax.saxutils import escape

    from clauseiq.evaluation.metrics import auto_approval_note, uninjected_error_note

    errors = m["auto_approval_errors"]
    errs = m["uninjected_errors"]
    clean_note = uninjected_error_note(m)
    n_inj = m["defects"]["total_defects"]
    auto_note = auto_approval_note(m)

    S = []
    A = S.append
    P = lambda t, k="body": Paragraph(t, styles[k])  # noqa: E731

    # ---------------- cover ----------------
    A(Spacer(1, 26))
    A(P("ClauseIQ", "title"))
    A(P(
        "Audit-ready document intelligence for Indian BFSI onboarding and claims. "
        "Extraction with confidence scoring, human-in-the-loop routing, and cited "
        "compliance Q&amp;A, running entirely on local inference.",
        "subtitle",
    ))
    A(HRule(W))
    A(Spacer(1, 12))

    A(kpi_row([
        (pct(overall["f1"]), "FIELD EXTRACTION F1"),
        (pct(dfx["detection_rate"]), f"INJECTED DEFECTS ({n_inj}) DETECTED"),
        (pct(det["recall"]), f"INJECTED DEFECTS ({n_inj}) CAUGHT BY ROUTING"),
        (f"${cost['api_spend_usd']:.2f}", "API SPEND"),
    ], W, styles))
    A(Spacer(1, 8))
    A(P(f"<b>{clean_note}.</b>"))
    if holdout:
        old, new = holdout["old"], holdout["new"]
        A(P(
            f"v1.1 adds two rules aimed at those errors. On {holdout['run']['documents']} new "
            f"synthetic documents, auto-approved documents with a wrong field went from "
            f"{old['auto_approved_with_wrong_field']} of {old['auto_approved']} to "
            f"<b>{new['auto_approved_with_wrong_field']} of {new['auto_approved']}</b>. One of "
            "those 6 was caused by the rules. See section 11. Everything else in this report"
            + (", apart from section 8.1," if real else "") + " is from before v1.1."
        ))
    if rag and real:
        c = real["counts"]["All"]
        A(P(
            f"The compliance Q&amp;A was also tested on {real['run']['documents']} real public "
            f"documents. It answered <b>{c['correct answer']} of {c['answerable']}</b> questions "
            f"correctly, far worse than its results on 15 short summaries suggest. See section 8.1."
        ))
    A(Spacer(1, 8))

    meta = [
        ["Author", author or "—", "Model", f"{run['model']} (local)"],
        ["Date", date.today().strftime("%d %B %Y"), "Documents", str(run["documents"])],
        ["Prompt", run["prompt_version"], "OCR engine", run["ocr_engine"]],
        ["Commit", run["git_sha"], "Corpus as of", run.get("corpus_as_of", "—")],
        ["Measured", run["timestamp"], "Reproducible",
         f"temperature {run['temperature']}, seed {run['seed']}"],
    ]
    A(table(meta, [W * 0.16, W * 0.30, W * 0.19, W * 0.35], styles,
            header=False, align_right_from=99, zebra=False))
    A(Spacer(1, 14))
    A(callout(
        "<b>The tables in this report are built from the evaluation run's metrics file.</b> "
        "Some numbers in the text are typed in. The review-effort comparison in section 10 "
        "is an estimate from stated assumptions and is labelled as such wherever it "
        "appears. Running <font face='Helvetica-Oblique'>make eval</font> twice gave "
        "identical metrics apart from the timestamp; the Q&amp;A section was not part of "
        "that comparison.",
        styles, W,
    ))
    A(Spacer(1, 10))
    A(P(
        ("All data is synthetic, apart from the public documents in section 8.1. " if real
           else "All data is synthetic. ") +
        "Every name, identifier, address and amount was fabricated "
        "with a seeded generator; no real personal data appears anywhere in the project. "
        "Aadhaar numbers are masked down to the last four digits in text, page images and "
        "saved PDFs. The input PDFs hold the full (synthetic) number.",
        "caption",
    ))

    A(PageBreak())

    # ---------------- 1. problem ----------------
    A(P("1. The problem, and why full automation is the wrong target", "h1"))
    A(P(
        "A bank onboarding a retail customer collects four or five documents, keys roughly "
        "a dozen fields from each, and cross-checks them against one another and against "
        "the customer master. The work is high volume, low judgement and unforgiving: a "
        "mistyped PAN or a stale address proof is a regulatory finding, and a missed name "
        "mismatch is how a mule account gets opened."
    ))
    A(P(
        "Full automation is the wrong goal. A model that is confidently wrong about a loan "
        "principal is worse than no model, because nobody re-checks a value the system "
        "reported as certain. The useful goal is a system that is right most of the time "
        "and <b>honest about the rest</b>, so that human attention lands on the documents "
        "that need it."
    ))
    A(P(
        "That reframing is what this evaluation measures. Not only accuracy, but whether "
        "the confidence score can be trusted to decide what a human sees, and what happens "
        "when it cannot."
    ))

    A(P("Scope", "h2"))
    A(P(
        f"Three document families across six types, {run['documents']} documents in total: "
        "PAN cards, Aadhaar, passports and utility-bill address proofs for KYC, plus loan "
        "agreements and insurance claim forms. Regulatory framing comes from the RBI KYC "
        "Master Direction, IRDAI claims norms and the DPDP Act 2023."
    ))

    A(P("2. Architecture", "h1"))
    A(PipelineDiagram(W))
    A(Spacer(1, 4))
    A(P(
        "Two properties of this pipeline are worth drawing attention to. <b>Aadhaar masking "
        "happens at ingestion</b>: the full number is checksum-verified and then redacted "
        "before the text reaches the model, which therefore never receives one. Page images "
        "are masked before they are saved, and an uploaded original is not kept. And "
        "<b>classification is "
        "rules-first</b>: a PAN card announces itself with \"Income Tax Department\", so "
        "paying a model to read a letterhead buys nothing.",
        "caption",
    ))
    A(P(
        "All inference runs locally through Ollama. That is a deliberate architectural "
        "choice rather than a limitation: documents are processed on the host rather than "
        "sent to an extraction vendor, so the DPDP Act data-residency position is structural "
        "rather than contractual. The software is not network-silent: the embedding library "
        "contacts Hugging Face and Streamlit's usage statistics are on by default. No code "
        "was found that sends document content, but this has not been confirmed by "
        "capturing network traffic."
    ))

    # ---------------- 3. extraction ----------------
    A(P("3. Field extraction", "h1"))
    A(P(
        "Comparison is <b>kind-aware</b>. Amounts and rates are compared numerically, dates "
        "as calendar dates, names on a normalised form. The model returns "
        "<font face='Courier'>25,00,000</font> where the document prints "
        "<font face='Courier'>Rs. 25,00,000</font>, and <font face='Courier'>60</font> "
        "where it prints <font face='Courier'>60 months</font>. Both are correct readings, "
        "and string equality would have measured the model's willingness to echo a currency "
        "prefix rather than its ability to extract a loan principal."
    ))

    head = ["", "Precision", "Recall", "F1", "Correct", "Wrong", "Invented", "Missed"]
    rows = [head, [
        "All documents", pct(overall["precision"]), pct(overall["recall"]),
        f"<b>{pct(overall['f1'])}</b>", overall["true_positive"], overall["wrong_value"],
        overall["false_positive"], overall["false_negative"],
    ]]
    from clauseiq.schemas import DOC_TYPES

    for key, v in ex["by_doc_type"].items():
        label = DOC_TYPES[key].label if key in DOC_TYPES else key.replace("_", " ")
        rows.append([
            label, pct(v["precision"]), pct(v["recall"]), pct(v["f1"]),
            v["true_positive"], v["wrong_value"], v["false_positive"], v["false_negative"],
        ])
    widths = [W * 0.24] + [W * 0.108] * 3 + [W * 0.107] * 4
    A(table(rows, widths, styles))
    A(P(
        "\"Wrong\" means a value was asserted that disagreed with the label; it counts "
        "against precision and recall both. \"Invented\" means a value was asserted where "
        "the document has none, and \"Missed\" the reverse.",
        "caption",
    ))

    ocr_block = [P("What OCR costs", "h2")]
    src = ex["by_text_source"]
    text_f1 = src.get("text_layer", {}).get("f1")
    ocr_f1 = src.get("ocr", {}).get("f1")
    rows = [["Text source", "Precision", "Recall", "F1", "Fields scored"]]
    for key, label in (("text_layer", "Native text layer"), ("ocr", "OCR'd scans")):
        v = src.get(key)
        if not v:
            continue
        scored = (v["true_positive"] + v["wrong_value"] + v["false_positive"]
                  + v["false_negative"] + v["true_negative"])
        rows.append([label, pct(v["precision"]), pct(v["recall"]),
                     f"<b>{pct(v['f1'])}</b>", scored])
    ocr_block.append(table(rows, [W * 0.30, W * 0.17, W * 0.17, W * 0.17, W * 0.19], styles))
    A(KeepTogether(ocr_block))
    if text_f1 and ocr_f1:
        A(P(
            f"The gap is <b>{(text_f1 - ocr_f1) * 100:.1f} F1 points</b>, measured rather "
            "than assumed. A quarter of the corpus is rendered as genuinely image-only "
            "pages: rasterized, skewed, blurred, noised and JPEG-compressed, with no text "
            "layer at all. The corpus generator asserts that each one has no extractable "
            "text, so the OCR path cannot silently go unexercised and quietly turn these "
            "into text-layer numbers."
        ))

    # ---------------- 4. classification ----------------
    A(P("4. Document classification", "h1"))
    A(P(
        f"Accuracy <b>{pct(cls['accuracy'])}</b> ({cls['correct']} of {cls['total']}). The "
        f"keyword rules decided {pct(1 - cls['llm_fallback_rate'])} of documents and the "
        f"model was consulted for {pct(cls['llm_fallback_rate'])}."
    ))
    rows = [["Method", "Documents", "Correct", "Accuracy"]]
    for method, v in cls["by_method"].items():
        rows.append([method, v["total"], v["correct"], pct(v["accuracy"])])
    A(table(rows, [W * 0.34, W * 0.22, W * 0.22, W * 0.22], styles))
    A(P(
        "Rules-first is a cost and latency decision. The model fallback exists for degraded "
        "scans where the letterhead is mangled; on this corpus it was never needed, which "
        "is itself the finding that justifies the design.",
        "caption",
    ))

    # ---------------- 5. defects and routing ----------------
    A(P(f"5. Injected defects ({n_inj}) and routing", "h1"))
    A(P(
        f"Twenty-one documents carry exactly one injected defect each, spread evenly across "
        f"eight defect types. Detection requires the <b>specific</b> signal for that defect "
        f"to fire, not merely that the document was routed to review for some unrelated "
        f"reason, so a coincidental flag cannot be credited as a catch."
    ))
    rows = [["Defect type", "Detected", "Total", "Rate"]]
    for name, v in dfx["by_type"].items():
        rows.append([name.replace("_", " "), v["detected"], v["total"], pct(v["rate"])])
    rows.append([f"<b>Injected defects ({n_inj})</b>", f"<b>{dfx['detected']}</b>",
                 f"<b>{dfx['total_defects']}</b>",
                 f"<b>{pct(dfx['detection_rate'])}</b>"])
    A(table(rows, [W * 0.40, W * 0.20, W * 0.20, W * 0.20], styles))

    A(P(f"<b>{clean_note}.</b>"))

    A(P("Flags on documents with no injected defect", "h2"))
    A(P(
        f"Of the {dfx['clean_documents']} documents carrying no injected defect, "
        f"{dfx['clean_documents_flagged']} were still routed to review. Reporting that as "
        "noise would understate the system badly, because a document can carry no injected "
        "defect while its <b>extraction</b> is wrong, and flagging that is precisely what "
        "review exists for."
    ))
    rows = [
        ["", "Documents", "Reading"],
        ["Flagged, extraction really was wrong",
         f"<b>{dfx['flagged_but_extraction_was_wrong']}</b>",
         "a correct catch: the system found its own error"],
        ["Flagged with a perfect extraction",
         str(dfx["flagged_with_perfect_extraction"]),
         "the only genuinely wasted review"],
    ]
    A(table(rows, [W * 0.40, W * 0.17, W * 0.43], styles, align_right_from=1))
    A(callout(
        f"So the wasted-review rate is <b>{pct(dfx['wasted_review_rate'])}</b>, not the "
        f"{pct(dfx['naive_false_alarm_rate'])} a naive reading reports.",
        styles, W, tone=GOOD,
    ))
    A(Spacer(1, 8))

    routing_rows = [
        ["Auto-approved without a human", f"{rt['auto_approved']} / {rt['total']}",
         pct(rt["pct_auto_approved"])],
        [f"<b>{escape(auto_note)}</b>", f"{errors['with_wrong_field']} / "
         f"{errors['auto_approved']} auto-approved",
         pct(errors["with_wrong_field"] / errors["auto_approved"])],
        ["Routed to human review", f"{rt['routed_to_review']} / {rt['total']}",
         pct(rt["pct_routed"])],
        [f"Recall: injected defects ({n_inj}) caught", f"{det['caught_defective']} caught, "
         f"{det['missed_defective']} missed", f"<b>{pct(det['recall'])}</b>"],
        ["Documents with no injected defect but an extraction error",
         f"{errs['routed_to_review']} caught, {errs['auto_approved']} auto-approved",
         f"<b>{errs['caught_rate']:.0%}</b>"],
        ["Precision: flagged documents that had an injected defect",
         f"{det['flagged_clean']} without one flagged", pct(det["precision"])],
    ]
    A(KeepTogether([
        P(f"Routing scored against the injected defects ({n_inj})", "h2"),
        table(routing_rows, [W * 0.44, W * 0.34, W * 0.22], styles, header=False,
              align_right_from=2, zebra=True),
    ]))
    A(P(
        "Recall is the metric that matters here and precision is deliberately the one "
        "sacrificed. Checking a flagged document is assumed to take a reviewer about two "
        "minutes, the same assumption as in section 10; letting a name mismatch through can "
        "mean a regulatory finding and possibly a mule account. So any validator failure "
        "goes to a human, whatever the score."
    ))

    # ---------------- 6. the findings ----------------
    A(P("6. Three findings that changed the write-up", "h1"))
    A(P(
        "These are the results of interrogating the numbers rather than reporting them, and "
        "they are the most useful part of this project."
    ))

    A(P("6.1 The confidence threshold is inert", "h2"))
    if sweep:
        A(P(
            f"The design intent was conventional: blend model confidence with validator "
            f"outcomes and OCR quality, then route anything below a threshold to a human. "
            f"The threshold was set to {sweep['configured']:.2f} and a justification "
            f"written about choosing it from the calibration curve."
        ))
        A(P(
            f"Then it was swept. <b>The threshold is inert: every value from "
            f"{sweep['rows'][0]['threshold']:.2f} to {sweep['rows'][-1]['threshold']:.2f} "
            f"produces an identical split.</b> "
            f"{sweep['forced_to_review_by_hard_rules']} of {run['documents']} documents are "
            f"forced to review by a hard rule, and the remaining "
            f"{sweep['threshold_could_decide']} all score between "
            f"{sweep['lowest_non_forced_confidence']:.3f} and "
            f"{sweep['highest_non_forced_confidence']:.3f}, so the threshold would have to "
            f"exceed {sweep['lowest_non_forced_confidence']:.2f} before it changed a single "
            f"decision. The deterministic validators are doing all of the routing work."
        ))
        rows = [["Threshold", "Auto-approved", f"Injected defects ({n_inj}) caught",
                 "Injected defects missed"]]
        for r in sweep["rows"]:
            marker = " (configured)" if abs(r["threshold"] - sweep["configured"]) < 1e-9 else ""
            rows.append([f"{r['threshold']:.2f}{marker}", pct(r["pct_auto"]),
                         pct(r["defect_recall"]), r["defects_missed"]])
        A(KeepTogether([
            table(rows, [W * 0.28, W * 0.26, W * 0.24, W * 0.22], styles),
            P(f"At every threshold, {escape(auto_note)}. {clean_note}.", "caption"),
        ]))
        A(callout(
            "<b>This reframes the 100% on injected defects honestly.</b> Every defect "
            "injected into this corpus is one a deterministic rule can catch: a malformed "
            "PAN, a broken checksum, an instalment that does not reconcile. Perfect recall "
            "is a property of the corpus meeting the validators, not evidence that the "
            "confidence score works. "
            f"<b>The score missed the errors the rules did not catch:</b> "
            f"{errs['auto_approved']} documents with a wrong field passed every rule that "
            f"applied, scored {sweep['lowest_non_forced_confidence']:.3f} or higher "
            f"({errs['auto_approved_confidence_min']:.4f} to "
            f"{errs['auto_approved_confidence_max']:.4f}), and the score did not flag them.",
            styles, W, tone=WARN,
        ))
        A(Spacer(1, 6))
        A(P(
            "The threshold was deliberately <b>not</b> raised to around 0.95 to make it "
            "appear active. Tuning a number until it looks busy, with no evidence that the "
            "documents it would newly flag are actually defective, is reverse-engineering a "
            "justification. It stays in place as a fallback: it is the only thing that would "
            "catch a document where every validator passes but model confidence or OCR "
            f"quality was poor. It did not help with these {errs['auto_approved']}, which "
            "scored well above it."
        ))

    A(P("6.2 OCR reads the digit 0 as the letter O", "h2"))
    if dfx.get("warranted_flag_ids"):
        A(P(
            f"{dfx['flagged_but_extraction_was_wrong']} of the flags on clean documents "
            "share one root cause, and it is OCR rather than the model. All nine documents "
            "are scans. Tesseract produced <font face='Courier'>KKBKOATSN1U</font> where "
            "the document prints <font face='Courier'>KKBK0ATSN1U</font>: the letter O for "
            "the digit zero in an IFSC code, the identifier that routes a payout. The model "
            "then copied the OCR text faithfully."
        ))
        A(P(
            "<b>The IFSC validator caught all nine</b>, because the fifth character of a "
            "valid IFSC is reserved and must be the digit zero. The model reported "
            "confidence 1.0 on every one, so its own confidence gave no warning. This is the single most valuable thing the "
            "evaluation found, and it is a direct argument for keeping deterministic "
            "validators in a pipeline that also has a language model in it."
        ))

    A(P("6.3 The seeded corpus was drifting with the calendar", "h2"))
    A(P(
        "The project claimed its corpus was seeded and regenerated identically. Tested, that "
        "claim was false. Every relative date came from the wall clock: a bill forty days "
        "old, a passport expiring in six years, and through a library helper every "
        "customer's date of birth. Regenerating six days later produced a different corpus "
        "from the same seed, so anyone reproducing the work would have got numbers that did "
        "not match the published ones with nothing to indicate why."
    ))
    A(P(
        "Fixed by pinning a corpus reference date through the generator, the date-of-birth "
        "derivation and the validators alike, since otherwise a bill sixty days old today is "
        "sixty-six days old next week and the same document silently moves from passing to "
        "failing. Two full regenerations now produce all documents byte-for-byte identical, "
        "and a test greps the builders for any reintroduced wall-clock call."
    ))

    # ---------------- 7. calibration ----------------
    A(P("7. Confidence calibration", "h1"))
    A(P(
        "A small local model's self-reported confidence is of unknown reliability, and this "
        "project does not assume it is good. It measures it."
    ))
    rows = [["Confidence band", "Fields", "Actual accuracy", "Mean stated confidence"]]
    for b in cal_llm["buckets"]:
        if not b["n"]:
            continue
        rows.append([f"{b['lo']:.2f} to {b['hi']:.2f}", b["n"], pct(b["accuracy"]),
                     num(b["mean_confidence"], 3)])
    A(KeepTogether([
        P("The model's own confidence, alone", "h2"),
        table(rows, [W * 0.30, W * 0.18, W * 0.24, W * 0.28], styles),
    ]))
    A(callout(
        f"The model says \"certain\" about nearly everything: it has almost no "
        f"discriminative power, with an Expected Calibration Error of "
        f"<b>{num(cal_llm['expected_calibration_error'], 3)}</b>. <b>This is why the score "
        f"is a blend.</b> The configured weights are {weights['llm_confidence']:.2f} for the "
        f"model's self-report, {weights['validator']:.2f} for the validator outcome and "
        f"{weights['ocr_quality']:.2f} for OCR quality. Routing does not rest on that blend: "
        f"a validator failure sends a document to a human whatever its score, and the "
        f"threshold sweep in section 6.1 shows the validators doing all of the routing "
        f"work.",
        styles, W, tone=WARN,
    ))
    A(Spacer(1, 8))

    rows = [["Confidence band", "Fields", "Actual accuracy", "Mean blended confidence"]]
    for b in cal["buckets"]:
        if not b["n"]:
            continue
        rows.append([f"{b['lo']:.2f} to {b['hi']:.2f}", b["n"], pct(b["accuracy"]),
                     num(b["mean_confidence"], 3)])
    A(KeepTogether([
        P("The blended score, which routing uses", "h2"),
        table(rows, [W * 0.30, W * 0.18, W * 0.24, W * 0.28], styles),
    ]))
    A(P(
        f"Expected Calibration Error <b>{num(cal['expected_calibration_error'], 3)}</b> over "
        f"{cal['graded_fields']} graded fields ({asserted} with a value, plus "
        f"{overall['false_negative']} wrongly left blank and graded as wrong), against "
        f"{num(cal_llm['expected_calibration_error'], 3)} for the raw self-report. A lower "
        f"error does not mean the score separates right from wrong. Among the 25 asserted "
        f"fields that failed validation, the 10 wrong ones were all on scans and scored just "
        f"under 0.60, and the 15 correct ones were all on native text and scored 0.60. Both "
        f"groups got the same validator score, so OCR quality is what separated them. "
        f"A validator with nothing to say contributes a value strictly between pass and "
        f"fail, because treating \"no rule covers this field\" as \"verified correct\" is "
        f"the easiest way to make a confidence number meaningless."
    ))

    # ---------------- 8. RAG ----------------
    if rag:
        A(P("8. Compliance question answering", "h1"))
        A(P(
            f"{rag['questions']} labelled questions over a corpus of 15 paraphrased regulatory "
            f"summaries: {rag['answerable']} answerable and {rag['unanswerable']} "
            f"deliberately unanswerable, of which three are off-domain and three are "
            f"plausibly in-domain but genuinely absent from the corpus. The second group is "
            f"the harder and more important case."
        ))
        if real:
            c = real["counts"]["All"]
            A(callout(
                "<b>The figures below come from the 15 summaries. On real documents the same Q&amp;A "
                f"did much worse:</b> {c['correct answer']} of {c['answerable']} answers were "
                f"correct, and {c['correct refusal']} of {c['questions'] - c['answerable']} "
                "questions with no answer were refused. See section 8.1.", styles, W, tone=WARN))
            A(Spacer(1, 6))
        rows = [
            ["Metric", "Value", "What it measures"],
            ["Retrieval recall", pct(rag["retrieval_recall"]),
             "a correct source appeared among the retrieved chunks"],
            ["Citation precision", pct(rag["citation_precision"]),
             "of the documents an answer cited, the share that were correct"],
            ["Correct source cited", pct(rag["gold_document_cited_rate"]),
             "answered questions citing at least one correct source"],
            ["Fabricated citations", f"<b>{pct(rag['unresolvable_citation_rate'])}</b>",
             "citations pointing at a chunk never retrieved"],
            ["Uncited answers", str(rag["uncited_answers"]),
             "answers with no citation at all"],
            ["Refusal accuracy", f"<b>{pct(rag['refusal_accuracy'])}</b>",
             "unanswerable questions correctly refused"],
            ["False refusal rate", pct(rag["false_refusal_rate"]),
             "answerable questions wrongly refused"],
            ["Keyword recall proxy", pct(rag["keyword_recall_proxy"]),
             "answer contains at least one of the question's listed keywords"],
        ]
        A(table(rows, [W * 0.24, W * 0.14, W * 0.62], styles, align_right_from=1))
        A(P(
            "Keyword recall is reported as a <b>proxy, not a correctness score</b>. Any "
            "one listed keyword counts as a hit, including common words such as \"not\" or "
            "\"name\", so a wrong answer can score. It is not a minimum for correctness, "
            "which has not been measured.",
            "caption",
        ))
        A(P(
            "Two guards sit between a question and an answer. Before the model runs, the "
            "retrieval evidence score is compared to a threshold, and a weak match returns "
            "a refusal <b>without a model call at all</b>, so the decision is deterministic "
            "and cannot be talked out of by a persuasive generation. After the model runs, "
            "every citation is resolved against the chunks actually retrieved, and one that "
            "does not resolve is reported as fabricated rather than displayed as a source. "
            "The evidence threshold is the midpoint of the gap between 10 on-topic and 6 "
            "clearly off-topic questions, which was an easy test. In the labelled set, the "
            "three harder unanswerable questions scored 0.325 to 0.427, above the 0.32 "
            "threshold, so the model refused those, not the gate."
        ))
        if real:
            S.extend(real_documents_section(rag, real, styles, W))

    # ---------------- 9. performance and cost ----------------
    lat = perf["model_latency_s"]
    rows = [
        ["Mean model latency per document", f"{num(lat['mean'], 1)}s"],
        ["Median / 95th percentile", f"{num(lat['p50'], 1)}s / {num(lat['p95'], 1)}s"],
        ["Fastest / slowest", f"{num(lat['min'], 1)}s / {num(lat['max'], 1)}s"],
        ["Generation throughput", f"{num(perf['generation_tokens_per_s'], 1)} tokens/s"],
        ["Mean tokens in / out",
         f"{perf['tokens']['mean_in']:.0f} / {perf['tokens']['mean_out']:.0f}"],
        ["Actual API spend", f"<b>${cost['api_spend_usd']:.2f}</b>"],
    ]
    A(KeepTogether([
        P("9. Latency, throughput and cost", "h1"),
        table(rows, [W * 0.52, W * 0.48], styles, header=False, align_right_from=1),
    ]))
    h = cost["derived_hosted_equivalent"]
    A(P(
        f"All inference ran locally; nothing was billed. For scale only, the same token "
        f"volume on a hosted frontier model at published list prices would be about "
        f"<b>${h['total_usd']:.2f}</b> for this corpus, or ${h['per_1000_documents_usd']:.2f} "
        f"per thousand documents. That is a <b>derived estimate</b> from measured token "
        f"counts multiplied by list prices, not incurred spend."
    ))
    A(P(
        "Latency should be read as an upper bound. For much of the measured run the machine "
        "was compiling a dependency from source in the background and was swapping, on an "
        "8 GB laptop. One extraction exceeded its original timeout and returned nulls, which "
        "is why the timeout is now generous; that document completed in 105 seconds once "
        "pressure eased.",
        "caption",
    ))

    # ---------------- 10. estimate ----------------
    A(P("10. Review effort: ESTIMATE, not a measurement", "h1"))
    A(callout(
        "<b>This entire section is an ESTIMATE.</b> No human was timed reviewing these "
        "documents. "
        "Only the share of documents routed to review is measured; the minutes per document "
        "are assumptions, stated below. The measured and assumed quantities are never "
        "blended into a single claimed figure.",
        styles, W, tone=BAD,
    ))
    A(Spacer(1, 8))
    a = base["assumptions"]
    rows = [
        ["Input", "Value", "Source"],
        ["Manual review, per document", f"{a['manual_minutes_per_doc']} min",
         "<b>assumed</b>"],
        ["Assisted review, per routed document", f"{a['assisted_minutes_per_doc']} min",
         "<b>assumed</b>"],
        ["Documents", str(base["documents"]), "measured"],
        ["Documents needing attention",
         str(base["documents_needing_human_attention"]), "measured"],
        ["Fully manual total", f"{base['manual_review_minutes_total']:.0f} min", "derived"],
        ["With ClauseIQ", f"{base['clauseiq_review_minutes_total']:.0f} min", "derived"],
        ["Difference", f"{base['minutes_saved']:.0f} min "
                       f"({pct(base['reduction_pct'])})", "derived"],
    ]
    A(table(rows, [W * 0.42, W * 0.26, W * 0.32], styles, align_right_from=1))
    A(P(base["caveat"], "caption"))
    A(P(
        f"<b>The time saving ignores the cost of the {errs['auto_approved']} auto-approved "
        "documents that contain a wrong field.</b> Nobody reviews them, so finding and "
        "fixing those errors later is not counted."
    ))

    # ---------------- 11. v1.1 ----------------
    if holdout:
        S.extend(holdout_section(holdout, styles, W))

    # ---------------- 12. limitations ----------------
    A(P("12. Limitations", "h1"))
    A(P(
        "Stated plainly, because a portfolio project that claims no limitations is not "
        "credible."
    ))
    limitations = [
        f"<b>Every injected defect is one a deterministic rule can catch</b>, so that "
        f"100% measures the validators, not the confidence score. The score missed "
        f"{errs['auto_approved']} documents with a wrong field: they passed every rule that "
        f"applied, scored {m['threshold_sweep']['lowest_non_forced_confidence']:.3f} or "
        f"higher, and were not flagged. See section 6.1.",
        "<b>The corpus is synthetic and templated.</b> Real BFSI documents are messier: "
        "worse scans, inconsistent layouts, handwriting, regional-language text, stamps over "
        "text. Accuracy here is an upper bound.",
        "<b>The local 4B model was not compared with a hosted model.</b> Lower accuracy "
        "would be expected, but it was not measured. The model was chosen "
        "by measurement under an 8 GB memory ceiling, where a 7B candidate did not finish "
        "the sample at all because it swapped.",
        "<b>The regulation corpus is fifteen paraphrased summaries</b>, not the instruments "
        "themselves, and is explicitly non-authoritative. "
        + ("On real documents the Q&amp;A did much worse: see section 8.1." if real else
           "Retrieval quality over thousands of real circulars is an open question this does "
           "not answer."),
        "<b>The review-effort comparison is an estimate</b>, not an observed productivity "
        "result.",
        "<b>The cross-encoder reranker is disabled on this platform</b>, returning NaN for "
        "every pair despite clean weights. It self-disables and retrieval falls back to "
        "rank fusion; the evidence gate never depended on it, by design.",
        "<b>Single machine, single user.</b> No authentication, no concurrency control, no "
        "retention job. Neither the API nor the console has a login. Both listen on this "
        "machine only, and the API refuses requests from other websites.",
    ]
    if holdout:
        new = holdout["new"]
        limitations.insert(1, (
            f"<b>v1.1 still approves some wrong fields.</b> On its {holdout['run']['documents']} "
            f"new documents, {new['auto_approved_with_wrong_field']} of the "
            f"{new['auto_approved']} it auto-approved had one. See section 11."))
    for item in limitations:
        A(Paragraph(item, styles["bullet"], bulletText="•"))

    # ---------------- 13. reproduce ----------------
    A(P("13. Reproducing these numbers", "h1"))
    A(P(
        "Temperature is zero with a fixed seed, and every model response is cached keyed on "
        "the document, prompt version, model and sampling parameters. The cache is committed "
        "to the repository so the results can be replayed without running a model. <b>Doing "
        "that from a fresh clone is untested.</b> It needs tesseract: without it, setup "
        "falls back to a different OCR engine and the scanned documents would miss the "
        "cache. Changing a prompt changes the key, so cached answers can "
        "never be silently attributed to a prompt that did not produce them."
    ))
    if holdout:
        A(P(
            "<b>Sections 3 to 10" + (", apart from 8.1," if real else "") +
            " are from before v1.1.</b> The commands below now apply the two "
            "correction rules, so they give different figures for the same documents. To repeat "
            f"the figures in this report, run them in a checkout of commit "
            f"{holdout['run']['old_version']}."
        ))
    if real:
        A(P(
            "The commands below do not repeat section 8.1. The real documents are not in the "
            "repository, because they belong to their publishers. The links to them are in "
            "data/public_docs/sources.json."
        ))
    code = (
        "make setup     # Python 3.11 environment, dependencies, OCR engine, preflight\n"
        "make data      # regenerate the corpus (seeded, byte-identical)\n"
        "make index     # build the retrieval index\n"
        "make extract   # run the pipeline over every document\n"
        "make eval      # regenerate the results this report is built from\n"
        "make report    # regenerate this PDF"
    )
    t = Table([[Paragraph(
        code.replace("\n", "<br/>").replace("  ", "&nbsp;&nbsp;"),
        ParagraphStyle("code", fontName="Courier", fontSize=8, leading=12.6,
                       textColor=INK),
    )]], colWidths=[W], hAlign="LEFT")
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), BAND),
        ("BOX", (0, 0), (-1, -1), 0.5, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
    ]))
    A(t)
    A(Spacer(1, 10))
    A(P(
        f"Measured on {run['machine']}, run {run['timestamp']}, commit "
        f"{run['git_sha']}. Full tables, metric definitions and per-field detail are in "
        f"EVAL_RESULTS.md in the repository; the decisions behind the design are in the "
        f"README's Product decisions section, and what was and was not verified is recorded "
        f"in ASSUMPTIONS.md.",
        "caption",
    ))
    return S


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the ClauseIQ PDF report.")
    ap.add_argument("--out", default="ClauseIQ_Report.pdf")
    ap.add_argument("--author", default=None, help="defaults to the git user name")
    ap.add_argument("--metrics", default=None)
    ap.add_argument("--holdout-metrics", default=None)
    args = ap.parse_args()

    from clauseiq.config import load_config

    cfg = load_config()
    metrics_path = Path(args.metrics) if args.metrics else \
        cfg.path_for("out") / "metrics.json"
    if not metrics_path.exists():
        print(
            f"no metrics at {display_path(metrics_path)}.\n"
            "This report is built from measured results and will not be produced without "
            "them. Run `make extract && make eval` first."
        )
        return 1

    m = json.loads(metrics_path.read_text())
    m["run"].setdefault("git_sha", git_sha())
    author = args.author if args.author is not None else git_author()
    holdout_path = Path(args.holdout_metrics) if args.holdout_metrics else \
        REPO_ROOT / str(cfg.get("holdout.folder")) / "metrics.json"
    holdout = json.loads(holdout_path.read_text()) if holdout_path.exists() else None
    real_path = cfg.path_for("public_docs_results")
    real = json.loads(real_path.read_text()) if real_path.exists() else None

    out_path = REPO_ROOT / args.out
    styles = build_styles()
    doc = SimpleDocTemplate(
        str(out_path), pagesize=A4,
        leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=MARGIN, bottomMargin=MARGIN + 6,
        title="ClauseIQ: GenAI document intelligence for Indian BFSI",
        author=author or "ClauseIQ",
        subject="Project report with measured evaluation results",
        creator="ClauseIQ scripts/build_report.py",
    )
    decorate = make_page_decorator(m["run"])
    doc.build(build_story(m, styles, author, holdout, real),
              onFirstPage=decorate, onLaterPages=decorate)

    size = out_path.stat().st_size
    print(f"wrote {display_path(out_path)} ({size / 1024:.0f} KB)")
    print(f"  built from {display_path(metrics_path)} "
          f"(run {m['run']['timestamp']}, commit {m['run']['git_sha']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
