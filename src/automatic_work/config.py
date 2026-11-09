"""Runtime configuration separating the fixture baseline from the draft mode.

fixture (default) keeps the v0.2.0 offline behaviour byte-for-byte: zero cost,
zero side effects, no network. draft additionally allows the read-only public
fetch capability and explicitly authorized paid model calls. Publishing stays
closed in every environment this process can configure.
"""

import os
from dataclasses import dataclass, field

FIXTURE = "fixture"
DRAFT = "draft"
ENVIRONMENTS = (FIXTURE, DRAFT)

# Read-only public access and explicitly approved paid generation. Publishing is
# never granted by configuration; it requires a separate audited release gate.
DRAFT_ALLOWED_EFFECTS = ("fetch_public", "generate_paid")

_DEFAULT_LLM_PRICES = {  # CNY minor units per 1K tokens; unknown models stay cost_status=unknown
    "deepseek-chat": {"input": 2, "output": 8},
}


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
        ):
            if type(getattr(self, name)) is not int or getattr(self, name) < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        if self.tool_max_seconds <= 0 or self.call_timeout_seconds <= 0:
            raise ValueError("Timeouts must be positive")
        if self.fetch_timeout_seconds <= 0 or self.fetch_max_bytes <= 0:
            raise ValueError("Fetch limits must be positive")
        return self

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
        return env.get(name, default)

    research = "real" if get("AW_RESEARCH_MODE", "fixture") == "real" else "fixture"
    verification = "real" if get("AW_VERIFICATION_MODE", "fixture") == "real" else "fixture"
    script = "real" if get("AW_SCRIPT_MODE", "fixture") == "real" else "fixture"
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
