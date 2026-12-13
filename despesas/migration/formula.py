"""Restricted arithmetic evaluator for workbook amount formulas. Never uses eval."""

from __future__ import annotations

import ast
import operator
from decimal import Decimal, DecimalException

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


class FormulaError(ValueError):
    """The formula is not plain arithmetic on numbers."""


def evaluate_arithmetic(expr: str) -> Decimal:
    text = expr.strip().removeprefix("=")
    if not text.strip():
        raise FormulaError("Fórmula vazia.")
    try:
        tree = ast.parse(text, mode="eval")
        value = _evaluate(tree.body)
    except (SyntaxError, RecursionError, DecimalException) as exc:
        raise FormulaError(f"Fórmula não aritmética: {expr}") from exc
    if not value.is_finite():
        raise FormulaError(f"Resultado inválido: {expr}")
    return value


def _evaluate(node: ast.AST) -> Decimal:
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        return _BINARY[type(node.op)](_evaluate(node.left), _evaluate(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_evaluate(node.operand))
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return Decimal(str(node.value))
    raise FormulaError(f"Elemento não permitido: {type(node).__name__}")
