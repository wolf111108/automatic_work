"""Business dependency graph, independent of n8n and provider implementations."""

from dataclasses import dataclass


@dataclass(frozen=True)
class StageSpec:
    stage_id: str
    artifact_type: str
    role: str
    dependencies: tuple[str, ...]
    protocol: str


_SPECS = [
    ("RunBrief", "Planner", (), "00-strategy"),
    ("ResearchBundle", "Researcher", ("WF00",), "01-research"),
    ("VerifiedDossier", "Verifier", ("WF00", "WF01"), "02-verification"),
    ("ScriptPackage", "Editor", ("WF00", "WF02"), "03-script"),
    ("VisualBundle", "VisualProducer", ("WF00", "WF03"), "04-visuals"),
    ("AudioBundle", "AudioProducer", ("WF00", "WF03"), "05-audio"),
    ("RenderPackage", "Assembler", ("WF00", "WF03", "WF04", "WF05"), "06-editing"),
    (
        "ReleaseDecision",
        "QualityGate",
        ("WF00", "WF02", "WF03", "WF04", "WF05", "WF06"),
        "07-quality",
    ),
    ("PublishReceipt", "Publisher", ("WF00", "WF06", "WF07"), "08-publishing"),
    ("PerformanceReport", "Analyst", ("WF08",), "09-analytics"),
    ("LearningProposal", "LearningAgent", ("WF09",), "10-learning"),
    ("ArchiveRecord", "Archivist", (), "11-archive"),
]
STAGES = {
    f"WF{i:02d}": StageSpec(f"WF{i:02d}", kind, role, deps, f"protocols/workflows/{path}.md")
    for i, (kind, role, deps, path) in enumerate(_SPECS)
}


def descendants(stage_id: str) -> set[str]:
    affected = {stage_id}
    while True:
        expanded = affected | {
            s.stage_id for s in STAGES.values() if affected.intersection(s.dependencies)
        }
        if expanded == affected:
            return affected - {stage_id}
        affected = expanded
