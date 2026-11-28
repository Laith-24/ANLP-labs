"""Run one bounded Activity at a time, keeping local LLM/SQLite resource use finite."""
import asyncio
import os
from datetime import timedelta
from pathlib import Path

from temporalio.client import Client
from temporalio.worker import Worker

from .activities import prepare_ingestion, prepare_topics, run_ingestion, analyze_topics, publish_topics
from .workflows import IngestionWorkflow, TopicWorkflow


async def main():
    client = await Client.connect(os.getenv("TEMPORAL_ADDRESS", "localhost:7233"))
    async with Worker(client, task_queue=os.getenv("TEMPORAL_TASK_QUEUE", "itmo-lab4"),
                      workflows=[IngestionWorkflow, TopicWorkflow],
                      activities=[prepare_ingestion, prepare_topics, run_ingestion, analyze_topics, publish_topics],
                      max_concurrent_activities=1, graceful_shutdown_timeout=timedelta(seconds=10)):
        print(f"Worker ready; root={Path.cwd()}", flush=True)
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
