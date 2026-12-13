"""Restricted arithmetic evaluator and numeric-literal scan for workbook formulas. Never eval."""

from __future__ import annotations

import ast
import operator
from dataclasses import dataclass
from decimal import Decimal, DecimalException, InvalidOperation

from openpyxl.formula.tokenizer import Token, Tokenizer, TokenizerError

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


@dataclass(frozen=True)
class FormulaNumbers:
    """Numeric literals of a formula, ignoring those inside function calls and arrays."""

    additive: tuple[Decimal, ...] = ()  # signed, added to the result: 1000 and -5 in =1000+D3-5
    other: tuple[Decimal, ...] = ()  # scaled or in parentheses: 2 in =D3*2, 5 and 3 in =D3-(5+3)

    @property
    def found(self) -> bool:
        return bool(self.additive or self.other)


def formula_tokens(formula: str) -> list[Token]:
    """Tokens without whitespace. An unparseable formula has no tokens."""
    try:
        items = Tokenizer(formula).items
    except TokenizerError:
        return []
    return [token for token in items if token.type != Token.WSPACE]


def formula_numbers(formula: str) -> FormulaNumbers:
    tokens = formula_tokens(formula)
    additive: list[Decimal] = []
    other: list[Decimal] = []
    nesting: list[str] = []
    for index, token in enumerate(tokens):
        if token.type in (Token.FUNC, Token.ARRAY, Token.PAREN):
            if token.subtype == Token.OPEN:
                nesting.append(token.type)
            elif nesting:
                nesting.pop()
            continue
        if token.type != Token.OPERAND or token.subtype != Token.NUMBER:
            continue
        if Token.FUNC in nesting or Token.ARRAY in nesting:
            continue
        try:
            value = Decimal(token.value)
        except InvalidOperation:
            continue
        before = index - 1
        while before >= 0 and tokens[before].type == Token.OP_PRE:
            value = -value if tokens[before].value == "-" else value
            before -= 1
        previous = tokens[before] if before >= 0 else None
        following = tokens[index + 1] if index + 1 < len(tokens) else None
        if not nesting and _additive_neighbor(previous) and _additive_neighbor(following):
            additive.append(-value if previous is not None and previous.value == "-" else value)
        else:
            other.append(value)
    return FormulaNumbers(tuple(additive), tuple(other))


def _additive_neighbor(token: Token | None) -> bool:
    """The formula edge or a + or - between operands."""
    return token is None or (token.type == Token.OP_IN and token.value in ("+", "-"))
