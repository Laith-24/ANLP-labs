"""Rebuild report navigation from immutable exported L0 metadata and source files."""
import argparse
import json
from pathlib import Path

from lab3.corpus import Corpus


def restore(root, manifest, corpus_id):
    corpus = Corpus(root, corpus_id)
    try:
        record = json.loads(manifest.read_text())
        with corpus.lock:
            for report in record["reports"]:
                from lab1.workspace import digest
                if digest(corpus.ws.path(report["current_path"]).read_bytes()) != report["content_hash"]:
                    raise ValueError("Report bytes differ from the fixed manifest")
                with corpus.connect() as db:
                    db.execute("INSERT OR REPLACE INTO corpus_reports VALUES(?,?,?,?)",
                               (report["document_id"], corpus_id, report["period"], json.dumps(report)))
            return corpus.write_l0()
    finally:
        corpus.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("lab4_results/l0.json"))
    parser.add_argument("--corpus-id", default="lab4_demo")
    args = parser.parse_args()
    result = restore(Path.cwd(), args.manifest, args.corpus_id)
    print(json.dumps({"sources": len(result["documents"]), "reports": len(result["reports"]), "latest_report": result["latest_report"]}))
