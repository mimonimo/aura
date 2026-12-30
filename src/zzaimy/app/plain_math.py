"""답 글의 LaTeX 수식($$…$$, $…$)을 보통 글로 — 화면에 「$$7{,}000{,}000 \\text{원} \\times 75\\%$$」 가 기호째 보였다(12-30 발표 사진).
수식 기호가 든 묶음만 바꾸고, 금액의 「$」 처럼 명령어 없는 달러 기호는 그대로 둔다."""
from __future__ import annotations

import re

_CMD = {"times": "×", "div": "÷", "cdot": "·", "approx": "≈", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥",
        "neq": "≠", "ne": "≠", "pm": "±", "rightarrow": "→", "to": "→", "quad": " ", "qquad": " ", ",": " ", ";": " ", "!": ""}
_BLOCK = re.compile(r"\$\$(.+?)\$\$", re.S)
_INLINE = re.compile(r"(?<!\$)\$(?!\$)([^$\n]*?(?:\\[A-Za-z%]|\{,\})[^$\n]*?)\$(?!\$)")


def _plain(expr: str) -> str:
    s = expr
    for _ in range(3):                                     # \frac{a}{b}·\text{원} 처럼 겹친 것까지
        s = re.sub(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"\1/\2", s)
        s = re.sub(r"\\(?:text|mathrm|textbf|mathbf|operatorname)\s*\{([^{}]*)\}", r"\1", s)
    s = s.replace("{,}", ",").replace("\\%", "%").replace("\\$", "$")
    s = re.sub(r"\\left|\\right", "", s)
    s = re.sub(r"\\([A-Za-z]+|[,;!])", lambda m: _CMD.get(m.group(1), ""), s)
    s = s.replace("{", "").replace("}", "")
    s = re.sub(r"\s*([×÷=≈≤≥≠±·→])\s*", r" \1 ", s)
    s = re.sub(r"(\d)\s+(원|명|개월|년|%)", r"\1\2", s)
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def plain_math(text: str) -> str:
    t = _BLOCK.sub(lambda m: _plain(m.group(1)), str(text or ""))
    return _INLINE.sub(lambda m: _plain(m.group(1)), t)
