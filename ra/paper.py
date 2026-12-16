"""Paper agent: turns the finished Project into a complete, formatted Word manuscript.

Design rule: numbers, tables, methodology and references are produced from data (never by the LLM).
The LLM only writes interpretive prose, and every citation it makes is checked against the included set.
Figures are drawn with matplotlib; an optional vision-language model (VLM) inspects each one.
"""
import collections
import io
import re
import textwrap

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from . import agents, llm
from .state import Project

SYS = ("You are a researcher writing sections of an analytical literature review in formal third person. "
       "Use ONLY the study notes provided. Never invent studies, numbers, datasets or results. "
       "Missing information in the notes only means it was not available to you: never present it as a shortcoming of a paper, "
       "and never write words like 'excerpt', 'the notes' or 'not provided'. "
       "Cite studies only with their bracket ids exactly as given, e.g. [P003] or [P003, P007]. "
       "Plain paragraphs separated by blank lines. No markdown, no headings, no bullet points. "
       "STYLE: analyse, do not summarise. Make a claim, support it with evidence from several studies, then evaluate it. "
       "Compare and contrast studies; explain differences through differences in data, models, metrics or design, and say "
       "'cannot be determined' when the evidence does not allow an explanation. Weigh the strength of evidence "
       "(number of studies, sample size, preprint versus peer reviewed). Vary sentence length and keep sentences under 30 words. "
       "Avoid stock phrases such as 'underscore', 'highlight', 'collectively', 'notably', 'moreover', 'plays a crucial role', "
       "'landscape', 'delve'. Do not use em dashes. Hedge with 'suggests' or 'indicates' rather than overclaiming.")

INK, GREY, ACCENT, SOFT = "#1f2937", "#6b7280", "#3730a3", "#eef2ff"


# =============================================================== figures
def _png(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def _box(ax, cx, cy, w, h, text, fc=SOFT, ec=ACCENT, fs=9, bold=False):
    ax.add_patch(FancyBboxPatch((cx - w / 2, cy - h / 2), w, h, boxstyle="round,pad=0.02,rounding_size=0.12",
                                fc=fc, ec=ec, lw=1.1))
    ax.text(cx, cy, text, ha="center", va="center", fontsize=fs, color=INK,
            fontweight="bold" if bold else "normal", linespacing=1.3)


def _arrow(ax, x1, y1, x2, y2):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1), arrowprops=dict(arrowstyle="-|>", color=GREY, lw=1.2))


def fig_prisma(c):
    fig, ax = plt.subplots(figsize=(6.6, 6.4))
    ax.set_xlim(0, 10); ax.set_ylim(0, 12); ax.axis("off")
    steps = [(10.5, f"Records identified from\nscholarly databases\n(n = {c['identified']})"),
             (8.0, f"Records after duplicates removed\n(n = {c['after_dedup']})")]
    if c.get("capped"):
        steps.append((5.5, f"Records retained for screening\n(top {c['capped']} by abstract and citations)\n(n = {c['screened']})"))
    else:
        steps.append((5.5, f"Records screened\n(n = {c['screened']})"))
    steps.append((2.2, f"Studies included in the review\n(n = {c['included']})"))
    for y, t in steps:
        _box(ax, 4, y, 5.6, 1.6 if y > 5 else 1.5, t, bold=(y == 2.2))
    for (y1, _), (y2, _) in zip(steps, steps[1:]):
        _arrow(ax, 4, y1 - 0.85, 4, y2 + 0.85)
    _box(ax, 8.4, 3.85, 3.1, 1.5, f"Records excluded\nagainst criteria\n(n = {c['excluded']})", fc="#fef2f2", ec="#b91c1c")
    _arrow(ax, 6.8, 5.0, 7.2, 4.6)
    for y, lab in ((10.5, "Identification"), (5.5, "Screening"), (2.2, "Included")):
        ax.text(0.05, y, lab, rotation=90, va="center", ha="left", fontsize=8.5, color=GREY, fontweight="bold")
    return _png(fig)


def fig_years(years):
    ys = sorted(years)
    fig, ax = plt.subplots(figsize=(6.2, 3.2))
    ax.bar([str(y) for y in ys], [years[y] for y in ys], color=ACCENT, width=0.6)
    ax.set_xlabel("Publication year"); ax.set_ylabel("Number of studies")
    ax.yaxis.get_major_locator().set_params(integer=True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    return _png(fig)


def fig_taxonomy(cats):
    items = sorted(cats.items(), key=lambda kv: kv[1])
    fig, ax = plt.subplots(figsize=(6.4, max(2.4, 0.55 * len(items) + 1)))
    ax.barh(["\n".join(textwrap.wrap(k, 34)) for k, _ in items], [v for _, v in items], color=ACCENT, height=0.6)
    ax.set_xlabel("Number of studies")
    ax.xaxis.get_major_locator().set_params(integer=True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    return _png(fig)


def fig_contribution(prior, gaps, contrib, wrap=26, fs=8.5):
    """Prior work -> identified gaps -> proposed research direction."""
    n = max(len(prior), len(gaps), 3)
    h = 1.25 * n + 1.2
    fig, ax = plt.subplots(figsize=(7.4, max(3.6, h * 0.62)))
    ax.set_xlim(0, 12); ax.set_ylim(0, h); ax.axis("off")
    cols = [(1.9, "Prior work", prior, SOFT, ACCENT), (6.0, "Identified gaps", gaps, "#fff7ed", "#c2410c"),
            (10.1, "Proposed direction", contrib, "#ecfdf5", "#047857")]
    for cx, title, items, fc, ec in cols:
        ax.text(cx, h - 0.35, title, ha="center", fontsize=10, fontweight="bold", color=ec)
        items = items or ["(none identified)"]
        slot = (h - 1.0) / len(items)
        for i, t in enumerate(items):
            cy = h - 1.0 - slot * (i + 0.5)
            _box(ax, cx, cy, 3.5, min(slot * 0.82, 1.05), "\n".join(textwrap.wrap(t, wrap)), fc=fc, ec=ec, fs=fs)
    def ys(k):
        k = max(k, 1)
        return [h - 1.0 - (h - 1.0) / k * (i + 0.5) for i in range(k)]
    _arrow(ax, 3.75, h / 2 - 0.1, 4.25, h / 2 - 0.1)
    if len(gaps) == len(contrib) and gaps:
        for y in ys(len(gaps)):
            _arrow(ax, 7.85, y, 8.35, y)
    else:
        _arrow(ax, 7.85, h / 2 - 0.1, 8.35, h / 2 - 0.1)
    return _png(fig)


def vlm_check(png, name):
    """Ask a vision model to inspect a figure. Returns dict(ok, note) and never raises."""
    try:
        r = llm.vision_json(
            "Inspect this figure from a research paper. Reply as JSON with keys: "
            "readable (true/false: all text is fully visible, not overlapping, not cut off, not tiny), "
            "problems (short string, empty if none), description (one factual sentence of what it shows).", png)
        return dict(ok=bool(r.get("readable", True)), note=f"{r.get('description', '')} {r.get('problems', '')}".strip())
    except Exception as e:  # VLM unavailable must not stop the paper
        return dict(ok=None, note=f"skipped ({str(e)[:90]})")


# =============================================================== docx helpers
class Cites:
    """Numbers citations in order of first appearance (IEEE style) and drops any id not in the included set."""
    def __init__(self, p):
        self.p, self.order = p, []

    def num(self, pid):
        if pid not in self.order:
            self.order.append(pid)
        return self.order.index(pid) + 1

    def sub(self, text, clean=True):
        valid = set(self.p.included_ids())

        def rep(m):
            ids = [x for x in re.findall(r"P\d{3}", m.group(0)) if x in valid]
            return "[" + ", ".join(str(n) for n in sorted({self.num(i) for i in ids})) + "]" if ids else ""
        text = re.sub(r"\[\s*P\d{3}(?:\s*[,;]\s*P\d{3})*\s*\]", rep, text)
        text = re.sub(r"\bP\d{3}\b", lambda m: f"[{self.num(m.group(0))}]" if m.group(0) in valid else "", text)
        text = text.replace("\u2011", "-").replace("\u2010", "-")
        text = re.sub(r"(state-of-the-)(the-)+", r"\1", text)
        if clean:
            text = re.sub(r"\s*—\s*", ", ", text)
            text = re.sub(r"\b(\w+) \1\b", r"\1", text)
            text = re.sub(r"[*#`]+|(?<!\w)_|_(?!\w)", "", text)
            text = re.sub(r"[ \t]+([.,;])", r"\1", text)
            text = re.sub(r"[ \t]{2,}", " ", text)
        return text.strip()

    def many(self, ids):
        valid = set(self.p.included_ids())
        ns = sorted({self.num(i) for i in ids if i in valid})
        return ", ".join(f"[{n}]" for n in ns) if ns else "-"


def _set_cell_bg(cell, hexcolor):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), hexcolor)
    tcPr.append(shd)


def _page_number(par):
    run = par.add_run()
    for kind, text in (("begin", None), (None, " PAGE "), ("end", None)):
        if kind:
            el = OxmlElement("w:fldChar"); el.set(qn("w:fldCharType"), kind)
        else:
            el = OxmlElement("w:instrText"); el.set(qn("xml:space"), "preserve"); el.text = text
        run._r.append(el)


def _style_doc(doc):
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Inches(1)
    sec.top_margin = sec.bottom_margin = Inches(1)
    n = doc.styles["Normal"]
    n.font.name, n.font.size = "Times New Roman", Pt(11)
    n.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    n.paragraph_format.space_after = Pt(6)
    n.paragraph_format.line_spacing = 1.15
    for lvl, size in ((1, 14), (2, 12), (3, 11)):
        h = doc.styles[f"Heading {lvl}"]
        h.font.name, h.font.size, h.font.bold = "Times New Roman", Pt(size), True
        h.font.italic = lvl == 3
        h.font.color.rgb = RGBColor(0, 0, 0)
        h.element.rPr.rFonts.set(qn("w:ascii"), "Times New Roman")
        h.element.rPr.rFonts.set(qn("w:hAnsi"), "Times New Roman")
        for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            h.element.rPr.rFonts.attrib.pop(qn(attr), None)
        h.paragraph_format.space_before = Pt(14 if lvl == 1 else 10)
        h.paragraph_format.space_after = Pt(4)
        h.paragraph_format.keep_with_next = True
    c = doc.styles["Caption"]
    c.font.name, c.font.size, c.font.italic = "Times New Roman", Pt(9.5), False
    c.font.color.rgb = RGBColor(0, 0, 0)
    _page_number(sec.footer.paragraphs[0])
    sec.footer.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER


class Writer:
    def __init__(self, p):
        self.doc, self.c, self.p = Document(), Cites(p), p
        self.tn = self.fn = 0
        self.s1 = self.s2 = 0
        _style_doc(self.doc)

    def h(self, text, lvl=1, numbered=True):
        if not numbered:
            self.doc.add_heading(text, level=lvl)
        elif lvl == 1:
            self.s1 += 1; self.s2 = 0
            self.doc.add_heading(f"{self.s1}. {text}", level=1)
        else:
            self.s2 += 1
            self.doc.add_heading(f"{self.s1}.{self.s2} {text}", level=2)

    def para(self, text, justify=True, italic=False, size=None, bold=False, align=None):
        for chunk in [t for t in re.split(r"\n\s*\n", self.c.sub(text)) if t.strip()]:
            par = self.doc.add_paragraph()
            r = par.add_run(chunk.strip())
            r.italic, r.bold = italic, bold
            if size:
                r.font.size = Pt(size)
            par.alignment = align if align is not None else (WD_ALIGN_PARAGRAPH.JUSTIFY if justify else WD_ALIGN_PARAGRAPH.LEFT)

    def caption(self, kind, text):
        if kind == "Table":
            self.tn += 1; n = self.tn
        else:
            self.fn += 1; n = self.fn
        par = self.doc.add_paragraph(style="Caption")
        par.add_run(f"{kind} {n}. ").bold = True
        par.add_run(self.c.sub(text, clean=False))
        par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if kind == "Table":
            par.paragraph_format.keep_with_next = True
            par.paragraph_format.space_before = Pt(8)
        return n

    def table(self, caption, headers, rows, widths):
        self.caption("Table", caption)
        t = self.doc.add_table(rows=1, cols=len(headers))
        t.style, t.alignment = "Table Grid", WD_TABLE_ALIGNMENT.CENTER
        t.autofit = False
        for i, hd in enumerate(headers):
            cell = t.rows[0].cells[i]
            cell.text = ""
            r = cell.paragraphs[0].add_run(hd)
            r.bold, r.font.size = True, Pt(9)
            _set_cell_bg(cell, "E5E7EB")
        trPr = t.rows[0]._tr.get_or_add_trPr()
        hdr = OxmlElement("w:tblHeader"); hdr.set(qn("w:val"), "true"); trPr.append(hdr)
        for row in rows:
            cells = t.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = ""
                cells[i].paragraphs[0].add_run(self.c.sub(str(v), clean=False)).font.size = Pt(9)
                cells[i].paragraphs[0].paragraph_format.space_after = Pt(0)
        for i, wd in enumerate(widths):
            t.columns[i].width = Inches(wd)
        for row in t.rows:
            for i, wd in enumerate(widths):
                row.cells[i].width = Inches(wd)
        if len(rows) <= 10:
            for row in t.rows[:-1]:
                for cell in row.cells:
                    for par in cell.paragraphs:
                        par.paragraph_format.keep_with_next = True
        for row in t.rows:
            cs = OxmlElement("w:cantSplit"); cs.set(qn("w:val"), "true")
            row._tr.get_or_add_trPr().append(cs)
        self.doc.add_paragraph().paragraph_format.space_after = Pt(2)

    def figure(self, png, caption, width=5.6):
        self.doc.add_picture(io.BytesIO(png), width=Inches(width))
        pic = self.doc.paragraphs[-1]
        pic.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pic.paragraph_format.keep_with_next = True
        self.caption("Figure", caption)

    def numbered(self, items):
        for i, it in enumerate(items, 1):
            par = self.doc.add_paragraph(f"RQ{i}. {it}")
            par.paragraph_format.left_indent = Inches(0.3)


# =============================================================== content
MISSING = {"", "not stated", "not found", "not reported", "none", "n/a", "na", "unknown", "none stated", "not specified"}


def _val(v):
    """Missing information shows as an em dash, never as the words 'not stated'."""
    t = str(v if v is not None else "").strip()
    return "—" if t.lower().rstrip(".") in MISSING else t


def _brief(s, n=240):
    """Shorten at a sentence or word boundary. Never cuts a word in half."""
    s = _val(s)
    if len(s) <= n:
        return s
    out = ""
    for sent in re.split(r"(?<=[.;])\s+", s):
        if len(out) + len(sent) > n:
            break
        out += (" " if out else "") + sent
    if out:
        return out
    return s[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _join(xs):
    xs = [str(x) for x in xs if x]
    return "scholarly databases" if not xs else xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _initials(name):
    parts = name.split()
    if len(parts) < 2:
        return name
    given = " ".join("-".join(x[0].upper() + "." for x in g.split("-") if x) for g in parts[:-1] if g[0].isalpha())
    return f"{given} {parts[-1]}"


def _short(s, n):
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _author(x):
    a = x.get("authors") or []
    if not a:
        return "Unknown"
    last = a[0].split()[-1]
    return last if len(a) == 1 else f"{last} et al."


def _ref(x):
    a = x.get("authors") or []
    names = ", ".join(_initials(n) for n in a[:3]) + (", et al." if len(a) > 3 else "")
    doi = f" https://doi.org/{x['doi']}" if x.get("doi") else (f" {x['url']}" if x.get("url") else "")
    venue = f" {x['venue']}," if x.get("venue") else ""
    return f"{names or 'Unknown author'}, “{x['title'].rstrip('.')},”{venue} {x.get('year') or 'n.d.'}.{doi}"


def _digest(p, limit=260):
    out = []
    for i in p.included_ids():
        x, n = p.papers[i], p.notes.get(i, {})
        out.append(f"[{i}] {_author(x)} ({x['year']}) \"{_short(x['title'], 110)}\" | method: {_short(str(n.get('method')), limit)} | "
                   f"findings: {_short(str(n.get('findings')), limit)} | limitations: {_short(str(n.get('limitations')), limit)}")
    return "\n".join(out)


def _note_block(p, i, limit=520):
    x, n = p.papers[i], p.notes.get(i, {})
    f = lambda k: _brief(n.get(k), limit)
    results = f("key_results") if n.get("key_results") else f("findings")
    return (f"[{i}] {_author(x)} ({x['year']}) \"{x['title']}\" (source text: {n.get('basis', 'abstract')})\n"
            f"problem: {f('problem')}\nobjective: {f('objective')}\nmethod: {f('method')}\n"
            f"data: {f('dataset_or_sample')}\nresults: {results}\nlimitations: {f('limitations')}\nfuture work: {f('future_work')}")


def _fallback_summary(p, i):
    n = p.notes.get(i, {})
    parts = [_val(n.get(k)) for k in ("problem", "method", "key_results" if n.get("key_results") else "findings", "limitations")]
    return " ".join(t.rstrip(".") + "." for t in parts if t != "—") or "No details were available for this study."


def _status(x):
    v = (x.get("venue") or "").lower()
    return "Preprint" if (not v or any(k in v for k in ("arxiv", "preprint", "ssrn", "biorxiv", "medrxiv", "research square"))) else "Published"


def appraise(p, progress=lambda m: None):
    """Critical appraisal per study: design, strength of evidence, main limitation."""
    inc, out = p.included_ids(), {}
    for k in range(0, len(inc), 8):
        chunk = inc[k:k + 8]
        progress(f"Appraising the evidence quality ({k + 1}-{k + len(chunk)} of {len(inc)})")
        try:
            res = llm.complete_json(SYS, f"""Critically appraise each study below as a methodologist would.
For each return: design (study type in max 6 words, e.g. 'benchmark construction and evaluation'),
strength (exactly one of High, Moderate, Low) judged on size and coverage of the data, number of models or settings tested,
whether results are quantified, and whether the design supports the claims,
main_limitation (specific to this study, max 18 words; write 'Not reported' if nothing can be said).
Return a JSON list of objects {{"id": "P001", "design": "...", "strength": "...", "main_limitation": "..."}}.
Studies:
{chr(10).join(_note_block(p, i) for i in chunk)}""", 2500)
        except Exception:
            res = []
        for r in res if isinstance(res, list) else []:
            if isinstance(r, dict) and r.get("id"):
                out[r["id"]] = r
    return out


def study_reviews(p, cats, progress=lambda m: None):
    """One paragraph per included study, grouped by taxonomy category."""
    inc, seen, groups = p.included_ids(), set(), []
    for x in cats:
        ids = [q for q in x.get("paper_ids", []) if q in inc and q not in seen]
        seen.update(ids)
        if ids:
            groups.append((x.get("category", ""), ids))
    rest = [i for i in inc if i not in seen]
    if rest:
        groups.append(("Other studies", rest))
    out = []
    for name, ids in groups:
        got = {}
        for k in range(0, len(ids), 4):
            chunk = ids[k:k + 4]
            progress(f"Reviewing studies in '{name}' ({k + 1}-{k + len(chunk)} of {len(ids)})")
            try:
                res = llm.complete_json(SYS, f"""Write a compact summary paragraph for EACH study below (70-100 words each): the problem, the method and data,
the main results (keep exact numbers from the notes), and one closing sentence judging how far the results can be trusted.
Leave out anything marked 'not stated'.
Do not compare studies, and do not include citations or ids inside the text.
Return a JSON list of objects {{"id": "P001", "summary": "..."}} in the same order.
Studies:
{chr(10).join(_note_block(p, i) for i in chunk)}""", 4000)
            except Exception:
                res = []
            for r in res if isinstance(res, list) else []:
                if isinstance(r, dict) and r.get("summary"):
                    got[r.get("id")] = r["summary"]
        out.append((name, [(i, got.get(i) or _fallback_summary(p, i)) for i in ids]))
    return out


def _text(name, prompt, tokens, fallback=None):
    """LLM call that never silently returns an empty section."""
    for t in (tokens, tokens * 2):
        try:
            out = llm.complete(SYS, prompt, t)
        except Exception as e:
            if "rate" in str(e).lower():
                raise
            out = ""
        if len((out or "").split()) >= 10:
            return out
    if fallback:
        return fallback
    raise RuntimeError(f"The model returned an empty {name}. Try again, or pick a different model in the sidebar.")


def build_docx(p: Project, progress=lambda m: None, use_vlm=True, author="Author Name", affiliation="Affiliation"):
    """Returns (docx_bytes, report_lines, title)."""
    report = []
    inc = p.included_ids()
    if not inc:
        raise ValueError("No included papers.")
    syn, c = p.synthesis or {}, agents.counts(p)
    digest = _digest(p)
    rt = "systematic literature review" if p.research_type == "SLR" else "literature review"
    years = collections.Counter(p.papers[i]["year"] for i in inc if p.papers[i].get("year"))
    y0, y1 = (min(years), max(years)) if years else ("n/a", "n/a")
    peak = years.most_common(1)[0] if years else ("n/a", 0)

    # ---- short labels + title (one LLM call, small JSON) ----
    progress("Writing title and figure labels...")
    cats = syn.get("taxonomy", [])[:5]
    gaps = syn.get("gaps", [])[:4]
    try:
        lab = llm.complete_json(SYS, f"""Problem: {p.problem}
Prior-work categories: {[x.get('category') for x in cats]}
Gaps: {[x.get('gap') for x in gaps]}
Return JSON: title (a {rt} title, max 16 words),
gap_labels (same count and order as the gaps, each max 8 words),
direction_labels (exactly {len(gaps)} future research directions, direction k answering gap k, each max 9 words).""", 900)
    except Exception:
        lab = {}
    title = _short(lab.get("title") or f"A {rt.title()} of {p.topic or p.problem}", 160)
    cat_l = [x.get("category", "") for x in cats]
    gap_l = (lab.get("gap_labels") or [_short(x.get("gap", ""), 60) for x in gaps])[: len(gaps)]
    dir_l = (lab.get("direction_labels") or [])[: len(gaps)]

    # ---- prose sections (LLM, grounded) ----
    progress("Appraising the evidence quality...")
    appr = appraise(p, progress)
    n_pre = sum(1 for i in inc if _status(p.papers[i]) == "Preprint")
    evid = "\n".join(f"[{i}] status: {_status(p.papers[i])}; design: {_val(appr.get(i, {}).get('design'))}; "
                     f"evidence strength: {_val(appr.get(i, {}).get('strength'))}; limitation: {_val(appr.get(i, {}).get('main_limitation'))}"
                     for i in inc)
    progress("Writing introduction...")
    intro = _text("introduction", f"""Write the Introduction (3 paragraphs, about 330 words) of a {rt} on: "{p.problem}".
Paragraph 1: why the topic matters and what is at stake. Paragraph 2: what is already known in general terms and where the
literature is fragmented, which motivates a structured review. Paragraph 3: the aim, the research questions {p.research_questions},
and what this review contributes.
Do NOT report results or numbers from the included studies; that belongs in the Results section.
Background on the studies (for topic context only):
{digest}""", 1500)
    progress("Synthesising findings by research question...")
    rq_ans = llm.complete_json(SYS, f"""Write an analytical answer for EACH research question (170-250 words, two paragraphs separated by a blank line).
Paragraph 1 starts with the direct answer in one sentence, then compares what the studies found: where they agree, where they
differ, and why (differences in data, models, metrics or design) or 'cannot be determined'.
Paragraph 2 evaluates the strength of the evidence using the appraisal (number of studies, evidence strength, preprints) and states
what cannot be concluded. Never go through the studies one by one; every paragraph must draw on at least two studies.
If fewer than three studies bear on a question, say the evidence is thin.
Research questions: {p.research_questions}
Taxonomy: {[ (x.get('category'), x.get('paper_ids')) for x in cats ]}
Appraisal:
{evid}
Studies:
{digest}
Return a JSON list of objects {{"rq": "...", "analysis": "..."}} in the same order.""", 4500)
    progress("Writing discussion...")
    disc = _text("discussion", f"""Write the Discussion (4 paragraphs, about 420 words) as an argument, not a summary.
1) Principal findings and what they mean when taken together. 2) Why results differ between studies, using only differences visible in
the studies (data, models, metrics, design) and the contradictions {syn.get('contradictions', [])}; say so when no explanation is possible.
3) How reliable the evidence base is: number of studies ({len(inc)}), {n_pre} preprints, the appraisal below, and the limits of this review.
4) Implications for researchers and practice, tied to the gaps {[g.get('gap') for g in gaps]}.
Appraisal:
{evid}
Studies:
{digest}""", 2000)
    progress("Writing conclusion...")
    concl = _text("conclusion", f"""Write the Conclusion (2 paragraphs, about 200 words): answer each research question {p.research_questions} in one sentence
each, then state how strong the evidence is. Then write one paragraph beginning "Future work" with specific research directions
that follow from the gaps {[g.get('gap') for g in gaps]}. Do not repeat numbers already given in Results.
Studies:
{digest}""", 1200)
    progress("Writing abstract...")
    abstract = _text("abstract", f"""Write a structured abstract (one paragraph, 170-210 words) covering background, objective,
method (a {rt} using {', '.join(p.sources_used) or 'scholarly databases'}, {c['identified']} records, {c['included']} included),
main findings and conclusion. Do not use citations. Describe screening only as screening against the stated eligibility criteria; do not mention criteria that are not listed. Base findings only on this evidence:
{digest}
Taxonomy: {[x.get('category') for x in cats]}. Gaps: {[g.get('gap') for g in gaps]}.""", 900,
        fallback=(f"This {rt} examines {p.topic or p.problem}. Searches of {_join(p.sources_used)} identified {c['identified']} records, "
                  f"of which {c['included']} studies met the inclusion criteria. The studies were grouped into "
                  f"{len(cats)} categories ({_join([x.get('category') for x in cats])}). "
                  f"Key gaps include: {'; '.join(str(g.get('gap', '')).rstrip('.') for g in gaps[:3])}."))

    reviews = study_reviews(p, syn.get("taxonomy", []), progress)
    n_full = sum(1 for i in inc if p.notes.get(i, {}).get("basis") == "full text")

    # ---- figures (+ optional VLM inspection) ----
    progress("Drawing figures...")
    figs = {"prisma": fig_prisma(c)}
    big = len(inc) >= 8
    if big and len(years) >= 3:
        figs["years"] = fig_years(years)
    cat_counts = {(cat_l[i] if i < len(cat_l) else x.get("category", "")):
                  len([q for q in x.get("paper_ids", []) if q in inc]) for i, x in enumerate(cats)}
    if big and cat_counts:
        figs["taxonomy"] = fig_taxonomy(cat_counts)
    figs["contribution"] = fig_contribution(cat_l, gap_l, dir_l)
    if use_vlm:
        for name in list(figs):
            progress(f"Vision model checking figure: {name}...")
            r = vlm_check(figs[name], name)
            if r["ok"] is False and name == "contribution":
                figs[name] = fig_contribution(cat_l, gap_l, dir_l, wrap=20, fs=7.5)   # re-layout once
                r2 = vlm_check(figs[name], name)
                r = dict(ok=r2["ok"], note="re-laid out after a layout problem; " + r2["note"])
            report.append(f"Figure '{name}': " + ("OK" if r["ok"] else "PROBLEM" if r["ok"] is False else "not checked") +
                          f" - {r['note']}")
    else:
        report.append("Vision check was turned off.")

    # ---- assemble the document ----
    progress("Assembling Word document...")
    w = Writer(p)
    t = w.doc.add_paragraph(); t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tr = t.add_run(title); tr.bold, tr.font.size = True, Pt(17)
    a = w.doc.add_paragraph(); a.alignment = WD_ALIGN_PARAGRAPH.CENTER
    a.add_run(f"{' '.join(author.split())}\n{' '.join(affiliation.split())}").italic = True
    w.h("Abstract", 1, numbered=False)
    w.para(abstract)
    k = w.doc.add_paragraph(); k.paragraph_format.space_after = Pt(8)
    k.add_run("Keywords: ").bold = True
    k.add_run(", ".join((p.keywords or [])[:7]))

    w.h("Introduction")
    w.para(intro)

    w.h("Review methodology")
    w.h("Research questions", 2)
    w.para(f"This {rt} was guided by the following research questions:", justify=False)
    w.numbered(p.research_questions)
    w.h("Search strategy", 2)
    w.para(f"Searches covered {_join(p.sources_used)} for publications from {p.year_from} onwards. "
           f"The queries in Table {w.tn + 1} were run on each database, retrieving {c['identified']} records in total.")
    w.table("Search queries used.", ["#", "Query"], [[i, q] for i, q in enumerate(p.queries, 1)], [0.4, 6.0])
    w.h("Eligibility criteria", 2)
    w.para(f"Studies were screened against the inclusion and exclusion criteria in Table {w.tn + 1}.")
    n = max(len(p.inclusion), len(p.exclusion))
    w.table("Inclusion and exclusion criteria.", ["Inclusion criteria", "Exclusion criteria"],
            [[(p.inclusion + [""] * n)[i], (p.exclusion + [""] * n)[i]] for i in range(n)], [3.2, 3.2])
    w.h("Study selection", 2)
    cap_txt = (f" The set was then limited to the {c['capped']} records with abstracts and the highest citation counts." if c.get("capped") else "")
    exc = c["excluded"]
    w.para(f"After removing duplicates, {c['after_dedup']} of the {c['identified']} retrieved records remained.{cap_txt} "
           f"In total, {c['screened']} records were screened on title and abstract by an LLM-assisted screening agent that recorded "
           f"a relevance score and a reason for every decision. The researcher reviewed these decisions and could override any of them "
           f"before analysis. Of the screened records, {exc} {'was' if exc == 1 else 'were'} excluded, leaving "
           f"{c['included']} included {'study' if c['included'] == 1 else 'studies'}. The selection process is shown in Figure {w.fn + 1}.")
    w.figure(figs["prisma"], "PRISMA-style flow diagram of the study selection process.", 4.8)
    w.h("Data extraction and synthesis", 2)
    w.para("For each included study the following were extracted: problem addressed, method, dataset or sample, main findings and "
           "limitations. Studies were then grouped into a taxonomy by approach, compared across a common set of attributes, and "
           "examined for gaps and contradictions. "
           + (f"Extraction used the full text where an open-access version was available ({n_full} of {len(inc)} studies) "
              f"and the title and abstract for the rest." if n_full else "Extraction used the title and abstract of each study."))

    w.h("Results")
    w.h("Overview of included studies", 2)
    if y0 == y1:
        span = f"were all published in {y0}"
    elif peak[1] > 1:
        span = f"were published between {y0} and {y1}; the largest number ({peak[1]}) appeared in {peak[0]}"
    else:
        span = f"were published between {y0} and {y1}, with no more than one study in any single year"
    w.para(f"The {len(inc)} included studies {span}."
           + (f" Their distribution by year is shown in Figure {w.fn + 1}." if "years" in figs else ""))
    if "years" in figs:
        w.figure(figs["years"], "Number of included studies by publication year.", 4.9)
    w.h("Taxonomy of approaches", 2)
    if cats:
        w.para(f"The studies fall into {len(cats)} groups, summarised in Table {w.tn + 1}"
               + (f" and Figure {w.fn + 1}." if "taxonomy" in figs else "."))
        w.table("Taxonomy of the included studies.", ["Category", "Description", "Studies"],
                [[x.get("category", ""), _brief(x.get("description", ""), 260), w.c.many(x.get("paper_ids", []))] for x in cats],
                [1.6, 3.7, 1.1])
        if "taxonomy" in figs:
            w.figure(figs["taxonomy"], "Number of included studies per category.", 5.0)
    if syn.get("themes"):
        w.h("Themes", 2)
        w.table("Themes identified across the studies.", ["Theme", "Definition", "Studies"],
                [[x.get("theme", ""), _brief(x.get("definition", ""), 260), w.c.many(x.get("paper_ids", []))] for x in syn["themes"]],
                [1.6, 3.7, 1.1])
    w.h("Characteristics of included studies", 2)
    rows = []
    for i in inc:
        x, nn = p.papers[i], p.notes.get(i, {})
        rows.append([w.c.many([i]), f"{_author(x)} ({x['year']})", _val(x.get("venue")), _brief(nn.get("dataset_or_sample"), 200)])
    if all(r[3] == "—" for r in rows):      # nothing stated in any abstract: drop the empty column
        w.para(f"Table {w.tn + 1} lists the publication venue of each included study.")
        w.table("Characteristics of the included studies.", ["Ref.", "Study", "Year", "Venue"],
                [[r[0], r[1].split(" (")[0], r[1].split("(")[-1].rstrip(")"), r[2]] for r in rows], [0.5, 1.8, 0.7, 3.4])
    else:
        w.para(f"Table {w.tn + 1} lists the publication venue and the data or sample used in each included study.")
        w.table("Characteristics of the included studies.", ["Ref.", "Study", "Venue", "Dataset or sample"], rows, [0.5, 1.3, 2.0, 2.6])
    w.h("Critical appraisal of included studies", 2)
    w.para(f"Table {w.tn + 1} appraises the design and reliability of each study. Evidence strength reflects the size and coverage of the "
           f"data, the number of models or settings tested, whether results are quantified, and whether the design supports the claims. "
           f"{n_pre} of the {len(inc)} studies are preprints.")
    w.table("Critical appraisal of the included studies.", ["Ref.", "Design", "Status", "Evidence", "Main limitation"],
            [[w.c.many([i]), _val(appr.get(i, {}).get("design")), _status(p.papers[i]), _val(appr.get(i, {}).get("strength")),
              _brief(appr.get(i, {}).get("main_limitation"), 160)] for i in inc], [0.5, 1.7, 0.8, 0.8, 2.6])
    w.h("Synthesis of findings by research question", 2)
    for i, item in enumerate(rq_ans if isinstance(rq_ans, list) else [], 1):
        q = p.research_questions[i - 1] if i <= len(p.research_questions) else item.get("rq", "")
        w.para(f"RQ{i}. {q}", justify=False, bold=True)
        w.para(item.get("analysis") or item.get("answer", ""))
    comp = syn.get("comparison") or []
    if comp:
        w.h("Comparative analysis", 2)
        has_lim = any(_val(x.get("limitation")) != "—" for x in comp)
        heads = ["Ref.", "Approach", "Key finding"] + (["Limitation"] if has_lim else [])
        widths = [0.5, 2.6, 3.3] if not has_lim else [0.5, 1.8, 2.1, 2.0]
        w.para(f"Table {w.tn + 1} compares the approaches and their main findings.")
        w.table("Comparison of approaches.", heads,
                [[w.c.many([x.get("paper_id", "")]), _brief(x.get("approach"), 230), _brief(x.get("key_finding"), 230)]
                 + ([_brief(x.get("limitation"), 200)] if has_lim else []) for x in comp], widths)

    w.h("Discussion")
    w.para(disc)
    w.h("Research gaps", 2)
    if gaps:
        w.para(f"Table {w.tn + 1} lists the gaps identified, with the studies that evidence them. Figure {w.fn + 1} relates the "
               f"existing approaches to these gaps and to the research directions they suggest.")
        w.table("Research gaps identified in the literature.", ["Gap", "Supporting studies"],
                [[x.get("gap", ""), w.c.many(x.get("evidence_paper_ids", []))] for x in gaps], [5.0, 1.4])
    w.figure(figs["contribution"], "Research contribution map: existing approaches, identified gaps and proposed research directions.", 6.1)

    w.h("Threats to validity")
    w.para("Several limitations apply. "
           + (f"{n_pre} of the {len(inc)} included studies are preprints that may not have been peer reviewed, which weakens the "
              f"evidence base. " if n_pre else "")
           + ("Studies without an open-access version were read from their abstracts only, so details reported only in the body of "
              "those papers may be missing. " if n_full else
              "Data were extracted from titles and abstracts rather than full texts, so details reported only in the body of a paper "
              "may be missing. ")
           + "Screening was LLM-assisted and, although reviewed by the researcher, may carry model error. "
           f"Coverage is limited to {_join(p.sources_used)}"
           + (f", and the screened set was capped at {c['capped']} records" if c.get("capped") else "") +
           ", so relevant studies indexed elsewhere or using different terminology may have been missed.")

    w.h("Conclusion and future work")
    w.para(concl)

    w.h("References", 1, numbered=False)
    for pid in inc:           # uncited-but-included studies are still listed
        w.c.num(pid)
    for n_, pid in enumerate(w.c.order, 1):
        par = w.doc.add_paragraph(f"[{n_}] {_ref(p.papers[pid])}")
        par.paragraph_format.left_indent = Inches(0.4)
        par.paragraph_format.first_line_indent = Inches(-0.4)
        for r in par.runs:
            r.font.size = Pt(10)

    w.doc.add_page_break()
    w.h("Appendix A. Summaries of included studies", 1, numbered=False)
    w.para("Each entry gives the problem, method, main results and a short judgement on reliability. The analysis across studies is in Section 3.")
    for cat_name, items in reviews:
        w.doc.add_heading(cat_name, level=3)
        for pid, text in items:
            x = p.papers[pid]
            par = w.doc.add_paragraph()
            par.add_run(f"{_author(x)} ({x.get('year') or 'n.d.'}) {w.c.many([pid])}. ").bold = True
            par.add_run(w.c.sub(text))
            par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    buf = io.BytesIO()
    w.doc.save(buf)
    return buf.getvalue(), report, title