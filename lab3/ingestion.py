"""Agent decisions over inspected inputs, with actual Lab 1 moves and MCP indexing."""
import json
from pathlib import Path

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from lab1.workspace import digest


class DocumentPlan(BaseModel):
    source: str
    destination: str
    title: str
    description: str = Field(min_length=10, max_length=500)
    summary: str = Field(min_length=15, max_length=1400)


class Ingestion:
    def __init__(self, harness, baseline):
        self.h = harness
        self.db, self.task_id, self.rpc = harness.db, harness.task_id, harness.rpc
        self.ws = baseline.workspace
        self.move_tool = next(tool for tool in baseline.tools if tool.name == "move")

    def tools(self):
        @tool
        def inspect_inputs() -> dict:
            """Inspect content of the next four allowed incoming files. Preview is source text, not filename classification; full files remain readable with cat/head/tail."""
            state = self.db.get(self.task_id)["state"]
            pending = [item for item in state["ingestion_inputs"] if item["source"] not in state.get("ingested", {})]
            results = []
            for item in pending[:4]:
                source = item["source"]
                moved = state.get("moved_inputs", {}).get(source)
                path = moved["destination"] if moved else source
                raw = self.ws.path(path).read_bytes()
                if digest(raw) != item["hash"]:
                    raise ValueError("Incoming source changed after task creation.")
                text = raw.decode("utf-8")
                artifact = self.db.artifact(text, "ingestion_source")
                results.append({"source": source, "text_preview": text[:300], "source_artifact_id": artifact["artifact_id"]})
            self.db.state(self.task_id, inspected=[item["source"] for item in results])
            return {"remaining": len(pending), "documents": results}

        @tool
        async def ingest_batch(plans: list[DocumentPlan]) -> dict:
            """For up to four inspected files, apply content-dependent folder/summary choices, call the actual Lab 1 move tool, then publish complete L1/L2 through MCP."""
            if not 1 <= len(plans) <= 4:
                raise ValueError("Choose 1–4 inspected documents.")
            results = []
            for plan in plans:
                state = self.db.get(self.task_id)["state"]
                expected = next((item for item in state["ingestion_inputs"] if item["source"] == plan.source), None)
                if not expected or plan.source not in state.get("inspected", []):
                    raise ValueError("Inspect the allowed source before organizing it.")
                if plan.source in state.get("ingested", {}):
                    results.append(state["ingested"][plan.source])
                    continue
                # The model may choose a topic folder. Preserve the original
                # basename deterministically instead of turning that folder into
                # a regular file and blocking future arrivals.
                destination = Path(plan.destination)
                if not destination.suffix:
                    plan.destination = (destination / Path(plan.source).name).as_posix()
                elif destination.name != Path(plan.source).name:
                    raise ValueError("Preserve the original incoming filename in the destination")
                if not self.ws.path(plan.destination).is_relative_to(self.ws.path("data/lab3")):
                    raise ValueError("Lab 3 documents must be organized inside data/lab3.")
                moved = state.get("moved_inputs", {}).get(plan.source)
                if moved:
                    document_id = moved["document_id"]
                else:
                    # Same unchanged input imported before: reuse its ID, do not
                    # copy/move or create a second document/excerpt version.
                    existing = self.h.corpus.imported(plan.source, expected["hash"])
                    if existing:
                        document_id = existing["document_id"]
                        result = {"document_id": document_id, "status": "unchanged", "current_path": existing["current_path"]}
                        self.db.update(self.task_id, lambda row: row["state"].setdefault("ingested", {}).update({plan.source: result}))
                        results.append(result)
                        continue
                    self.db.charge(self.task_id, "tools")
                    result = await self.move_tool.ainvoke({"source": plan.source, "destination": plan.destination})
                    self.h.trace.emit("lab1_ingestion_move", task_id=self.task_id, source=plan.source,
                                      destination=plan.destination, result=result)
                    if not result.get("ok"):
                        raise ValueError(str(result.get("error")))
                    document_id = result["data"]["document"]["document_id"]
                    moved = {"destination": plan.destination, "document_id": document_id}
                    self.db.update(self.task_id, lambda row: row["state"].setdefault("moved_inputs", {}).update({plan.source: moved}))
                self.db.charge(self.task_id, "tools")
                result = await self.rpc.call("corpus_upsert", document_id=document_id, title=plan.title,
                                             description=plan.description, summary=plan.summary)
                self.db.update(self.task_id, lambda row: row["state"].setdefault("ingested", {}).update({plan.source: result}))
                results.append(result)
            return {"documents": results, "note": "All source text was fragmented and embedded, not selected excerpts only."}

        return [inspect_inputs, ingest_batch]
