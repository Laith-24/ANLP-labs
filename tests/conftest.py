"""Optional reproducible evidence output for submission runs."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest


def pytest_addoption(parser):
    parser.addoption("--evidence-dir", default=None, help="Save test outcomes and selected graph/tool traces")


def pytest_configure(config):
    destination = config.getoption("--evidence-dir")
    if destination:
        # Tests may change cwd; all evidence belongs to the invocation directory.
        config.option.evidence_dir = str((Path(config.invocation_params.dir) / destination).resolve())


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    destination = item.config.getoption("--evidence-dir")
    if destination and report.when == "call":
        folder = Path(destination)
        folder.mkdir(parents=True, exist_ok=True)
        record = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": "test_result",
                  "test": item.nodeid, "outcome": report.outcome, "duration_seconds": round(report.duration, 3)}
        with (folder / "checks.jsonl").open("a", encoding="utf-8") as output:
            output.write(json.dumps(record) + "\n")
