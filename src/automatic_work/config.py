"""Runtime configuration separating the fixture baseline from the draft mode.

fixture (default) keeps the v0.2.0 offline behaviour byte-for-byte: zero cost,
zero side effects, no network. draft additionally allows the read-only public
fetch capability and explicitly authorized paid model calls. Publishing stays
closed in every environment this process can configure.
"""

import json
import math
import os
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

FIXTURE = "fixture"
DRAFT = "draft"
ENVIRONMENTS = (FIXTURE, DRAFT)

# Read-only public access and explicitly approved paid generation. Publishing is
# never granted by configuration; it requires a separate audited release gate.
DRAFT_ALLOWED_EFFECTS = ("fetch_public", "generate_paid")

# No bundled price is treated as current authorization. Operators register rates.
_DEFAULT_LLM_PRICES = {}


def _split_env_list(value: str) -> list[str]:
    return [item.strip().lower() for item in value.split(",") if item.strip()]


@dataclass
class RuntimeConfig:
    environment: str = FIXTURE
    research_mode: str = "fixture"  # fixture | real (per-stage switching)
    verification_mode: str = "fixture"
    script_mode: str = "fixture"
    llm_provider: str = "stub"  # stub | deepseek
    llm_model: str = "stub-scripted"
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key_env: str = "DEEPSEEK_API_KEY"
    llm_prices: dict[str, dict[str, int]] = field(default_factory=lambda: dict(_DEFAULT_LLM_PRICES))
    call_timeout_seconds: float = 60.0
    max_output_tokens: int = 2048
    max_input_bytes: int = 65536
    # Explicit upper reservation per call; also compared to a conservative token estimate.
    call_reservation_minor: int = 10
    # Operator-maintained exact host policies. Never populated from a model or page.
    source_policies: dict = field(default_factory=dict)
    # Example: {"publisher.org": {"source_type":"primary", "origin_group_id":"org-x",
    # "single_source_basis":"official-announcement", "scope":"release announcements",
    # "single_source_kinds":["event","attribution"], "path_prefix":"/news/"}}

    # Paid-call budget guard rails (integer CNY minor units).
    content_budget_minor: int = 0
    daily_budget_minor: int = 0
    # Restricted agent tool loop limits.
    tool_max_calls: int = 6
    tool_max_cost_minor: int = 50
    tool_max_seconds: float = 120.0
    # Read-only network policy: public internet allowed unless an allowlist is set.
    fetch_enabled: bool = True
    domain_allowlist: list[str] = field(default_factory=list)
    fetch_timeout_seconds: float = 15.0
    fetch_max_bytes: int = 2_000_000

    @property
    def is_draft(self) -> bool:
        return self.environment == DRAFT

    def validate(self) -> "RuntimeConfig":
        if self.environment not in ENVIRONMENTS:
            raise ValueError(f"Unknown environment: {self.environment}")
        for name in ("research_mode", "verification_mode", "script_mode"):
            if getattr(self, name) not in ("fixture", "real"):
                raise ValueError(f"{name} must be 'fixture' or 'real'")
        if self.environment == FIXTURE and any(
            getattr(self, name) == "real"
            for name in ("research_mode", "verification_mode", "script_mode")
        ):
            raise ValueError("Real stage modes require environment=draft")
        if self.llm_provider not in ("stub", "deepseek"):
            raise ValueError(f"Unknown llm_provider: {self.llm_provider}")
        for name in (
            "content_budget_minor",
            "daily_budget_minor",
            "tool_max_calls",
            "tool_max_cost_minor",
            "max_output_tokens",
            "max_input_bytes",
            "call_reservation_minor",
        ):
            if type(getattr(self, name)) is not int or getattr(self, name) < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        if self.tool_max_seconds <= 0 or self.call_timeout_seconds <= 0:
            raise ValueError("Timeouts must be positive")
        if self.fetch_timeout_seconds <= 0 or self.fetch_max_bytes <= 0:
            raise ValueError("Fetch limits must be positive")
        if not self.max_output_tokens or not self.max_input_bytes:
            raise ValueError("Model token/byte limits must be positive")
        if not isinstance(self.llm_prices, dict):
            raise ValueError("llm_prices must be a model-keyed object")
        for timeout in (
            self.tool_max_seconds,
            self.call_timeout_seconds,
            self.fetch_timeout_seconds,
        ):
            if not math.isfinite(timeout):
                raise ValueError("Timeouts must be finite")
        for price in self.llm_prices.values():
            if not isinstance(price, dict) or not {"input", "output"} <= set(price):
                raise ValueError("Each price needs input/output minor units per 1000 tokens")
            for rate in (price["input"], price["output"]):
                try:
                    value = Decimal(str(rate))
                except InvalidOperation as exc:
                    raise ValueError("Invalid rate") from exc
                if not value.is_finite() or value < 0:
                    raise ValueError("Rates must be finite and nonnegative")
        if not isinstance(self.source_policies, dict):
            raise ValueError("source_policies must be a host-keyed object")
        for host, policy in self.source_policies.items():
            if not isinstance(policy, dict) or host != host.lower() or "/" in host:
                raise ValueError("Source policy keys must be lower-case exact host names")
            if policy.get("source_type", "report") not in (
                "primary",
                "research",
                "report",
                "repost",
                "user_content",
            ):
                raise ValueError("Invalid configured source type")
            if not policy.get("origin_group_id"):
                raise ValueError("Registered sources need an explicit origin group")
            if not isinstance(policy.get("single_source_kinds", []), list):
                raise ValueError("single_source_kinds must be a list")
        parsed = urlparse(self.llm_base_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Model endpoint must be HTTPS without embedded credentials")
        return self

    def snapshot(self) -> dict:
        """Credential *names*, never values. Persist all behavior-affecting settings."""
        return asdict(self)

    def allowed_effects_for(self, effects: tuple[str, ...]) -> tuple[str, ...]:
        """Filter requested effects down to what this environment grants.

        Publishing or unknown effects are dropped here and must lead to a
        capability block upstream, never to silent execution.
        """
        if not self.is_draft:
            return ()
        return tuple(e for e in effects if e in DRAFT_ALLOWED_EFFECTS)


def from_env(environ=None) -> RuntimeConfig:
    env = os.environ if environ is None else environ

    def get(name: str, default: str) -> str:
        return env.get(name) or default

    research = get("AW_RESEARCH_MODE", "fixture")
    verification = get("AW_VERIFICATION_MODE", "fixture")
    script = get("AW_SCRIPT_MODE", "fixture")
    environment = get(
        "AW_ENVIRONMENT",
        DRAFT if research == "real" or verification == "real" or script == "real" else FIXTURE,
    )
    allowlist_raw = env.get("AW_DOMAIN_ALLOWLIST", "")
    cfg = RuntimeConfig(
        environment=environment,
        research_mode=research,
        verification_mode=verification,
        script_mode=script,
        llm_provider=get("AW_LLM_PROVIDER", "stub"),
        llm_model=get(
            "AW_LLM_MODEL",
            "deepseek-chat" if env.get("AW_LLM_PROVIDER") == "deepseek" else "stub-scripted",
        ),
        llm_base_url=get("AW_LLM_BASE_URL", "https://api.deepseek.com/v1"),
        llm_api_key_env=get("AW_LLM_API_KEY_ENV", "DEEPSEEK_API_KEY"),
        llm_prices=json.loads(get("AW_LLM_PRICES_JSON", "{}")),
        source_policies=json.loads(get("AW_SOURCE_POLICIES_JSON", "{}")),
        call_timeout_seconds=float(get("AW_CALL_TIMEOUT_SECONDS", "60")),
        max_output_tokens=int(get("AW_MAX_OUTPUT_TOKENS", "2048")),
        max_input_bytes=int(get("AW_MAX_INPUT_BYTES", "65536")),
        call_reservation_minor=int(get("AW_CALL_RESERVATION_MINOR", "10")),
        content_budget_minor=int(get("AW_CONTENT_BUDGET_MINOR", "0")),
        daily_budget_minor=int(get("AW_DAILY_BUDGET_MINOR", "0")),
        tool_max_calls=int(get("AW_TOOL_MAX_CALLS", "6")),
        tool_max_cost_minor=int(get("AW_TOOL_MAX_COST_MINOR", "50")),
        tool_max_seconds=float(get("AW_TOOL_MAX_SECONDS", "120")),
        fetch_enabled=get("AW_FETCH_ENABLED", "true").lower() != "false",
        domain_allowlist=_split_env_list(allowlist_raw) if allowlist_raw else [],
        fetch_timeout_seconds=float(get("AW_FETCH_TIMEOUT_SECONDS", "15")),
        fetch_max_bytes=int(get("AW_FETCH_MAX_BYTES", "2000000")),
    )
    return cfg.validate()
