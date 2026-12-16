# Research Assistant Agent

A multi-agent system that takes a research problem statement and produces a screened set of papers, per-study
reviews, a gap analysis, a research contribution figure, and a complete formatted literature-review paper (Word .docx).
Built with Python and Streamlit for an Agentic AI course.

## What it does

1. **Intake**: you enter a problem statement and a research type (SLR, qualitative, empirical, survey). The agent proposes keywords, Boolean search queries, research questions and inclusion/exclusion criteria.
2. **Human checkpoint 1**: you edit and approve the search plan.
3. **Discovery**: searches OpenAlex, Semantic Scholar, arXiv and CrossRef, removes duplicates, and can chase citations.
4. **Screening**: an LLM scores each paper against your criteria and logs a reason for every decision.
5. **Human checkpoint 2**: you tick or untick papers to set the final set.
6. **Extraction**: structured notes per paper (problem, method, data, results, limitations, future work), read from the open-access full text when available, otherwise from the abstract.
7. **Synthesis**: taxonomy, comparison matrix, research gaps, contradictions (and themes for qualitative work).
8. **Paper agent**: writes the full paper as a Word document (abstract, introduction, methodology, results with a detailed review of every study, discussion, threats to validity, conclusion, numbered references) with tables, a PRISMA flow diagram, charts and a contribution map. A vision-language model can inspect each figure.

Exports: Word paper, BibTeX, CSV, Mermaid figure, and a saved project (JSON).

## Architecture

```
app.py               Streamlit UI and the two human approval gates
ra/orchestrator.py   Supervisor: chooses the next agent from the project state
ra/agents.py         Intake, Discovery, Screening, Extraction, Synthesis, Output agents, BibTeX/PRISMA helpers
ra/paper.py          Paper agent: builds the formatted .docx, figures and per-study reviews
ra/fulltext.py       Downloads open-access PDFs and extracts the key passages
ra/sources.py        Tools layer: OpenAlex, Semantic Scholar, arXiv, CrossRef, citation chasing
ra/llm.py            LLM wrapper (Groq, Gemini, OpenRouter, Claude), retries, throttling, vision calls
ra/state.py          Shared project state, saved and loaded as JSON
```

Pattern: supervisor with specialist agents sharing one state object, with human-in-the-loop gates.

## Grounding and guardrails

- Counts, tables, methodology text and references are generated from data, not by the LLM.
- Every citation the LLM writes is checked against the included papers; invalid ones are removed.
- Every screening decision is logged with a reason; PRISMA numbers are read back from that log.
- Missing information is shown as an em dash, never invented.

## Setup

```
pip install -r requirements.txt
streamlit run app.py
```

Open http://localhost:8501, pick a provider in the sidebar and paste an API key.

| Provider | Cost | Key from |
|---|---|---|
| Groq | free tier | console.groq.com/keys |
| Gemini | free tier (not available in every region) | aistudio.google.com |
| OpenRouter | free models | openrouter.ai/keys |
| Claude | paid | console.anthropic.com |

Keys are used only for the running session and are never saved to the project file. You can also set
`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` or `ANTHROPIC_API_KEY` as environment variables.
Never commit a key to the repository.

## Deploy

See `DEPLOY.md` (Streamlit Community Cloud, free).

## Limitations

- Many papers are paywalled; those are reviewed from the abstract only, and the paper states how many were read in full.
- LLM output can contain errors. Check the generated paper against the source papers before using it.
- Free API tiers are rate-limited, so large runs (30+ papers) take several minutes.
- Search covers only the four listed databases.

## Roadmap

Novelty checker, reviewer-style critique, chat with the collected papers, Unpaywall lookup for more full texts.
