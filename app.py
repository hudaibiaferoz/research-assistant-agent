import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from ra import agents, llm, orchestrator, paper
from ra.state import Project, RESEARCH_TYPES
from ra.sources import SOURCES

st.set_page_config(page_title="Research Assistant Agent", page_icon="🔬", layout="wide")

st.markdown("""
<style>
#MainMenu, footer, header [data-testid="stToolbar"] {visibility: hidden;}
.block-container {max-width: 1100px; padding-top: 2rem; padding-bottom: 4rem;}
.hero h1 {font-size: 2.1rem; font-weight: 700; margin: 0; letter-spacing: -0.02em;}
.hero p {color: #6b7280; margin: .25rem 0 1.4rem; font-size: 1.02rem;}
.stepper {display: flex; gap: 8px; margin: 0 0 1.6rem;}
.step {flex: 1; padding: 10px 14px; border-radius: 10px; background: rgba(120,120,140,.10);
       font-size: .9rem; color: #6b7280; border: 1px solid transparent;}
.step b {display: block; font-size: .72rem; letter-spacing: .06em; text-transform: uppercase; opacity: .8;}
.step.done {background: rgba(16,185,129,.12); color: #047857;}
.step.now {background: rgba(79,70,229,.12); color: #4338ca; border-color: rgba(79,70,229,.45); font-weight: 600;}
[data-testid="stMetric"] {background: rgba(120,120,140,.08); padding: 14px 16px; border-radius: 12px;}
[data-testid="stMetricLabel"] {opacity: .75;}
div[data-testid="stVerticalBlockBorderWrapper"] {border-radius: 14px;}
.stButton > button[kind="primary"] {border-radius: 10px; padding: .55rem 1.4rem; font-weight: 600;}
.hint {color: #6b7280; font-size: .9rem; margin-bottom: .6rem;}
</style>
""", unsafe_allow_html=True)

if "p" not in st.session_state:
    st.session_state.p = Project()
p: Project = st.session_state.p

STEPS = [("Describe", ["new"]), ("Plan", ["intake_done"]),
         ("Review", ["discovered", "screened"]), ("Results", ["extracted", "synthesized", "done"])]


def stepper():
    cur = next(i for i, (_, st_) in enumerate(STEPS) if p.stage in st_)
    html = '<div class="stepper">'
    for i, (name, _) in enumerate(STEPS):
        cls = "done" if i < cur else "now" if i == cur else ""
        mark = "✓" if i < cur else f"Step {i + 1}"
        html += f'<div class="step {cls}"><b>{mark}</b>{name}</div>'
    st.markdown(html + "</div>", unsafe_allow_html=True)


def mermaid(code, height=420):
    html = f"""<pre class="mermaid" style="text-align:center">{code}</pre>
<script type="module">import m from 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs';
m.initialize({{startOnLoad:true, theme:'neutral'}});</script>"""
    if hasattr(st, "iframe"):
        st.iframe(html, height=height)
    else:
        components.html(html, height=height, scrolling=True)


def run_with_status(label, fn):
    with st.status(label, expanded=True) as s:
        fn(lambda m: s.write(m))
        s.update(label="Done", state="complete", expanded=False)


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.markdown("### Settings")
    with st.expander("AI model", expanded=True):
        prov = st.selectbox("Provider", ["groq", "gemini", "openrouter", "claude"],
                            format_func=lambda x: {"groq": "Groq (free)", "gemini": "Gemini (free)",
                                                   "openrouter": "OpenRouter (free models)",
                                                   "claude": "Claude (paid)"}[x])
        model = st.text_input("Model", llm.MODELS[prov])
        key = st.text_input("API key", type="password",
                            help="Groq: console.groq.com/keys · Gemini: aistudio.google.com · "
                                 "OpenRouter: openrouter.ai/keys · Claude: console.anthropic.com")
        use_vlm = st.checkbox("Check figures with a vision model", True,
                              help="A vision-language model looks at each figure and flags unreadable ones.")
        vmodel = st.text_input("Vision model", llm.VISION_MODELS.get(prov, ""),
                               help="Leave blank to reuse the main model (Gemini and Claude can see images). "
                                    "Groq/OpenRouter need a vision-capable model name.")
        llm.configure(provider=prov, api_key=key or None, model=model, vision_model=vmodel)
    with st.expander("Search", expanded=False):
        srcs = st.multiselect("Sources", list(SOURCES), default=list(SOURCES))
        max_papers = st.number_input("Max papers to keep", min_value=10, max_value=300, value=10, step=5,
                                     help="Between 10 and 300. More papers give a fuller review but take longer and use more of the free API limit.")
        per_q = st.slider("Results per query", 3, 50, 5)
        chase = st.checkbox("Citation chasing", False)
        use_ft = st.checkbox("Read full text (open-access PDFs)", True,
                             help="Much better summaries. Paywalled papers fall back to the abstract. Slower.")
    with st.expander("Project", expanded=False):
        st.download_button("Save project", p.to_json(), "project.json", width="stretch")
        up = st.file_uploader("Load project", type="json")
        if up:
            st.session_state.p = Project.from_json(up.read().decode())
            st.session_state.pop("paper", None)
            st.rerun()
        if st.button("Start over", width="stretch"):
            st.session_state.p = Project()
            st.session_state.pop("paper", None)
            st.rerun()

# ------------------------------------------------------------------ header
st.markdown('<div class="hero"><h1>🔬 Research Assistant Agent</h1>'
            '<p>From a problem statement to screened papers, a gap analysis and a contribution figure.</p></div>',
            unsafe_allow_html=True)
stepper()

# ------------------------------------------------------------------ step 1
if p.stage == "new":
    with st.container(border=True):
        p.problem = st.text_area("What do you want to research?", p.problem, height=130,
                                 placeholder="e.g. Hallucination in large language models: causes and mitigation")
        c1, c2 = st.columns([2, 1])
        p.research_type = c1.selectbox("Research type", RESEARCH_TYPES, RESEARCH_TYPES.index(p.research_type))
        p.year_from = c2.number_input("Papers from year", 1990, 2026, p.year_from)
        if st.button("Create search plan", type="primary", disabled=not p.problem.strip()):
            with st.spinner("Intake agent is reading your problem statement..."):
                orchestrator.run_step(p)
            st.rerun()

# ------------------------------------------------------------------ gate 1
elif p.stage == "intake_done":
    st.markdown("#### Review the search plan")
    st.markdown('<div class="hint">The Intake agent drafted this. Edit anything, one item per line, '
                'then approve.</div>', unsafe_allow_html=True)
    lines = lambda xs: "\n".join(xs)
    split = lambda s: [x.strip() for x in s.splitlines() if x.strip()]
    with st.container(border=True):
        l, r = st.columns(2)
        p.research_questions = split(l.text_area("Research questions", lines(p.research_questions), height=170))
        p.queries = split(r.text_area("Search queries", lines(p.queries), height=170))
    with st.container(border=True):
        l, r = st.columns(2)
        p.inclusion = split(l.text_area("Include papers that…", lines(p.inclusion), height=150))
        p.exclusion = split(r.text_area("Exclude papers that…", lines(p.exclusion), height=150))
    with st.expander("Keywords"):
        p.keywords = split(st.text_area("Keywords", lines(p.keywords), label_visibility="collapsed"))
    if st.button("Approve and search", type="primary", disabled=not srcs):
        def go(progress):
            orchestrator.run_step(p, sources=srcs, progress=progress, per_query=per_q,
                                  chase=chase, max_papers=int(max_papers))
            progress("Screening papers against your criteria...")
            orchestrator.run_step(p, progress=progress)
        run_with_status("Searching and screening...", go)
        st.rerun()

# ------------------------------------------------------------------ gate 2
elif p.stage == "screened":
    st.markdown("#### Review the paper set")
    st.markdown('<div class="hint">Tick the papers you want to keep. Every decision and its reason '
                'is saved in the log.</div>', unsafe_allow_html=True)
    df = pd.DataFrame(agents.papers_table(p))[["include", "id", "score", "title", "year", "reason", "citations"]]
    df = df.sort_values("score", ascending=False)
    edited = st.data_editor(df, hide_index=True, width="stretch",
                            disabled=[c for c in df.columns if c != "include"],
                            column_config={"include": st.column_config.CheckboxColumn("Keep", width="small"),
                                           "score": st.column_config.ProgressColumn("Relevance", min_value=0, max_value=10),
                                           "title": st.column_config.TextColumn(width="large"),
                                           "reason": st.column_config.TextColumn(width="large")})
    for _, row in edited.iterrows():
        p.decisions[row["id"]]["include"] = bool(row["include"])
    m1, m2, m3 = st.columns(3)
    m1.metric("Papers found", len(p.papers))
    m2.metric("Kept", len(p.included_ids()))
    m3.metric("Excluded", len(p.papers) - len(p.included_ids()))
    if st.button("Analyse these papers", type="primary", disabled=not p.included_ids()):
        def go(progress):
            for label in ("Extracting notes...", "Finding gaps and building taxonomy...",
                          "Writing figure and related work..."):
                progress(label)
                orchestrator.run_step(p, progress=progress, fulltext=use_ft)
        run_with_status("Analysing...", go)
        st.rerun()

# ------------------------------------------------------------------ results
elif p.stage == "done":
    table = pd.DataFrame(agents.papers_table(p))
    s = p.synthesis
    m = st.columns(4)
    m[0].metric("Papers found", len(p.papers))
    m[1].metric("Included", len(p.included_ids()))
    m[2].metric("Gaps found", len(s.get("gaps", [])))
    m[3].metric("Categories", len(s.get("taxonomy", [])))
    with st.container(border=True):
        left, right = st.columns([3, 2])
        left.markdown("**Full paper**  \nGenerates a complete, formatted manuscript (abstract, methodology, results with tables "
                      "and figures, discussion, references) as a Word file.")
        author = right.text_input("Author name", "Author Name")
        affil = right.text_input("Affiliation", "Affiliation")
        if left.button("Generate paper (.docx)", type="primary"):
            def go(progress):
                data, report, title = paper.build_docx(p, progress=progress, use_vlm=use_vlm, author=author, affiliation=affil)
                st.session_state["paper"] = dict(data=data, report=report, title=title)
            try:
                run_with_status("Writing the paper...", go)
            except Exception as e:
                st.error(f"Paper generation failed: {e}")
        pr = st.session_state.get("paper")
        if pr:
            left.success(f"Ready: {pr['title']}")
            left.download_button("Download Word document", pr["data"], "research_paper.docx",
                                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            with left.expander("Figure checks (vision model)"):
                for line in pr["report"]:
                    st.write("• " + line)
    st.write("")
    t = st.tabs(["Gaps & taxonomy", "Contribution figure", "Related work", "Papers", "PRISMA", "Export", "Log"])
    with t[0]:
        for title, k in (("Research gaps", "gaps"), ("Taxonomy", "taxonomy"),
                         ("Contradictions", "contradictions"), ("Themes", "themes")):
            if s.get(k):
                st.markdown(f"##### {title}")
                st.dataframe(pd.DataFrame(s[k]), width="stretch", hide_index=True)
        if s.get("comparison"):
            st.markdown("##### Comparison matrix")
            st.dataframe(pd.DataFrame(s["comparison"]), width="stretch", hide_index=True)
    with t[1]:
        mermaid(p.figure_mermaid)
        with st.expander("Edit figure source (Mermaid)"):
            p.figure_mermaid = st.text_area("Mermaid", p.figure_mermaid, height=200, label_visibility="collapsed")
    with t[2]:
        st.markdown(p.related_work)
        if p.interview_guide:
            st.divider()
            st.markdown("##### Interview guide")
            st.markdown(p.interview_guide)
    with t[3]:
        st.dataframe(table[table.include].drop(columns=["include"]), width="stretch", hide_index=True)
    with t[4]:
        mermaid(agents.prisma_mermaid(p), 400)
    with t[5]:
        c = st.columns(4)
        c[0].download_button("BibTeX", agents.bibtex(p), "references.bib", width="stretch")
        c[1].download_button("Papers (CSV)", table.to_csv(index=False), "papers.csv", width="stretch")
        c[2].download_button("Related work", p.related_work, "related_work.md", width="stretch")
        c[3].download_button("Figure (Mermaid)", p.figure_mermaid, "contribution.mmd", width="stretch")
    with t[6]:
        for line in p.log:
            st.write("• " + line)
