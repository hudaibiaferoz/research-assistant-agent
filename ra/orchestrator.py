"""Supervisor: decides the next step from project state and pauses at human gates."""
from . import agents
from .state import Project

# stage -> (next action name, is a human gate required before it?)
PLAN = {
    "new": ("intake", False),
    "intake_done": ("discovery", True),     # GATE 1: approve keywords / RQs / criteria
    "discovered": ("screening", False),
    "screened": ("extraction", True),       # GATE 2: approve final paper set
    "extracted": ("synthesis", False),
    "synthesized": ("outputs", False),
}


def next_step(p: Project):
    return PLAN.get(p.stage)


def run_step(p: Project, sources=("OpenAlex", "Semantic Scholar", "arXiv", "CrossRef"),
             progress=lambda m: None, **kw):
    step = next_step(p)
    if not step:
        return None
    name = step[0]
    if name == "intake":
        agents.intake_agent(p)
    elif name == "discovery":
        agents.discovery_agent(p, list(sources), progress=progress,
                               **{k: v for k, v in kw.items() if k in ("per_query", "chase", "max_papers")})
    elif name == "screening":
        agents.screening_agent(p, progress=progress)
    elif name == "extraction":
        agents.extraction_agent(p, fulltext=kw.get("fulltext", False), progress=progress)
    elif name == "synthesis":
        agents.synthesis_agent(p)
    elif name == "outputs":
        agents.output_agents(p)
    # Reflection: if discovery found too little, tell the human instead of silently continuing.
    if name == "discovery" and len(p.papers) < 15:
        p.note("Reflection: fewer than 15 papers found. Consider broadening keywords or sources.")
    return name
