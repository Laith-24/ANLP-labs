"""Deterministic technical corpus with controlled late-page exhaustive mentions."""
import json
from pathlib import Path

from lab1.workspace import Workspace, digest

GROUPS = ["audit", "retrieval", "storage", "agents", "operations"]
SUBJECTS = {
    "audit": ("Retention audit", "A frozen retention review must inspect every source part before claiming full coverage."),
    "retrieval": ("Retrieval engineering", "Inverted indexes locate exact terms; semantic vectors retrieve paraphrases rather than guarantee enumeration."),
    "storage": ("Durable checkpoint storage", "A persisted thread can recover conversation progress after a worker process exits."),
    "agents": ("Idempotent agent execution", "A graph checkpoint does not make a separately published external side effect exactly once."),
    "operations": ("Service recovery", "Finite retries and durable reservations prevent a restart from resetting the resource budget."),
}


def document(number, group):
    title, premise = SUBJECTS[group]
    lines = [f"# {title} case {number:02d}\n", premise + "\n", f"This is an original synthetic technical case, not a measured production benchmark. Case reference CASE-{number:03d}.\n"]
    mentions = []
    for section in range(1, 9):
        heading = ["Purpose", "Failure boundary", "Stable identity", "Recovery", "Resource policy", "Evidence", "Tradeoff", "Final limitation"][section - 1]
        if group == "storage" and number == 17 and section == 3:
            heading = "Recovery contract TXN-042"
        lines.append(f"\n## {heading}\n")
        if group == "audit" and section in (2, 5, 8):
            code = f"LIMIT-A{number:02d}-{section}"
            text = f"{code}: case {number:02d} requires checking source section {section}; a first-page or top-ranked sample cannot establish complete coverage."
            lines.append(text + "\n")
            mentions.append({"code": code, "quote": text, "line": sum(part.count("\n") for part in lines)})
        elif group == "storage" and number == 17 and section == 3:
            lines.append("TXN-042: reserve the document UUID before publishing excerpt records.\n")
        elif section == 2:
            lines.append(f"A crash after operation {number + section} can leave the file move committed while the remote index update remains uncertain.\n")
        elif section == 3:
            lines.append("Document identity is a persisted UUID; moving the path must preserve that identity and the source byte hash.\n")
        elif section == 4:
            lines.append("Resume from durable checkpoints and reconcile operation keys before retrying an uncertain external write.\n")
        elif section == 5:
            lines.append("Reserve input and output tokens before each model call; a restart retains cumulative spending.\n")
        elif section == 6:
            lines.append("A substantive claim needs exact source text with document ID, fragment ID and inclusive line references.\n")
        elif section == 7:
            lines.append("Semantic ranking is useful for discovery but can exclude weakly scored records; exhaustive review therefore reads every frozen source part.\n")
        elif section == 8:
            lines.append(f"Limitation: this case assumes immutable source versions and a finite corpus; replacement and deletion require a separate version policy ({group}).\n")
        else:
            lines.append(premise + "\n")
    return "".join(lines), mentions


def prepare(root: Path):
    ws = Workspace(root)
    initial = ws.path("input/lab3_initial")
    arrivals = ws.path("arrivals/lab3_new")
    initial.mkdir(parents=True, exist_ok=True)
    arrivals.mkdir(parents=True, exist_ok=True)
    controls = {"initial_documents": [], "new_documents": [], "expected_audit_mentions": [],
                "exact_control": {"code": "TXN-042", "original_path": "input/lab3_initial/note_17.md"},
                "semantic_query": "recover a conversation after the worker is killed"}
    for number in range(1, 43):
        group = GROUPS[(number - 1) // 8] if number <= 40 else ("storage" if number == 41 else "retrieval")
        text, mentions = document(number, group)
        folder = initial if number <= 40 else arrivals
        path = folder / f"note_{number:02d}.md"
        if path.exists():
            raise FileExistsError("Refusing to overwrite fixture " + ws.relative(path))
        path.write_text(text, encoding="utf-8")
        item = {"original_path": ws.relative(path), "expected_category": group, "hash": digest(path.read_bytes()), "title": text.splitlines()[0][2:]}
        controls["initial_documents" if number <= 40 else "new_documents"].append(item)
        controls["expected_audit_mentions"] += [{**mention, "original_path": item["original_path"]} for mention in mentions]
    ws.path("lab3_controls.json").write_text(json.dumps(controls, indent=2) + "\n", encoding="utf-8")
    return {"initial": 40, "new": 2, "expected_audit_mentions": len(controls["expected_audit_mentions"])}


if __name__ == "__main__":
    print(json.dumps(prepare(Path.cwd())))
