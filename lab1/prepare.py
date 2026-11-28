"""Copy immutable fixtures into a fresh workspace without overwriting user files."""
import argparse
import json
import shutil
from pathlib import Path

from .config import PROJECT, workspace_root
from .workspace import Workspace, digest


def prepare(root: Path, group: str = "initial"):
    workspace = Workspace(root)
    fixtures = PROJECT / "fixtures" / group
    files = sorted(p for p in fixtures.rglob("*") if p.is_file())
    targets = [(source, workspace.path("input/" + source.relative_to(fixtures).as_posix())) for source in files]
    for _, target in targets:
        if target.exists():
            raise FileExistsError("Fixture target already exists; use a fresh workspace rather than overwrite files.")
    if group == "initial" and (workspace.catalog()["documents"] or any(workspace.path("data").rglob("*"))):
        raise ValueError("Initial preparation requires an empty data folder and catalog. Use a fresh workspace.")
    for source, target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    return [{"original_path": "input/" + source.relative_to(fixtures).as_posix(),
             "content_hash": digest(source.read_bytes()), "size": source.stat().st_size} for source, _ in targets]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--new", action="store_true", help="Add the two new files during an existing CLI session")
    parser.add_argument("--workspace", type=Path)
    args = parser.parse_args()
    manifest = prepare(args.workspace or workspace_root(), "new" if args.new else "initial")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
