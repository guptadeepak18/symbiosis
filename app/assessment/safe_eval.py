"""Safe arithmetic evaluation + per-student instantiation of templated numerical questions.

The AI writes a *template* (placeholders, parameter ranges, formula). Code draws different numbers per student and
computes the answer key itself, so the key is never LLM-guessed and answers can't be shared between students.
"""
from __future__ import annotations

import ast
import math
import operator
import random
import re

from .schemas import GenQuestion

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv, ast.Pow: operator.pow}
_UN = {ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"sqrt": math.sqrt, "log": math.log, "ln": math.log, "log10": math.log10, "exp": math.exp, "abs": abs,
          "min": min, "max": max, "round": round, "pow": pow}
MAX_LEN = 300


def safe_eval(expr: str, names: dict[str, float]) -> float:
    if len(expr) > MAX_LEN:
        raise ValueError("expression too long")
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as e:
        raise ValueError(f"bad expression '{expr}': {e.msg}") from e

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.Name):
            if n.id not in names:
                raise ValueError(f"unknown name '{n.id}'")
            return names[n.id]
        if isinstance(n, ast.UnaryOp) and type(n.op) in _UN:
            return _UN[type(n.op)](ev(n.operand))
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and (abs(b) > 30 or abs(a) > 1e7):
                raise ValueError("exponent too large")
            try:
                return _BIN[type(n.op)](a, b)
            except ZeroDivisionError as e:
                raise ValueError("division by zero") from e
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and not n.keywords:
            return _FUNCS[n.func.id](*[ev(a) for a in n.args])
        raise ValueError(f"disallowed syntax in expression '{expr}'")

    v = ev(tree)
    if isinstance(v, complex) or not math.isfinite(v):
        raise ValueError("expression is not a finite real number")
    return float(v)


def is_template(q: GenQuestion) -> bool:
    return bool(q.formula.strip() and q.params)


def _draw(spec, rng: random.Random) -> float:
    steps = max(0, int(round((spec.max - spec.min) / spec.step)))
    return round(spec.min + spec.step * rng.randint(0, steps), spec.decimals)


def compute(q: GenQuestion, rng: random.Random) -> tuple[dict[str, float], float]:
    names: dict[str, float] = {k: _draw(s, rng) for k, s in q.params.items()}
    for d in q.derived:
        names[d.name] = safe_eval(d.expr, names)
    return names, safe_eval(q.formula, names)


def _fmt(v: float, decimals: int = 2) -> str:
    return f"{v:,.{decimals}f}".rstrip("0").rstrip(".") if decimals else f"{v:,.0f}"


def _sub(text: str, values: dict[str, str]) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), text or "")


def validate_template(q: GenQuestion) -> None:
    """Raise ValueError if a template can't be evaluated across a spread of draws (the generator then retries)."""
    for k, s in q.params.items():
        if s.max < s.min or s.step <= 0:
            raise ValueError(f"param '{k}' has an invalid range/step")
    rng = random.Random(7)
    ok = 0
    for _ in range(12):
        try:
            compute(q, rng)
            ok += 1
        except ValueError as e:
            last = e
    if ok < 9:
        raise ValueError(f"template fails for many draws: {last}")
    unknown = set(re.findall(r"\{(\w+)\}", q.prompt + q.exhibit)) - set(q.params) - {d.name for d in q.derived}
    if unknown:
        raise ValueError(f"placeholders {sorted(unknown)} in the prompt/exhibit are not defined as params")


def instantiate(q: GenQuestion, seed: str) -> GenQuestion:
    """Return a concrete copy for one student: numbers drawn from `seed`, key computed in code."""
    if not is_template(q):
        return q
    rng = random.Random(seed)
    for _ in range(25):  # a rare unlucky draw (e.g. division by zero) just re-draws
        try:
            names, result = compute(q, rng)
            break
        except ValueError:
            continue
    else:
        raise ValueError("could not instantiate template")
    shown = {k: _fmt(v, q.params[k].decimals if k in q.params else 2) for k, v in names.items()}
    shown["result"] = _fmt(result, 4)
    out = q.model_copy(deep=True)
    out.prompt, out.exhibit = _sub(q.prompt, shown), _sub(q.exhibit, shown)
    out.answer_key, out.explanation = _sub(q.answer_key, shown), _sub(q.explanation, shown)
    out.correct_value = round(result, 6)
    out.params, out.derived, out.formula = {}, [], ""
    return out
