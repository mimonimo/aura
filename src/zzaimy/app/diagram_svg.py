"""사업계획서 도식 틀(SVG) — 특성화 사업계획서 정답본에서 자주 쓰인 꼴을 틀로 만들어, 27B 가 쓴 도식 글(app/diagram 문법)을
그 틀에 채워 SVG 로 그리고 PNG 로 바꾼다. SVG 원문은 PNG 안에 함께 담아(aura-svg) 나중에 용도에 맞게 다시 바꿀 수 있게 한다.

틀은 도식 글 맨 위 「틀: 이름」 줄로 고른다. 나머지 줄은 app/diagram 문법 그대로(제목·열·순환·단계·위계·아래).

    틀: 추진전략          제목 띠 + [역할 열 | PDCA 2×2 | 성과관리 열] + 아래 띠       (정답본 추진전략 카드 6장)
    틀: 허브              가운데 원(제목) + 둘레 상자(열마다 하나) + 아래 띠              (조직 연계·전사적 협업)
    틀: 단계              STEP 머리 상자가 화살표로 이어지고 아래에 할 일 목록 + 아래 띠  (5단계 표준절차)
    틀: 전후              AS-IS 열 → TO-BE 열, 가운데 큰 화살표                         (체계 개편 전후)
    틀: 조직              위계 글 → 가운데 줄기(총장→…→사업단) + 양옆 위원회 + 아래 단위  (추진 조직도)

그리기가 안 되면(변환기 rsvg-convert 없음·틀 이름 모름) None 을 돌려 app/diagram 의 기본 그림으로 떨어진다.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from html import escape

SVG_KEY = "aura-svg"
W = 1600

_NAMES = {
    "strategy": ("추진전략", "전략카드", "추진전략카드", "pdca카드", "전략"),
    "hub": ("허브", "협업", "연계", "방사", "hub"),
    "steps": ("단계", "절차", "step", "steps", "표준절차", "프로세스"),
    "beforeafter": ("전후", "asis", "as-is", "전후비교", "개편", "비교"),
    "org": ("조직", "조직도", "추진조직", "체계", "org"),
}
_NAME = {w: k for k, ws in _NAMES.items() for w in ws}

GUIDE = ("도식 틀(맨 위 「틀: 이름」 한 줄, 나머지는 도식 글 문법): "
         "「틀: 추진전략」=제목 띠 + 열(운영주체별 역할) + 순환(PDCA 네 항목 P·D·C·A) + 열(성과관리·환류) + 아래 줄 · "
         "「틀: 허브」=제목(가운데 원) + 열 2~6개(둘레 상자, 항목은 할 일) + 아래 줄 · "
         "「틀: 단계」=단계 묶음(- STEP 1 | 제목 | 할 일, 할 일) + 아래 줄 · "
         "「틀: 전후」=열 둘(현재 → 바뀐 모습) · 「틀: 조직」=위계(들여쓰기, 위원회는 양옆으로).")


def template_of(name: str) -> str | None:
    k = re.sub(r"[\s·_]+", "", str(name or "")).lower()
    return _NAME.get(k)


def rasterizer() -> str | None:
    return os.environ.get("ZZAIMY_RSVG") or shutil.which("rsvg-convert")


# ── 글자 재기 ───────────────────────────────────────────────────────────
FONT = "NanumGothic, 'Nanum Gothic', 'Apple SD Gothic Neo', 'Noto Sans CJK KR', sans-serif"


def _tw(text: str, size: int, bold: bool = False) -> float:
    from zzaimy.app import diagram as dg
    from PIL import Image, ImageDraw
    d = ImageDraw.Draw(Image.new("RGB", (4, 4)))
    return d.textlength(str(text), font=dg.font(size, bold)) * 1.04


def wrap(text: str, size: int, width: float, bold: bool = False) -> list[str]:
    out: list[str] = []
    for para in str(text or "").split("\n"):
        cur = ""
        for word in re.split(r"(\s+)", para):
            if not word:
                continue
            if _tw(cur + word, size, bold) <= width:
                cur += word
                continue
            if cur.strip():
                out.append(cur.strip())
            cur = word.lstrip()
            while _tw(cur, size, bold) > width and len(cur) > 1:
                k = len(cur)
                while k > 1 and _tw(cur[:k], size, bold) > width:
                    k -= 1
                out.append(cur[:k])
                cur = cur[k:]
        if cur.strip():
            out.append(cur.strip())
    return out or [""]


def _rgb(c) -> str:
    return "#%02x%02x%02x" % tuple(int(v) for v in c[:3])


class _Svg:
    def __init__(self, th: dict):
        self.t, self.parts = th, []

    def rect(self, x, y, w, h, fill, r=8, stroke=None, sw=1.5):
        s = f' stroke="{_rgb(stroke)}" stroke-width="{sw}"' if stroke else ""
        self.parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r}" fill="{_rgb(fill)}"{s}/>')

    def poly(self, pts, fill):
        self.parts.append('<polygon points="' + " ".join(f"{a:.1f},{b:.1f}" for a, b in pts) + f'" fill="{_rgb(fill)}"/>')

    def line(self, x1, y1, x2, y2, color, sw=2.5, dash=False):
        d = ' stroke-dasharray="7 6"' if dash else ""
        self.parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{_rgb(color)}" stroke-width="{sw}"{d}/>')

    def circle(self, cx, cy, r, fill, stroke=None, sw=6):
        s = f' stroke="{_rgb(stroke)}" stroke-width="{sw}"' if stroke else ""
        self.parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{_rgb(fill)}"{s}/>')

    def text(self, x, y, w, text, size, color, bold=False, align="middle") -> float:
        """폭 w 안에 줄 나눠 쓴다 — 쓴 높이를 돌려준다. y 는 첫 줄 위."""
        lines = wrap(text, size, w, bold)
        lh = size * 1.35
        ax = x + w / 2 if align == "middle" else x
        for i, ln in enumerate(lines):
            self.parts.append(f'<text x="{ax:.1f}" y="{y + size + i * lh:.1f}" font-size="{size}" '
                              f'font-weight="{"bold" if bold else "normal"}" fill="{_rgb(color)}" text-anchor="{align}">{escape(ln)}</text>')
        return len(lines) * lh

    @staticmethod
    def h(text, size, w, bold=False) -> float:
        return len(wrap(text, size, w, bold)) * size * 1.35

    def doc(self, width, height) -> str:
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{int(height)}" viewBox="0 0 {width} {int(height)}" '
                f'font-family="{FONT}"><rect width="100%" height="100%" fill="#ffffff"/>' + "".join(self.parts) + "</svg>")


WHITE, INK, SUB = (255, 255, 255), (34, 34, 34), (90, 96, 110)
M, GAP = 16, 18


def _title_band(s: _Svg, spec: dict, y: float, width: int) -> float:
    t = spec.get("title") or {}
    if not t.get("head") and not t.get("text"):
        return y
    th = s.t
    inner = width - 2 * M
    head = t.get("head") or ""
    if head and not t.get("text"):
        # 요지 없는 제목은 왼쪽 세로 막대 + 굵은 제목 한 줄(「▍추진 절차」 꼴) — 머리 상자 + 빈 띠로 그려 그림 위 삼분의 일이
        # 비었고 제목이 좁은 상자에서 두 줄로 접혔다(12-25 v4 1225 요청 17 「학과구조 개편 5단계 표준절차」)
        hh = _Svg.h(head, 36, inner - 40, True) + 12
        s.rect(M, y + 4, 9, hh - 8, th["main"], r=2)
        s.text(M + 26, y + 6, inner - 40, head, 36, th["main"], True, align="start")
        return y + hh + GAP
    hw = min(max(_tw(head, 34, True) + 60, 180), inner * 0.3) if head else 0
    tw_ = inner - hw - 60
    hh = max(_Svg.h(head, 34, hw - 30, True) if head else 0, _Svg.h(t.get("text") or "", 30, tw_, True)) + 40
    s.rect(M, y, inner, hh, th["band"], r=6)
    if head:
        s.rect(M, y, hw, hh, th["main"], r=6)
        s.poly([(M + hw, y + hh / 2 - 14), (M + hw + 14, y + hh / 2), (M + hw, y + hh / 2 + 14)], th["main"])
        s.text(M + 15, y + (hh - _Svg.h(head, 34, hw - 30, True)) / 2, hw - 30, head, 34, WHITE, True)
    if t.get("text"):
        s.text(M + hw + 40, y + (hh - _Svg.h(t["text"], 30, tw_, True)) / 2, tw_, t["text"], 30, th["main"], True, align="start")
    return y + hh + GAP


def _footer(s: _Svg, text: str, y: float, width: int, pill=False) -> float:
    if not text:
        return y
    inner = width - 2 * M
    h = _Svg.h(text, 26, inner - 60, True) + 24
    if pill:
        w = min(inner, _tw(text, 26, True) + 120)
        s.rect((width - w) / 2, y, w, h, WHITE, r=h / 2, stroke=s.t["main"], sw=3)
        s.text((width - w) / 2 + 30, y + 12, w - 60, text, 26, s.t["main"], True)
    else:
        s.rect(M, y, inner, h, s.t["band"], r=8)
        s.text(M + 30, y + 12, inner - 60, text, 26, s.t["main"], True)
    return y + h + M


def _desc(it: dict) -> tuple[str, str]:
    p = it.get("parts") or [""]
    if len(p) >= 3 and len(p[0]) <= 8 and re.search(r"[\d①-⑳]\s*$", p[0]):                 # 「세부프로그램① | 이름 | 설명」 — 머리표와 이름을 제목으로(app/diagram._desc 와 같게)
        return f"{p[0]} {p[1]}", " · ".join(p[2:] + list(it.get("points") or []))
    return p[0], " · ".join(p[1:] + list(it.get("points") or []))


def _list_col(s: _Svg, sec: dict, x: float, y: float, w: float, h_total: float | None, dry: bool) -> float:
    """머리 띠 + 상자 목록(굵은 제목 / 작은 설명) — 높이를 돌려준다."""
    th = s.t
    hh = _Svg.h(sec.get("title") or "", 26, w - 20, True) + 18
    items = sec.get("items") or []
    hs = []
    for it in items:
        a, b = _desc(it)
        hs.append(_Svg.h(a, 25, w - 30, True) + (_Svg.h(b, 22, w - 30) + 6 if b else 0) + 26)
    total = hh + 10 + sum(hs) + 10 * max(len(hs) - 1, 0)
    if dry:
        return total
    extra = ((h_total or total) - total) / max(len(hs), 1)
    s.rect(x, y, w, hh, th["head"], r=6)
    s.text(x + 10, y + 9, w - 20, sec.get("title") or "", 26, th["main"], True)
    cy = y + hh + 10
    for it, h_ in zip(items, hs):
        h_ += extra
        a, b = _desc(it)
        s.rect(x, cy, w, h_, th["box"], r=6)
        inner_h = _Svg.h(a, 25, w - 30, True) + (_Svg.h(b, 22, w - 30) + 6 if b else 0)
        ty = cy + (h_ - inner_h) / 2
        ty += s.text(x + 15, ty, w - 30, a, 25, INK, True)
        if b:
            s.text(x + 15, ty + 6, w - 30, b, 22, SUB)
        cy += h_ + 10
    return h_total or total


# ── 틀: 추진전략(역할 | PDCA | 성과관리) ─────────────────────────────────
_PDCA = [("P", "계획"), ("D", "운영"), ("C", "점검"), ("A", "환류")]


def _pdca_items(sec: dict) -> list[tuple[str, str, str]]:
    out = []
    for i, it in enumerate((sec.get("items") or [])[:4]):
        p = list(it.get("parts") or [""])
        head = p[0]
        m = re.match(r"^\s*([PDCA])\b\s*(.*)$", head, re.I)
        letter, name = (m.group(1).upper(), m.group(2).strip() or _PDCA[i][1]) if m else (_PDCA[i][0], head)
        out.append((letter, name, " · ".join(p[1:] + list(it.get("points") or []))))
    return out


def _strategy(spec: dict, th: dict, width: int) -> str | None:
    secs = spec.get("sections") or []
    cyc = next((x for x in secs if x["kind"] == "cycle"), None)
    cols = [x for x in secs if x["kind"] == "column"]
    if not cyc or len(_pdca_items(cyc)) < 3:
        return None
    if len(cols) > 2 or any(x["kind"] not in ("column", "cycle") for x in secs):
        # 열이 셋 넘거나 다른 갈래가 있으면 이 틀(역할 | PDCA | 성과관리)에 다 못 담는다 — 앞 두 열만 그리고 「2030 목표」「3대 전략」
        # 「성과관리」 열을 버렸다(12-26 v4 1226 요청 12 비전 체계). 보통 배치로 넘긴다
        return None
    left, right = (cols + [None, None])[:2]
    s = _Svg(th)
    y = _title_band(s, spec, M, width)
    inner = width - 2 * M
    ws = [inner * 0.25, inner * 0.5 - 2 * GAP, inner * 0.25] if left and right else \
         ([inner * 0.3, inner * 0.7 - GAP] if left or right else [inner])
    # PDCA 2×2: P D / A C — 시계 방향
    pd = _pdca_items(cyc)
    cw = ws[1] if left else ws[0]
    bw = (cw - 60) / 2
    head_h = _Svg.h(cyc.get("title") or "", 26, cw - 20, True) + 18
    card_h = max(_Svg.h(n, 24, bw - 70, True) + 18 + _Svg.h(d, 22, bw - 24) + 24 for _, n, d in pd)
    cyc_h = head_h + 10 + (cyc["points"] and (_Svg.h(" · ".join(cyc["points"]), 22, cw - 30) + 20) or 0) + 2 * card_h + 50
    hs = [cyc_h]
    if left:
        hs.append(_list_col(s, left, 0, 0, ws[0], None, True))
    if right:
        hs.append(_list_col(s, right, 0, 0, ws[-1], None, True))
    H = max(hs)
    x = M
    if left:
        _list_col(s, left, x, y, ws[0], H, False)
        x += ws[0] + GAP
    # 가운데 PDCA
    s.rect(x, y, cw, head_h, th["head"], r=6)
    s.text(x + 10, y + 9, cw - 20, cyc.get("title") or "관리 프로세스", 26, th["main"], True)
    cy = y + head_h + 10
    if cyc["points"]:
        ph = _Svg.h(" · ".join(cyc["points"]), 22, cw - 30) + 14
        s.rect(x, cy, cw, ph, th["box"], r=6)
        s.text(x + 15, cy + 7, cw - 30, " · ".join(cyc["points"]), 22, INK)
        cy += ph + 10
    card_h = (y + H - cy - 30) / 2
    pos = [(x + 10, cy), (x + 50 + bw, cy), (x + 50 + bw, cy + card_h + 30), (x + 10, cy + card_h + 30)]
    order = {"P": 0, "D": 1, "C": 2, "A": 3}
    colors = th["steps"]
    for i, (letter, name, d) in enumerate(pd):
        k = order.get(letter, i)
        bx, by = pos[k]
        col = colors[k % len(colors)]
        nh = _Svg.h(name, 24, bw - 70, True) + 14
        s.rect(bx, by, bw, card_h, th["box"], r=8)
        s.rect(bx, by, bw, nh, col, r=8)
        s.circle(bx + 24, by + nh / 2, 15, WHITE)
        s.text(bx + 9, by + nh / 2 - 14, 30, str(k + 1), 20, col, True)
        s.text(bx + 46, by + 7, 30, letter, 26, WHITE, True, align="start")
        s.text(bx + 76, by + 7, bw - 86, name, 24, WHITE, True, align="start")
        if d:
            s.text(bx + 12, by + nh + 10, bw - 24, d, 22, INK)
    a = th["main"]
    mid_y = cy + card_h / 2
    s.poly([(x + 14 + bw, mid_y - 10), (x + 40 + bw, mid_y), (x + 14 + bw, mid_y + 10)], a)                     # P → D
    s.poly([(x + 50 + bw * 1.5 - 10, cy + card_h + 6), (x + 50 + bw * 1.5 + 10, cy + card_h + 6), (x + 50 + bw * 1.5, cy + card_h + 24)], a)  # D ↓ C
    my2 = cy + card_h * 1.5 + 30
    s.poly([(x + 46 + bw, my2 - 10), (x + 20 + bw, my2), (x + 46 + bw, my2 + 10)], a)                          # C ← A
    s.poly([(x + 10 + bw / 2 - 10, cy + card_h + 24), (x + 10 + bw / 2 + 10, cy + card_h + 24), (x + 10 + bw / 2, cy + card_h + 6)], a)  # A ↑ P
    x += cw + GAP
    if right:
        _list_col(s, right, x, y, ws[-1], H, False)
    y += H + GAP
    y = _footer(s, spec.get("footer") or "", y, width)
    return s.doc(width, y)


# ── 틀: 허브(가운데 원 + 둘레 상자) ──────────────────────────────────────
def _hub(spec: dict, th: dict, width: int) -> str | None:
    cols = [x for x in spec.get("sections") or [] if x["kind"] in ("column", "roadmap", "cycle") and x.get("items")][:6]
    if len(cols) < 2:
        return None
    t = spec.get("title") or {}
    center = t.get("text") or t.get("head") or ""
    label = t.get("head") if t.get("text") else ""
    s = _Svg(th)
    left, right = cols[0::2], cols[1::2]
    bw = width * 0.3
    R = min(width * 0.15, 220)

    def box_h(sec):
        return _Svg.h(sec["title"], 26, bw - 30, True) + 22 + sum(_Svg.h("· " + " ".join(it["parts"]), 22, bw - 40) + 6 for it in sec["items"]) + 16

    lh = [box_h(c) for c in left]
    rh = [box_h(c) for c in right]
    H = max(sum(lh) + GAP * (len(lh) - 1), sum(rh) + GAP * (len(rh) - 1), 2 * R + 40)
    y0 = M
    cx, cy = width / 2, y0 + H / 2

    def draw(col, hs, x, side):
        tot = sum(hs) + GAP * (len(hs) - 1)
        y = y0 + (H - tot) / 2
        for sec, h_ in zip(col, hs):
            ex = x + bw if side == "L" else x
            s.line(ex, y + h_ / 2, cx + (-R if side == "L" else R) * 0.8, cy + (y + h_ / 2 - cy) * 0.35, th["head"], sw=4)
            s.rect(x, y, bw, h_, WHITE, r=12, stroke=th["head"], sw=2.5)
            th_ = _Svg.h(sec["title"], 26, bw - 30, True) + 12
            s.rect(x, y, bw, th_, th["band"], r=12)
            s.text(x + 15, y + 6, bw - 30, sec["title"], 26, th["main"], True)
            yy = y + th_ + 10
            for it in sec["items"]:
                yy += s.text(x + 20, yy, bw - 40, "· " + " ".join(it["parts"]), 22, INK, align="start") + 6
            y += h_ + GAP

    draw(left, lh, M, "L")
    draw(right, rh, width - M - bw, "R")
    s.circle(cx, cy, R, WHITE, stroke=th["head"], sw=10)
    s.circle(cx, cy, R - 18, th["band"])
    if label:
        s.text(cx - R + 30, cy - R * 0.45, 2 * R - 60, label, 22, SUB, True)
    ch = _Svg.h(center, 34, 2 * R - 70, True)
    s.text(cx - R + 35, cy - ch / 2, 2 * R - 70, center, 34, th["main"], True)
    y = y0 + H + GAP
    if spec.get("footer"):
        s.poly([(cx - 30, y - 10), (cx + 30, y - 10), (cx, y + 14)], th["head"])
        y = _footer(s, spec["footer"], y + 22, width, pill=True)
    return s.doc(width, y + M)


# ── 틀: 단계(STEP 머리 상자 + 할 일) ─────────────────────────────────────
def _todo_split(text: str) -> list[str]:
    """할 일 나열 나누기 — 띄어 쓴 「 · 」 가 있으면 그것으로만, 없으면 괄호 밖 「,」 로 나누되 조각이 두 글자 이하면 나누지 않는다.
    붙여 쓴 「·」 는 낱말을 잇는 것(「구성·운영」「PBL·현장직무」)이라 나누지 않는다.
    「공동개설·수강」「(코어·파트너기업 성과율, MD …)」 가 낱말 가운데서 잘려 할 일 줄이 됐다(12-22 v4 쪽 그림 비교)."""
    out = []
    for line in str(text or "").split("\n"):
        if re.search(r"\s·\s", line):
            parts = re.split(r"\s+·\s+", line)
        else:
            parts, depth, cur = [], 0, ""
            for k_, ch in enumerate(line):
                depth += ch in "([{（【" and 1 or 0
                depth -= ch in ")]}）】" and 1 or 0
                # 천 단위 쉼표(「6,000천원」)는 나누는 자리가 아니다 — 「6」「000천원」 두 글자 조각 때문에 줄 전체를 한 줄로 뒀다
                # (12-29 v4 1230 요청 27 단계 도식: STEP 1·2 는 한 줄, STEP 3 만 세 줄)
                thou_ = k_ > 0 and line[k_ - 1].isdigit() and re.match(r"\d{3}(?!\d)", line[k_ + 1:k_ + 5] or "")
                if ch == "," and depth <= 0 and not thou_:
                    parts.append(cur)
                    cur = ""
                else:
                    cur += ch
            parts.append(cur)
            if any(len(re.sub(r"\s", "", x)) <= 2 for x in parts if x.strip()):
                parts = [line]
        out += [x.strip() for x in parts if x.strip()]
    return out


def _steps(spec: dict, th: dict, width: int) -> str | None:
    sec = next((x for x in spec.get("sections") or [] if x["kind"] in ("roadmap", "column", "flow") and x.get("items")), None)
    if not sec or len(sec["items"]) < 2:
        return None
    if sum(1 for x in spec.get("sections") or [] if x.get("items") or x.get("rows")) > 1:
        return None                                  # 단계 묶음이 둘 넘으면 기본 그림이 다 그린다 — 첫 묶음만 그려 둘째가 사라졌다(12-26 v4 1226 요청 23)
    items = sec["items"][:6]
    n = len(items)
    s = _Svg(th)
    y = _title_band(s, spec, M, width)
    if sec.get("title"):
        y += s.text(M, y, width - 2 * M, sec["title"], 28, th["main"], True, align="start") + 12
    inner = width - 2 * M
    aw = 26
    bw = (inner - aw * (n - 1)) / n
    rows = []
    for i, it in enumerate(items):
        p = list(it["parts"])
        lab = p[0] if re.search(r"\d|단계|step", p[0], re.I) and len(p) > 1 else f"STEP {i + 1}"
        rest = p[1:] if lab == p[0] else p
        title = rest[0] if rest else ""
        todo = _todo_split(" · ".join(rest[1:] + list(it.get("points") or [])))
        rows.append((lab, title, todo))
    lab_h = 44
    tt_h = max(_Svg.h(t, 25, bw - 20, True) for _, t, _ in rows) + 18
    body_h = max(sum(_Svg.h("· " + x, 21, bw - 26) + 4 for x in todo) for *_, todo in rows) + 20
    cols = th["steps"]
    for i, (lab, title, todo) in enumerate(rows):
        x = M + i * (bw + aw)
        col = cols[i % len(cols)]
        s.rect(x, y, bw, lab_h, col, r=22)
        s.text(x, y + 9, bw, lab, 24, WHITE, True)
        s.rect(x, y + lab_h + 8, bw, tt_h, th["band"], r=6)
        s.text(x + 10, y + lab_h + 8 + (tt_h - _Svg.h(title, 25, bw - 20, True)) / 2, bw - 20, title, 25, th["main"], True)
        by = y + lab_h + 16 + tt_h
        s.rect(x, by, bw, body_h, th["box"], r=6)
        yy = by + 10
        for tx in todo:
            yy += s.text(x + 13, yy, bw - 26, "· " + tx, 21, INK, align="start") + 4
        if i < n - 1:
            ax = x + bw + 4
            s.poly([(ax, y + 8), (ax + aw - 8, y + lab_h / 2), (ax, y + lab_h - 8)], th["main"])
    y += lab_h + 16 + tt_h + body_h + GAP
    y = _footer(s, spec.get("footer") or sec.get("note") or "", y, width)
    return s.doc(width, y)


# ── 틀: 전후(AS-IS → TO-BE) ─────────────────────────────────────────────
def _beforeafter(spec: dict, th: dict, width: int) -> str | None:
    cols = [x for x in spec.get("sections") or [] if x.get("items")][:2]
    if len(cols) < 2:
        return None
    s = _Svg(th)
    y = _title_band(s, spec, M, width)
    inner = width - 2 * M
    aw = 90
    pw = (inner - aw) / 2

    def panel_h(sec):
        return 56 + sum(_Svg.h(_desc(it)[0], 25, pw - 50, True) + (_Svg.h(_desc(it)[1], 21, pw - 50) + 4 if _desc(it)[1] else 0) + 30
                        for it in sec["items"]) + 10 * len(sec["items"])

    H = max(panel_h(c) for c in cols)
    grey = (150, 156, 168)
    for k, sec in enumerate(cols):
        x = M + k * (pw + aw)
        col = grey if k == 0 else th["main"]
        s.rect(x, y, pw, H, (246, 247, 249) if k == 0 else th["band"], r=12)
        s.rect(x + pw * 0.2, y - 6, pw * 0.6, 48, col, r=24)
        s.text(x + pw * 0.2, y + 4, pw * 0.6, sec["title"] or ("AS-IS" if k == 0 else "TO-BE"), 26, WHITE, True)
        yy = y + 56
        for it in sec["items"]:
            a, b = _desc(it)
            h_ = _Svg.h(a, 25, pw - 50, True) + (_Svg.h(b, 21, pw - 50) + 4 if b else 0) + 30
            s.rect(x + 15, yy, pw - 30, h_, WHITE, r=8, stroke=col, sw=2)
            ty = yy + 15 + s.text(x + 25, yy + 15, pw - 50, a, 25, INK if k == 0 else th["main"], True)
            if b:
                s.text(x + 25, ty + 4, pw - 50, b, 21, SUB)
            yy += h_ + 10
    ax = M + pw + 12
    my = y + H / 2
    s.poly([(ax, my - 30), (ax + 36, my - 30), (ax + 36, my - 52), (ax + aw - 24, my), (ax + 36, my + 52), (ax + 36, my + 30), (ax, my + 30)], th["main"])
    y += H + GAP
    y = _footer(s, spec.get("footer") or "", y, width)
    return s.doc(width, y)


# ── 틀: 조직(가운데 줄기 + 양옆 위원회 + 아래 단위) ────────────────────────
_SIDE = re.compile(r"위원회|협의회|자문|평가단|센터$")


def _org(spec: dict, th: dict, width: int) -> str | None:
    sec = next((x for x in spec.get("sections") or [] if x["kind"] == "tree" and x.get("items")), None)
    if not sec:
        return None
    from zzaimy.app import diagram as dg
    nodes = dg._tree(sec["items"])
    if not nodes:
        return None
    spine, sides, bottom = [], [], []
    cur = nodes[0] if len(nodes) == 1 else {"label": sec.get("title") or "사업단", "children": nodes}
    while cur:
        spine.append(cur["label"])
        kids = cur.get("children") or []
        main = [k for k in kids if not _SIDE.search(k["label"])]
        sides.append([k["label"] for k in kids if _SIDE.search(k["label"])])
        nxt = next((k for k in main if k.get("children")), None)
        if nxt is None:
            bottom = [(k["label"], k.get("sub") or "") for k in main]      # 아래 단위는 하는 일(sub)까지 — 이름만 남아 역할이 사라졌다(12-26 v4 1226 요청 20)
            break
        sides[-1] += [k["label"] for k in main if k is not nxt]
        cur = nxt
    s = _Svg(th)
    y = _title_band(s, spec, M, width)
    cx = width / 2
    sw_, sh = 360, 60
    side_w = 340
    pitch = 120
    def fit(text, sizes, w_):
        # 한 줄에 드는 가장 큰 글자 — 정해진 높이의 마디에서 둘째 줄이 상자 밖으로 잘려 나갔다(12-29 v4 1230 요청 36 「특성화사업단(산학협력단 아래)」)
        for z in sizes:
            if len(wrap(text, z, w_, True)) <= 1:
                return z
        return sizes[-1]
    for i, name in enumerate(spine):
        yy = y + i * pitch
        if i:
            s.line(cx, yy - pitch + sh, cx, yy, th["main"], sw=4)
        s.poly([(cx - sw_ / 2 + 22, yy), (cx + sw_ / 2 - 22, yy), (cx + sw_ / 2, yy + sh / 2), (cx + sw_ / 2 - 22, yy + sh),
                (cx - sw_ / 2 + 22, yy + sh), (cx - sw_ / 2, yy + sh / 2)], th["main"] if i == 0 else th["steps"][1 % len(th["steps"])])
        z_ = fit(name, (28, 25, 22, 19), sw_ - 40)
        s.text(cx - sw_ / 2 + 20, yy + (sh - _Svg.h(name, z_, sw_ - 40, True)) / 2, sw_ - 40, name, z_, WHITE, True)
        for j, sd in enumerate(sides[i] if i < len(sides) else []):
            left = j % 2 == 0
            row = j // 2
            by = yy + 2 + row * (sh + 10) + (pitch / 2 if row else 0)
            bx = M + 40 if left else width - M - 40 - side_w
            s.line(cx + (-sw_ / 2 if left else sw_ / 2), yy + sh / 2, bx + (side_w if left else 0), by + (sh - 6) / 2, th["head"], sw=3, dash=True)
            s.rect(bx, by, side_w, sh - 6, th["band"], r=(sh - 6) / 2, stroke=th["head"], sw=2)
            z_ = fit(sd, (25, 22, 19, 17), side_w - 20)
            s.text(bx + 10, by + (sh - 6 - _Svg.h(sd, z_, side_w - 20, True)) / 2, side_w - 20, sd, z_, th["main"], True)
    y += len(spine) * pitch - pitch + sh
    if bottom:
        n = len(bottom)
        bw = min(300, (width - 2 * M - 20 * (n - 1)) / n)
        tot = n * bw + 20 * (n - 1)
        x0 = cx - tot / 2
        s.line(cx, y, cx, y + 30, th["main"], sw=4)
        s.line(x0 + bw / 2, y + 30, x0 + tot - bw / 2, y + 30, th["main"], sw=4)
        bh = max(_Svg.h(b, 24, bw - 20, True) + (_Svg.h(d, 20, bw - 20) + 6 if d else 0) for b, d in bottom) + 24
        for i, (b, d) in enumerate(bottom):
            x = x0 + i * (bw + 20)
            s.line(x + bw / 2, y + 30, x + bw / 2, y + 50, th["main"], sw=4)
            s.rect(x, y + 50, bw, bh, th["head"], r=8)
            ty = y + 62 + s.text(x + 10, y + 62, bw - 20, b, 24, th["main"], True)
            if d:
                s.text(x + 10, ty + 6, bw - 20, d, 20, SUB)
        y += 50 + bh
    y += GAP
    y = _footer(s, spec.get("footer") or "", y, width)
    return s.doc(width, y)


_BUILD = {"strategy": _strategy, "hub": _hub, "steps": _steps, "beforeafter": _beforeafter, "org": _org}


def to_svg(spec: dict, width: int = W) -> str | None:
    """spec(app/diagram.parse, 「틀」 이 든) → SVG 글. 틀을 모르거나 내용이 틀에 안 맞으면 None."""
    kind = template_of(spec.get("template") or "")
    if not kind:
        return None
    from zzaimy.app import diagram as dg
    th = dg.theme(spec.get("color") or [])
    try:
        svg = _BUILD[kind](spec, th, width)
    except Exception:
        return None
    m = re.search(r'height="(\d+)"', svg or "")
    if not svg or not m or int(m.group(1)) > dg.MAX_H:      # 높이 상한(기본 그림과 같은 MAX_H) — 넘으면 기본 그림으로(보안 검토 12-14)
        return None
    return svg


def to_png(svg: str) -> bytes | None:
    """SVG → PNG(rsvg-convert). 변환기가 없거나 실패하면 None."""
    exe = rasterizer()
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-f", "png", "-b", "white"], input=svg.encode("utf-8"), capture_output=True, timeout=30)
    except Exception:
        return None
    ok = r.returncode == 0 and r.stdout.startswith(b"\x89PNG") and len(r.stdout) <= 20_000_000
    return r.stdout if ok else None
