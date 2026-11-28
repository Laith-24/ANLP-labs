"""Prepare a small original corpus without changing Lab 3's frozen demonstration."""
import json
import shutil
from pathlib import Path

from lab1.config import PROJECT
from lab1.workspace import Workspace, digest

CASES = [
    ("checkpoint.md", "Durable checkpoint recovery", "storage", "A persisted thread recovers conversation progress after a worker process exits.", "Persist checkpoints before acknowledging a completed processing step."),
    ("identity.md", "Idempotent external publication", "agents", "A graph checkpoint does not make a separately published external side effect exactly once.", "Reserve a stable operation key and reconcile uncertain index writes before retry."),
    ("audit.md", "Retention audit coverage", "audit", "A retention audit must inspect every source part in its frozen scope.", "An absent first-page match does not prove that later pages contain no limitation."),
    ("retrieval.md", "Semantic search navigation", "retrieval", "Semantic vectors help discover paraphrases, while literal grep preserves exact code matching.", "Open original L2 text before citing a search hit or an L1 summary."),
    ("arrival_retry.md", "Service recovery after a timeout", "operations", "A timed-out publication can have committed remotely even when the client saw no response.", "A retry must reuse the operation identity and inspect the destination state."),
    ("arrival_checkpoint.md", "Checkpoint resource accounting", "storage", "Restarting a checkpointed task retains its cumulative model and tool spending.", "Reserve input and output tokens before each model request, including compaction."),
    ("growth_solar.md", "Solar energy forecasting", "solar", "Cloud cover changes photovoltaic output, so solar forecasts require irradiance observations.", "Evaluate solar forecasts on future time periods rather than shuffled observations."),
]


def prepare(root):
    ws = Workspace(root)
    fixtures = PROJECT / "fixtures" / "lab4"
    fixtures.mkdir(exist_ok=True)
    manifest = []
    for index, (filename, title, topic, claim, policy) in enumerate(CASES):
        text = f"# {title}\nOriginal synthetic teaching note; not a measured production result.\n\n## Purpose\n{claim}\n\n## Method\n{policy}\n\n## Limitation\nThis example assumes a finite immutable source set; version replacement needs a separate policy.\n"
        raw = text.encode()
        path = fixtures / filename
        path.write_bytes(raw)
        manifest.append({"file": filename, "topic": topic, "hash": digest(raw), "control_quote": claim,
                         "phase": "initial" if index < 4 else ("arrival" if index < 6 else "growth")})
    output = ws.path("lab4_results")
    output.mkdir(exist_ok=True)
    (output / "input_manifest.json").write_text(json.dumps(manifest, indent=2)+"\n")
    cache = ws.path(".corpus/model_cache")
    if not cache.exists() and (PROJECT / "workspace/.corpus/model_cache").exists():
        cache.parent.mkdir(exist_ok=True)
        shutil.copytree(PROJECT / "workspace/.corpus/model_cache", cache)
        shutil.copyfile(PROJECT / "workspace/.corpus/embedding_lock.json", ws.path(".corpus/embedding_lock.json"))
    return manifest


if __name__ == "__main__":
    print(json.dumps(prepare(Path.cwd()), indent=2))
