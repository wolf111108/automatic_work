"""Per-call budget authorization and crash-safe provider intent tracking.

An adapter may catch an exception, but cannot erase its durable cost/outcome.
No remote provider idempotency is assumed. Only a saved response can be replayed.
"""

import hashlib
import json
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, replace
from decimal import ROUND_CEILING, Decimal

from .contracts import BlobRef, utcnow
from .errors import WorkflowError
from .providers import ChatResponse, ChatUsage, ProviderCallError
from .storage import canonical_bytes


class MeteredProvider:
    def __init__(self, provider, ledger, store, config):
        self.provider = provider
        self.ledger, self.store, self.config = ledger, store, config
        self.name, self.model = provider.name, provider.model
        self.version = provider.version
        self._task = ContextVar(f"provider-task-{id(self)}", default=None)

    @contextmanager
    def bind(self, request):
        token = self._task.set((request, time.monotonic()))
        try:
            yield
        finally:
            self._task.reset(token)

    def _reserve_amount(self, chat):
        if self.name == "stub":
            return 0  # Reserved test-only provider; never selected as a paid service.
        price = self.config.llm_prices.get(self.model)
        if price is None:
            raise WorkflowError(
                "E_PRICING_UNCONFIGURED", "Register a current price before paid calls"
            )
        # Bytes plus framing is a conservative upper estimate for the supported text API.
        # Unmodeled provider surcharges are still fully recorded as overruns.
        size = sum(len(m.content.encode("utf-8")) for m in chat.messages()) + 512
        estimate = (
            Decimal(size) * Decimal(str(price["input"]))
            + Decimal(chat.max_tokens) * Decimal(str(price["output"]))
        ) / 1000
        return max(
            self.config.call_reservation_minor,
            int(estimate.to_integral_value(rounding=ROUND_CEILING)),
            1,
        )

    def complete(self, chat):
        context = self._task.get()
        if context is None:
            raise WorkflowError("E_CALL_CONTEXT", "Provider call has no active authorized task")
        req, started = context
        if "generate_paid" not in req.allowed_side_effects:
            raise WorkflowError("E_CAPABILITY_UNCONFIGURED", "Model access was not granted")
        if not chat.request_key:
            raise WorkflowError("E_IDEMPOTENCY", "Every model call requires a stable request key")
        snapshot = self.ledger.snapshot(req.run_id)
        if snapshot["stopped"] or utcnow() >= req.deadline_at:
            raise WorkflowError("E_STOPPED", "No further calls after stop/deadline")
        remaining = min(
            (req.deadline_at - utcnow()).total_seconds(),
            self.config.tool_max_seconds - (time.monotonic() - started),
        )
        if remaining <= 0:
            raise WorkflowError("E_CALL_LIMIT", "Stage time budget exhausted")
        chat = replace(
            chat,
            max_tokens=min(chat.max_tokens, self.config.max_output_tokens),
            timeout_seconds=min(chat.timeout_seconds, self.config.call_timeout_seconds, remaining),
        )
        input_bytes = sum(len(m.content.encode("utf-8")) for m in chat.messages())
        if input_bytes > self.config.max_input_bytes:
            raise WorkflowError("E_INPUT_LIMIT", "Model input exceeds the configured byte limit")
        amount = self._reserve_amount(chat)
        if amount > req.max_cost.amount_minor:
            raise WorkflowError("E_BUDGET", "Call upper reservation exceeds task authorization")
        fingerprint = hashlib.sha256(
            canonical_bytes(
                {
                    "prompt": chat.prompt_digest(),
                    "provider": self.name,
                    "model": self.model,
                    "runtime": self.config.snapshot(),
                }
            )
        ).hexdigest()
        key = f"{req.task_id}:{chat.request_key}"
        cached = self.ledger.begin_provider_call(
            req, key, fingerprint, amount, self.name, self.model, chat.prompt_digest()
        )
        if cached:
            ref = BlobRef.model_validate(cached)
            raw = json.loads(self.store.read(ref.uri, ref.sha256))
            raw["usage"] = ChatUsage(**raw["usage"])
            return ChatResponse(**raw)
        try:
            response = self.provider.complete(chat)
            if not isinstance(response, ChatResponse):
                raise ProviderCallError("Provider returned an invalid response")
            if (
                not response.usage.complete
                or type(response.cost_minor) is not int
                or response.cost_minor < 0
                or response.cost_status == "unknown"
            ):
                response.cost_minor, response.cost_status = None, "unknown"
            ref = self.store.blob(canonical_bytes(asdict(response)))
        except WorkflowError as exc:
            # Only explicit rejection proves this POST produced no model output.
            if exc.code == "E_PROVIDER_REJECTED":
                self.ledger.finish_provider_call(key, rejected=True)
            else:
                self.ledger.finish_provider_call(key)
            raise
        except BaseException:
            # Persist uncertainty even when an adapter swallows the exception.
            self.ledger.finish_provider_call(key)
            raise
        self.ledger.finish_provider_call(key, response, ref.model_dump(mode="json"))
        if response.cost_status == "unknown":
            raise ProviderCallError("Provider cost is unknown; reconcile before continuing")
        return response
