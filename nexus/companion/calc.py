"""Safe arithmetic and unit conversion (the small chat model is bad at maths).

evaluate() parses with ast and only allows numbers, + - * / // % **, unary signs,
a few math functions and constants: no names, attributes, calls to anything else.
"""
from __future__ import annotations

import ast
import math
import operator
import re

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"sqrt": math.sqrt, "cbrt": lambda x: math.copysign(abs(x) ** (1 / 3), x), "abs": abs, "round": round,
          "floor": math.floor, "ceil": math.ceil, "log": math.log, "ln": math.log, "log10": math.log10, "log2": math.log2,
          "exp": math.exp, "sin": lambda x: math.sin(math.radians(x)), "cos": lambda x: math.cos(math.radians(x)),
          "tan": lambda x: math.tan(math.radians(x)), "asin": lambda x: math.degrees(math.asin(x)),
          "acos": lambda x: math.degrees(math.acos(x)), "atan": lambda x: math.degrees(math.atan(x)),
          "min": min, "max": max, "factorial": math.factorial, "gcd": math.gcd, "lcm": math.lcm}
_CONST = {"pi": math.pi, "e": math.e, "tau": math.tau}
_WORDS = [(r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\b(?:times|multiplied by|x)\b", "*"), (r"×", "*"), (r"÷", "/"),
          (r"\bdivided by\b", "/"), (r"\bover\b", "/"), (r"\bto the power of\b", "**"), (r"\bsquared\b", "**2"),
          (r"\bcubed\b", "**3"), (r"\bsquare root of\b", "sqrt"), (r"\bmod(?:ulo)?\b", "%"), (r"\^", "**")]


class CalcError(ValueError):
    pass


def _normalise(expr: str) -> str:
    e = expr.strip().rstrip("?=").replace(",", "")
    e = re.sub(r"^(?:what(?:'s| is)|calculate|compute|how much is)\s+", "", e, flags=re.I)
    # "15% of 80" → (15/100)*80 ; "80 + 15%" → 80*(1+15/100)
    e = re.sub(r"([\d.]+)\s*%\s*of\s*", r"(\1/100)*", e, flags=re.I)
    e = re.sub(r"([\d.]+)\s*([+-])\s*([\d.]+)\s*%", r"(\1*(1\2\3/100))", e)
    for pat, rep in _WORDS:
        e = re.sub(pat, rep, e, flags=re.I)
    e = re.sub(r"(\d)\s*\(", r"\1*(", e)  # 2(3+4)
    return e


def _eval(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise CalcError("exponent too large")
        return _BIN[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Name) and node.id in _CONST:
        return _CONST[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
        args = [_eval(a) for a in node.args]
        if node.func.id == "factorial" and (args[0] > 500 or args[0] != int(args[0])):
            raise CalcError("factorial needs a whole number up to 500")
        return _FUNCS[node.func.id](*[int(a) if node.func.id in ("factorial", "gcd", "lcm") else a for a in args])
    raise CalcError("only numbers, + - * / % ** and maths functions are allowed")


def evaluate(expr: str) -> float:
    e = _normalise(expr)
    if len(e) > 300:
        raise CalcError("expression too long")
    try:
        tree = ast.parse(e, mode="eval")
    except SyntaxError as exc:
        raise CalcError(f"couldn't read {expr!r}") from exc
    try:
        return _eval(tree)
    except ZeroDivisionError as exc:
        raise CalcError("division by zero") from exc
    except (OverflowError, ValueError, TypeError) as exc:
        if isinstance(exc, CalcError):
            raise
        raise CalcError(str(exc)) from exc


def pretty(x: float) -> str:
    if isinstance(x, int) or (isinstance(x, float) and x.is_integer() and abs(x) < 1e15):
        return f"{int(x):,}"
    if abs(x) >= 1e15 or (x != 0 and abs(x) < 1e-6):
        return f"{x:.6g}"
    return f"{x:,.6f}".rstrip("0").rstrip(".")


# ── units ────────────────────────────────────────────────────────────────
# factor to the base unit of each dimension
UNITS: dict[str, tuple[str, float]] = {}
for dim, table in {
    "length": {"mm": 0.001, "cm": 0.01, "m": 1, "km": 1000, "in": 0.0254, "inch": 0.0254, "inches": 0.0254, "ft": 0.3048,
               "foot": 0.3048, "feet": 0.3048, "yd": 0.9144, "yard": 0.9144, "yards": 0.9144, "mi": 1609.344,
               "mile": 1609.344, "miles": 1609.344, "metre": 1, "meter": 1, "metres": 1, "meters": 1,
               "kilometre": 1000, "kilometer": 1000, "kilometres": 1000, "kilometers": 1000, "centimetres": 0.01,
               "centimeters": 0.01, "millimetres": 0.001, "millimeters": 0.001, "nmi": 1852},
    "mass": {"mg": 1e-6, "g": 0.001, "gram": 0.001, "grams": 0.001, "kg": 1, "kilo": 1, "kilos": 1, "kilogram": 1,
             "kilograms": 1, "lb": 0.45359237, "lbs": 0.45359237, "pound": 0.45359237, "pounds": 0.45359237,
             "oz": 0.028349523125, "ounce": 0.028349523125, "ounces": 0.028349523125, "stone": 6.35029318, "t": 1000,
             "tonne": 1000, "tonnes": 1000},
    "volume": {"ml": 0.001, "l": 1, "litre": 1, "liter": 1, "litres": 1, "liters": 1, "cl": 0.01, "dl": 0.1,
               "gal": 3.785411784, "gallon": 3.785411784, "gallons": 3.785411784, "cup": 0.2365882365,
               "cups": 0.2365882365, "floz": 0.0295735295625, "tsp": 0.00492892159375, "tbsp": 0.01478676478125,
               "pint": 0.473176473, "pints": 0.473176473},
    "data": {"b": 1, "byte": 1, "bytes": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12, "kib": 1024, "mib": 1024**2,
             "gib": 1024**3, "tib": 1024**4, "bit": 0.125, "bits": 0.125, "mbit": 125000, "gbit": 1.25e8},
    "time": {"ms": 0.001, "s": 1, "sec": 1, "second": 1, "seconds": 1, "min": 60, "minute": 60, "minutes": 60,
             "h": 3600, "hr": 3600, "hour": 3600, "hours": 3600, "day": 86400, "days": 86400, "week": 604800,
             "weeks": 604800, "year": 31557600, "years": 31557600},
    "speed": {"m/s": 1, "km/h": 1 / 3.6, "kmh": 1 / 3.6, "kph": 1 / 3.6, "mph": 0.44704, "knot": 0.514444,
              "knots": 0.514444},
    "area": {"m2": 1, "km2": 1e6, "ha": 1e4, "hectare": 1e4, "acre": 4046.8564224, "acres": 4046.8564224,
             "ft2": 0.09290304, "sqft": 0.09290304},
    "energy": {"j": 1, "kj": 1000, "cal": 4.184, "kcal": 4184, "wh": 3600, "kwh": 3.6e6},
}.items():
    for name, f in table.items():
        UNITS[name] = (dim, f)
TEMPS = {"c": "c", "celsius": "c", "°c": "c", "f": "f", "fahrenheit": "f", "°f": "f", "k": "k", "kelvin": "k"}


def convert(value: float, src: str, dst: str) -> float:
    a, b = src.strip().lower().replace(" ", ""), dst.strip().lower().replace(" ", "")
    if a in TEMPS and b in TEMPS:
        c = {"c": value, "f": (value - 32) * 5 / 9, "k": value - 273.15}[TEMPS[a]]
        return {"c": c, "f": c * 9 / 5 + 32, "k": c + 273.15}[TEMPS[b]]
    if a not in UNITS or b not in UNITS:
        raise CalcError(f"don't know the unit {src if a not in UNITS else dst!r}")
    if UNITS[a][0] != UNITS[b][0]:
        raise CalcError(f"can't convert {UNITS[a][0]} to {UNITS[b][0]}")
    return value * UNITS[a][1] / UNITS[b][1]
