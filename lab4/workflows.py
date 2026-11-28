"""Deterministic coordination only; all external work happens in Activities."""
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

RETRY = RetryPolicy(initial_interval=timedelta(seconds=2), maximum_interval=timedelta(seconds=10), maximum_attempts=3)


@workflow.defn
class IngestionWorkflow:
    @workflow.run
    async def run(self, request: dict) -> dict:
        request = {**request, "key": workflow.info().workflow_id}
        prepared = await workflow.execute_activity("prepare_ingestion", request, start_to_close_timeout=timedelta(seconds=30), retry_policy=RETRY)
        return await workflow.execute_activity("run_ingestion", {**request, **prepared},
                                               start_to_close_timeout=timedelta(minutes=20), schedule_to_close_timeout=timedelta(minutes=45),
                                               heartbeat_timeout=timedelta(seconds=12), retry_policy=RETRY)


@workflow.defn
class TopicWorkflow:
    @workflow.run
    async def run(self, request: dict) -> dict:
        request = {**request, "key": workflow.info().workflow_id, "period": workflow.now().isoformat()}
        prepared = await workflow.execute_activity("prepare_topics", request, start_to_close_timeout=timedelta(seconds=30), retry_policy=RETRY)
        try:
            await workflow.execute_activity("analyze_topics", {**request, **prepared},
                                            start_to_close_timeout=timedelta(minutes=20), schedule_to_close_timeout=timedelta(minutes=45),
                                            heartbeat_timeout=timedelta(seconds=12), retry_policy=RETRY)
        except ActivityError:
            # Finite infrastructure retries exhausted: publish explicit omissions,
            # never silently mark the frozen scope complete.
            pass
        return await workflow.execute_activity("publish_topics", {**request, **prepared},
                                               start_to_close_timeout=timedelta(seconds=45), retry_policy=RETRY)
