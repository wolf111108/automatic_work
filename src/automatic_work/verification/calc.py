"""Deterministic arithmetic re-computation for numeric claims.

Numbers are never re-derived by the model. The verifier registers a
calculation with explicit inputs, units, a formula description and the result;
the record is content-addressed and referenced from the claim. A claim whose
numbers cannot be re-computed stays unsupported regardless of prose quality.
"""

from datetime import datetime, timezone


def evaluate_expression(expression: str) -> float:
    """Evaluate a restricted arithmetic expression (numbers and + - * / ( ) only)."""
    allowed = set("0123456789.+-*/() ")
    if not expression or set(expression) - allowed:
        raise ValueError("expression contains disallowed characters")
    try:
        # pylint: disable=eval-used
        result = eval(expression, {"__builtins__": {}}, {})  # noqa: S307 - restricted grammar
    except ZeroDivisionError as exc:
        raise ValueError("division by zero") from exc
    except SyntaxError as exc:
        raise ValueError("invalid expression") from exc
    if not isinstance(result, (int, float)):
        raise ValueError("expression did not yield a number")
    return float(result)


def percentage(part: float, whole: float) -> float | None:
    if whole == 0:
        return None  # denominator zero is recorded as unknown, not zero
    return part / whole * 100.0


class CalculationLedger:
    """Registers deterministic calculations and returns calculation records."""

    def __init__(self, store):
        self.store = store
        self._records: list[dict] = []

    def register(
        self,
        claim_id: str,
        inputs: dict[str, float | int | str],
        unit: str,
        formula: str,
        expression: str,
    ) -> dict:
        result = evaluate_expression(expression)
        record = {
            "calculation_id": f"calc-{claim_id}-{len(self._records) + 1}",
            "claim_id": claim_id,
            "inputs": inputs,
            "unit": unit,
            "formula": formula,
            "expression": expression,
            "result": result,
            "computed_at": datetime.now(timezone.utc).isoformat(),
            "tool": "deterministic-arithmetic-1.0",
        }
        self._records.append(record)
        return record

    def records(self) -> list[dict]:
        return list(self._records)
