"""Shared state: the single object every agent reads from and writes to."""
from dataclasses import dataclass, field, asdict
import json

RESEARCH_TYPES = ["SLR", "Qualitative", "Empirical / experimental", "Survey / review", "Other"]


@dataclass
class Project:
    problem: str = ""
    research_type: str = "SLR"
    # Intake output (approved at gate 1)
    topic: str = ""
    keywords: list = field(default_factory=list)
    queries: list = field(default_factory=list)
    research_questions: list = field(default_factory=list)
    inclusion: list = field(default_factory=list)
    exclusion: list = field(default_factory=list)
    year_from: int = 2015
    sources_used: list = field(default_factory=list)
    # Discovery / screening
    papers: dict = field(default_factory=dict)      # id -> paper dict
    log: list = field(default_factory=list)         # audit trail (PRISMA counts etc.)
    decisions: dict = field(default_factory=dict)   # id -> {score, include, reason}
    # Extraction / synthesis / outputs
    notes: dict = field(default_factory=dict)       # id -> structured notes
    synthesis: dict = field(default_factory=dict)
    figure_mermaid: str = ""
    related_work: str = ""
    interview_guide: str = ""
    stage: str = "new"   # new -> intake_done -> discovered -> screened -> extracted -> synthesized -> done

    def note(self, msg):
        self.log.append(msg)

    def included_ids(self):
        return [i for i, d in self.decisions.items() if d.get("include")]

    def to_json(self):
        return json.dumps(asdict(self), indent=2, default=str)

    @classmethod
    def from_json(cls, s):
        return cls(**json.loads(s))
