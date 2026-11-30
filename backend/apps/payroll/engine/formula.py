"""Safe Decimal formula evaluator for salary structure components.

Allowed: numbers, variables (CTC, CTC_ANNUAL, component codes), + - * /, parentheses,
comparisons, `and`/`or`/`not`, `x if cond else y`, and min(), max(), abs(), round_to(x, step).
Nothing else (no attribute access, no subscripts, no arbitrary calls), so admin-entered
formulas cannot run code.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Mapping
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


class FormulaError(ValueError):
    pass


def _round_to(value: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        raise FormulaError("round_to step must be positive")
    return (value / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * step


FUNCTIONS: dict[str, Callable[..., Decimal]] = {
    "min": lambda *a: min(a),
    "max": lambda *a: max(a),
    "abs": lambda a: abs(a),
    "round_to": _round_to,
}

_BIN = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
}
_CMP = {
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
    ast.Eq: lambda a, b: a == b,
    ast.NotEq: lambda a, b: a != b,
}


def parse(expression: str) -> ast.Expression:
    if len(expression) > 500:
        raise FormulaError("Formula is too long.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"Invalid formula: {exc.msg}") from exc
    for node in ast.walk(tree):
        allowed = (
            ast.Expression,
            ast.BinOp,
            ast.UnaryOp,
            ast.Constant,
            ast.Name,
            ast.Load,
            ast.Call,
            ast.Compare,
            ast.IfExp,
            ast.BoolOp,
            ast.And,
            ast.Or,
            ast.Not,
            ast.USub,
            ast.UAdd,
            *_BIN,
            *_CMP,
        )
        if not isinstance(node, allowed):
            raise FormulaError(f"'{type(node).__name__}' is not allowed in formulas.")
        if isinstance(node, ast.Call) and not (
            isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and not node.keywords
        ):
            raise FormulaError("Only min(), max(), abs() and round_to() may be called.")
        if isinstance(node, ast.Constant) and not isinstance(node.value, int | float):
            raise FormulaError("Only numbers are allowed as constants.")
    return tree


def variables(expression: str) -> set[str]:
    tree = parse(expression)
    called = {
        n.func.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - called


def evaluate(expression: str, names: Mapping[str, Decimal]) -> Decimal:
    tree = parse(expression)

    def ev(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name):
            if node.id not in names:
                raise FormulaError(f"Unknown name '{node.id}'.")
            return names[node.id]
        if isinstance(node, ast.UnaryOp):
            value = ev(node.operand)
            if isinstance(node.op, ast.USub):
                return -value
            if isinstance(node.op, ast.Not):
                return Decimal(0 if value else 1)
            return value
        if isinstance(node, ast.BinOp):
            try:
                return _BIN[type(node.op)](ev(node.left), ev(node.right))
            except (ZeroDivisionError, InvalidOperation) as exc:
                raise FormulaError("Division by zero in formula.") from exc
        if isinstance(node, ast.Compare):
            left = ev(node.left)
            for op, comp in zip(node.ops, node.comparators, strict=True):
                right = ev(comp)
                if not _CMP[type(op)](left, right):
                    return Decimal(0)
                left = right
            return Decimal(1)
        if isinstance(node, ast.BoolOp):
            values = [ev(v) for v in node.values]
            result = all(values) if isinstance(node.op, ast.And) else any(values)
            return Decimal(1 if result else 0)
        if isinstance(node, ast.IfExp):
            return ev(node.body) if ev(node.test) else ev(node.orelse)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            return FUNCTIONS[node.func.id](*[ev(a) for a in node.args])
        raise FormulaError("Unsupported expression.")  # pragma: no cover - parse() rejects it

    return ev(tree)
