"""Bounded arithmetic and source-linked calculation records; never eval()."""

import ast
import math
import operator
from datetime import datetime, timezone

from ..storage import canonical_bytes

OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


def evaluate_expression(expression: str) -> float:
    if not expression or len(expression) > 256:
        raise ValueError("expression length out of bounds")
    nesting = peak = 0
    for character in expression:
        nesting += (character == "(") - (character == ")")
        peak = max(peak, nesting)
    if peak > 16:
        raise ValueError("expression too deeply parenthesized")
    try:
        tree = ast.parse(expression, mode="eval")
        if len(list(ast.walk(tree))) > 64:
            raise ValueError("expression too complex")

        def visit(node, depth=0):
            if depth > 16:
                raise ValueError("expression too deep")
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                value = float(node.value)
            elif isinstance(node, ast.BinOp) and type(node.op) in OPS:
                value = OPS[type(node.op)](
                    visit(node.left, depth + 1), visit(node.right, depth + 1)
                )
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                value = visit(node.operand, depth + 1) * (
                    -1 if isinstance(node.op, ast.USub) else 1
                )
            else:
                raise ValueError("disallowed arithmetic operation")
            if not math.isfinite(value) or abs(value) > 1e18:
                raise ValueError("result outside finite bounded range")
            return value

        return visit(tree.body)
    except (SyntaxError, ZeroDivisionError, OverflowError, TypeError) as exc:
        raise ValueError("invalid arithmetic") from exc


def percentage(part: float, whole: float) -> float | None:
    if whole == 0:
        return None
    return part / whole * 100.0


class CalculationLedger:
    def __init__(self, store):
        self.store, self._records = store, []

    def register(self, claim_id, inputs, unit, formula, expression, **evidence):
        record = {
            "claim_id": claim_id,
            "inputs": inputs,
            "unit": unit,
            "formula": formula,
            "expression": expression,
            "result": evaluate_expression(expression),
            "computed_at": datetime.now(timezone.utc).isoformat(),
            "tool": "bounded-arithmetic-0.3.1",
            **evidence,
        }
        self._records.append(record)
        return self.store.blob(canonical_bytes(record)).model_dump(mode="json")

    def records(self):
        return list(self._records)
