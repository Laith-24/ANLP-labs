"""Context upper-bound estimator and pre-reserved model requests."""
import asyncio
import json
import time

from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage
from pydantic import PrivateAttr

from .state import Limits, StopTask


def input_estimate(messages, schemas=None):
    # Deliberately conservative for the Qwen byte-fallback tokenizer: one token
    # per UTF-8 byte plus role/envelope overhead and a 15% estimation margin.
    serialized = json.dumps([m.model_dump(mode="json", exclude_none=True) for m in messages], ensure_ascii=False, default=str)
    serialized += json.dumps(schemas or [], ensure_ascii=False, default=str)
    return int((len(serialized.encode("utf-8")) + 32 * len(messages)) * 1.15) + 256


class MeteredChat(ChatOpenAI):
    _db = PrivateAttr()
    _task_id = PrivateAttr()
    _trace = PrivateAttr()
    _window = PrivateAttr()
    _kind = PrivateAttr(default="agent")

    def attach(self, db, task_id, trace, window, kind="agent"):
        self._db, self._task_id, self._trace, self._window, self._kind = db, task_id, trace, window, kind
        return self

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if not any(isinstance(message, HumanMessage) for message in messages):
            messages = list(messages)
            messages.insert(1 if messages and messages[0].type == "system" else 0,
                            HumanMessage(content=self._db.get(self._task_id)["state"]["goal"]))
        limits = Limits(**self._db.check(self._task_id)["limits"])
        estimated = input_estimate(messages, kwargs.get("tools"))
        reservation = estimated + (self.max_tokens or limits.output_tokens)
        if reservation > min(self._window, limits.working_context):
            raise StopTask("Model input + output reservation exceeds working/actual context", "paused")
        for attempt in range(limits.retries + 1):
            key = self._db.reserve(self._task_id, reservation, self._kind)
            self._trace.emit("llm_reserved", task_id=self._task_id, kind=self._kind, input_estimate=estimated,
                             output_reservation=self.max_tokens, actual_window=self._window,
                             working_window=limits.working_context, reservation=key, attempt=attempt)
            started = time.monotonic()
            try:
                result = await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
                usage = result.generations[0].message.usage_metadata or {}
                actual = usage.get("total_tokens")
                self._db.reconcile(key, actual)
                self._trace.emit("llm_usage", task_id=self._task_id, kind=self._kind, usage=usage,
                                 seconds=round(time.monotonic() - started, 3), reservation=key)
                if usage.get("input_tokens", 0) > estimated:
                    raise StopTask("Observed input usage exceeds estimator; increase margin before continuing", "paused")
                return result
            except StopTask:
                raise
            except BaseException as exc:
                # Failed/uncertain requests are charged at the full reservation.
                self._db.reconcile(key, failed=True)
                self._trace.emit("llm_error", task_id=self._task_id, error_type=type(exc).__name__, attempt=attempt)
                if not isinstance(exc, Exception) or attempt == limits.retries:
                    raise
                await asyncio.sleep(0.2 * (2 ** attempt))
