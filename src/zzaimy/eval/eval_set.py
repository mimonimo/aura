"""문서 작성 시험 묶음 — 빈 양식·근거·시험 요청·정답을 넣어 두면 운영 플랫폼에서 처음부터 끝까지 돌리고 정답과 견준다(11-10).

묶음 폴더(저장소 밖 data/eval_sets/<이름>/, git 제외):
  blank.hwpx      빈 양식(정답에서 값을 지운 것)
  evidence/       근거 파일(공고·기본계획 등) — 프로젝트를 만들 때 양식과 함께 올린다
  materials/      그 밖에 함께 올리는 자료(넣을 그림 파일 등) — 같이 올리되 근거 비교에는 쓰지 않는다
  prompts.txt     한 줄에 한 요청. 차례대로 같은 대화에 보낸다. 빈 줄·「#」 줄은 건너뜀, 앞에 「[꼼꼼]」 이면 답변 깊이 꼼꼼하게
  answer.hwpx | answer.pdf   정답 문서
  meta.json       (선택) {"project": "프로젝트 이름", "sector": "grant"}

여기 있는 것은 글 뽑기·절 맞추기·채점(모두 기계 산출, 모델 채점 없음). 실행은 scripts/225_eval_set_run.py,
비교 리포트는 scripts/226_eval_set_compare.py.
"""
from __future__ import annotations

import io
import json
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

PENDING = re.compile(r"\[?\s*확인\s*필요\s*\]?")
_HEAD = re.compile(
    r"^\s*(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\s*[.．]|\d{1,2}(?:\s*\.\s*\d{1,2}){0,3}\s*[.．]?(?=\s)|[가-하]\s*[.．]|【[^】]{2,30}】)\s*\S")
_NUM = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_UNIT = re.compile(r"\s*(?:백만\s*원|천\s*원|억\s*원|만\s*원|원|명|%|퍼센트|개|건|년|학점|시간|회|점)")


# ── 글 뽑기 ──
@dataclass
class Block:
    kind: str                        # "p" 문단 | "table" 표
    text: str = ""
    rows: list[list[str]] = field(default_factory=list)
    spans: list[list[tuple[int, int]]] = field(default_factory=list)   # 칸마다 (열 합침, 행 합침) — 모르면 빈 목록


def _t(xml: str) -> str:
    return re.sub(r"<[^>]+>", " ", "".join(re.findall(r"<hp:t(?:\s[^>]*)?>((?:[^<]|<hp:(?:tab|lineBreak|fwSpace|nbSpace|hyphen)\b[^>]*/>)*)</hp:t>", xml))).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _top_tags(xml: str, tag: str) -> list[tuple[int, int]]:
    """맨 바깥 <hp:tag> 덩어리 자리(안에 든 같은 태그는 한 덩어리로)."""
    out, depth, start = [], 0, 0
    for m in re.finditer(rf"<(/?)hp:{tag}\b[^>]*?(/?)>", xml):
        if m.group(2):
            continue
        if m.group(1):
            depth -= 1
            if depth == 0:
                out.append((start, m.end()))
        else:
            if depth == 0:
                start = m.start()
            depth += 1
    return out


def _table_rows(tbl: str, spans: list | None = None) -> list[list[str]]:
    """표 → 행마다 칸 글. spans 목록을 주면 칸마다 (열 합침, 행 합침)도 채운다(칸 자신의 cellSpan — 안에 든 표 것 말고)."""
    rows = []
    inner = tbl[tbl.find(">") + 1:]
    for a, b in _top_tags(inner, "tr"):
        tr = inner[a:b]
        cells, sp = [], []
        for c1, c2 in _top_tags(tr[tr.find(">") + 1:], "tc"):
            tc = tr[tr.find(">") + 1:][c1:c2]
            cells.append(re.sub(r"\s+", " ", _t(tc)).strip())
            tail = tc[tc.rfind("</hp:subList>") + 1:] if "</hp:subList>" in tc else tc
            m = re.search(r'<hp:cellSpan\b[^>]*?colSpan="(\d+)"[^>]*?rowSpan="(\d+)"', tail)
            sp.append((int(m.group(1)), int(m.group(2))) if m else (1, 1))
        rows.append(cells)
        if spans is not None:
            spans.append(sp)
    return rows


def hwpx_blocks(data: bytes) -> list[Block]:
    """HWPX → 문단·표 차례. 표 안의 글은 표로만(문단으로 두 번 세지 않는다)."""
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = sorted((n for n in zf.namelist() if re.match(r"Contents/section\d+\.xml$", n)),
                   key=lambda s: int(re.search(r"(\d+)", s.rsplit("/", 1)[-1]).group(1)))
    out: list[Block] = []
    for n in names:
        xml = zf.read(n).decode("utf-8", "replace")
        body = xml[xml.find(">", xml.find("<hs:sec")) + 1:] if "<hs:sec" in xml else xml
        for a, b in _top_tags(body, "p"):
            p = body[a:b]
            tabs = _top_tags(p, "tbl")
            if not tabs:
                t = re.sub(r"\s+", " ", _t(p)).strip()
                if t:
                    out.append(Block("p", t))
                continue
            pos = 0
            for x, y in tabs:
                before = re.sub(r"\s+", " ", _t(p[pos:x])).strip()
                if before:
                    out.append(Block("p", before))
                sp: list = []
                rows = _table_rows(p[x:y], sp)
                out.append(Block("table", " | ".join(" ".join(r) for r in rows), rows, sp))
                pos = y
            after = re.sub(r"\s+", " ", _t(p[pos:])).strip()
            if after:
                out.append(Block("p", after))
    return out


def pdf_blocks(data: bytes) -> list[Block]:
    from pypdf import PdfReader
    out = []
    for page in PdfReader(io.BytesIO(data)).pages:
        for line in (page.extract_text() or "").splitlines():
            t = re.sub(r"\s+", " ", line).strip()
            if t:
                out.append(Block("p", t))
    return out


def read_blocks(path: Path) -> list[Block]:
    data = Path(path).read_bytes()
    ext = Path(path).suffix.lower()
    if ext == ".hwpx" or data[:2] == b"PK":
        return hwpx_blocks(data)
    if ext == ".pdf":
        return pdf_blocks(data)
    return [Block("p", t.strip()) for t in data.decode("utf-8", "replace").splitlines() if t.strip()]


# ── 절 나누기·맞추기 ──
@dataclass
class Section:
    title: str
    key: str
    blocks: list[Block] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(b.text for b in self.blocks)


def norm(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def head_key(title: str) -> str:
    """절 제목 열쇠 — 번호·기호·괄호 속 꼬리·공백을 떼고 글자만."""
    t = norm(title)
    t = re.sub(r"^\s*(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\s*[.．]|\d{1,2}(?:\s*\.\s*\d{1,2}){0,3}\s*[.．]?|[가-하]\s*[.．]|【|\[)", "", t)
    t = re.sub(r"[\s\W_]+", "", t)
    return t


def is_heading(b: Block) -> bool:
    return b.kind == "p" and len(b.text) <= 60 and bool(_HEAD.match(b.text)) and not b.text.rstrip().endswith(("함.", "음.", "다.", "임."))


def head_kind(text: str) -> str:
    """절 머리 갈래 — 로마 숫자·점 번호(1.1.)·가나다(가.)·괄호 머리(【】)."""
    t = (text or "").lstrip()
    if re.match(r"[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]", t):
        return "roman"
    if re.match(r"[가-하]\s*[.．]", t):
        return "gana"
    if t.startswith("【"):
        return "box"
    return "num"


def sections(blocks: list[Block], kinds: set[str] | None = None) -> list[Section]:
    """kinds 를 주면 그 갈래의 머리만 절로 나눈다 — 정답에 없는 머리 갈래(본문 「가.」 소제목)로 결과 절을 쪼개면 절 본문이 0자로 읽혔다
    (12-25 v4 1224b: 「3.1.1.」 아래 「가. 추진배경 및 필요성」 이 새 절이 되어 채움 52→15)."""
    out = [Section("(머리)", "")]
    for b in blocks:
        # 가나다 머리만 정답이 쓸 때 절로 — 로마 숫자·점 번호는 장·절 번호 꼴이 서로 달라도(「3.」↔「Ⅲ.」) 같은 단계라 그대로 나눈다
        if is_heading(b) and head_key(b.text) and (kinds is None or head_kind(b.text) != "gana" or "gana" in kinds):
            out.append(Section(b.text, head_key(b.text)))
        else:
            out[-1].blocks.append(b)
    return [s for s in out if s.key or s.blocks]


def _bigrams(s: str) -> set[str]:
    return {s[i:i + 2] for i in range(len(s) - 1)}


def match(answer: list[Section], result: list[Section], threshold: float = 0.6) -> list[tuple[Section, Section | None]]:
    """정답 절마다 결과 절 하나 — 열쇠가 같으면 그것, 아니면 글자 두 개 묶음 겹침(자카드)이 가장 큰 것(문턱 이상). 결과 절은 한 번만 쓴다."""
    used: set[int] = set()
    by_key: dict[str, list[int]] = {}
    for i, r in enumerate(result):
        by_key.setdefault(r.key, []).append(i)
    pairs = []
    def lead(t: str) -> str:
        m = re.match(r"\s*(\d+(?:\s*\.\s*\d+)*)", norm(t))
        return re.sub(r"\s", "", m.group(1)) if m else ""

    def pick(cands: list[int], a_title: str):
        # 같은 열쇠(번호를 뗀 제목)가 여럿이면 앞 번호가 같은 것 먼저 — 과제마다 「프로그램별 추진계획」 이 있어 차례로 맞추면 한 칸씩 밀렸다
        free = [i for i in cands if i not in used]
        want = lead(a_title)
        same = [i for i in free if want and lead(result[i].title) == want]
        return (same or free or [None])[0]

    for a in answer:
        if not a.key:
            continue
        hit = pick(by_key.get(a.key, []), a.title)
        if hit is None:
            # 끝 괄호 꼬리만 다른 제목(「프로그램별 추진계획 (5개년 / 1단계)」 ↔ 「프로그램별 추진계획」)은 같은 절 — 완성본 제목에만 꼬리가 붙어
            # 이미 쓴 절을 못 맞추고 0자로 셌다(12-12)
            bare = head_key(re.sub(r"\s*[(（][^)）]*[)）]\s*$", "", a.title))
            if bare and bare != a.key:
                hit = pick(by_key.get(bare, []), a.title)
        if hit is None:
            ab = _bigrams(a.key)
            best, score = None, 0.0
            for i, r in enumerate(result):
                if i in used or not r.key:
                    continue
                rb = _bigrams(r.key)
                j = len(ab & rb) / max(1, len(ab | rb))
                if j > score:
                    best, score = i, j
            hit = best if score >= threshold else None
        if hit is not None:
            used.add(hit)
        pairs.append((a, result[hit] if hit is not None else None))
    return pairs


# ── 채점 ──
def numbers(text: str) -> set[str]:
    """수치 — 쉼표를 떼고, 단위가 붙은 것은 단위째(「273명」「45,671,600원」「3.5%」). 한 자리 맨 수(번호·차례)는 뺀다."""
    out = set()
    t = norm(text)
    for m in _NUM.finditer(t):
        v = m.group(0).replace(",", "")
        u = _UNIT.match(t, m.end())
        unit = re.sub(r"\s+", "", u.group(0)) if u else ""
        if not unit and len(v.replace(".", "")) < 2:
            continue
        out.add(v + unit)
    return out


def _bare(n: str) -> str:
    return re.sub(r"[^\d.]", "", n)


def ngram_recall(ref: str, got: str, n: int = 3) -> float | None:
    a = re.sub(r"\s+", "", PENDING.sub("", norm(ref)))
    b = re.sub(r"\s+", "", PENDING.sub("", norm(got)))
    ga = [a[i:i + n] for i in range(len(a) - n + 1)]
    if not ga:
        return None
    gb = set(b[i:i + n] for i in range(len(b) - n + 1))
    return sum(1 for g in ga if g in gb) / len(ga)


def table_fill(blocks: list[Block]) -> tuple[int, int]:
    """표 칸 채움 — 머리줄(첫 행)을 뺀 칸 가운데 글이 있고 「확인 필요」 가 아닌 칸 수, 전체 칸 수."""
    full = total = 0
    for b in blocks:
        if b.kind != "table":
            continue
        for row in b.rows[1:]:
            for c in row:
                total += 1
                if c.strip() and not PENDING.fullmatch(c.strip()):
                    full += 1
    return full, total


def body_chars(sec: Section | None) -> int:
    if sec is None:
        return 0
    return len(re.sub(r"\s+", "", PENDING.sub("", sec.text)))


def score(answer_path: Path, result_path: Path, evidence_paths: list[Path] | None = None, fill_min: int = 30) -> dict:
    """정답과 결과를 절별로 견준다. 돌려주는 것은 {summary, sections} — 숫자는 모두 기계 산출."""
    ans_blocks, res_blocks = read_blocks(answer_path), read_blocks(result_path)
    ans = sections(ans_blocks)
    kinds = {head_kind(a.title) for a in ans if a.key}
    res = sections(res_blocks, kinds or None)                  # 결과는 정답이 쓴 머리 갈래로만 절을 나눈다
    ev_text = "\n".join(b.text for p in (evidence_paths or []) for b in _safe_blocks(p))
    ans_all = numbers("\n".join(b.text for b in ans_blocks))
    ev_nums = {_bare(x) for x in numbers(ev_text)}
    ans_bare = {_bare(x) for x in ans_all}
    rows = []
    for a, r in match(ans, res):
        an = numbers(a.text)
        rn = numbers(r.text) if r else set()
        rbare = {_bare(x) for x in rn}
        hit = sum(1 for x in an if x in rn or _bare(x) in rbare)
        only = sorted(x for x in rn if _bare(x) not in ans_bare and _bare(x) not in ev_nums)
        tf, tt = table_fill(r.blocks if r else [])
        rows.append({
            "title": a.title, "result_title": r.title if r else "",
            "filled": body_chars(r) >= fill_min,
            "chars": body_chars(r), "answer_chars": body_chars(a),
            "num_total": len(an), "num_hit": hit,
            "num_only": only[:12], "num_only_n": len(only),
            "pending": len(PENDING.findall(r.text)) if r else 0,
            "recall3": ngram_recall(a.text, r.text if r else ""),
            "table_full": tf, "table_cells": tt,
        })
    n = len(rows)
    matched = sum(1 for x in rows if x["result_title"])
    nt = sum(x["num_total"] for x in rows)
    rec = [x["recall3"] for x in rows if x["recall3"] is not None]
    tf, tt = sum(x["table_full"] for x in rows), sum(x["table_cells"] for x in rows)
    summary = {
        "answer_sections": n, "matched": matched, "filled": sum(1 for x in rows if x["filled"]),
        "num_total": nt, "num_hit": sum(x["num_hit"] for x in rows),
        "num_hit_rate": round(sum(x["num_hit"] for x in rows) / nt, 3) if nt else None,
        "num_only": sum(x["num_only_n"] for x in rows),
        "pending": sum(x["pending"] for x in rows),
        "recall3": round(sum(rec) / len(rec), 3) if rec else None,
        "table_fill": round(tf / tt, 3) if tt else None, "table_cells": tt,
        "result_sections": len([s for s in res if s.key]),
        "unmatched_result": [s.title for s in res if s.key and s.title not in {x["result_title"] for x in rows}][:30],
        "format": format_compare(_safe_format_blocks(answer_path, ans_blocks), res_blocks),
    }
    return {"summary": summary, "sections": rows}


# ── 양식·서식 점검(12-06) ──
# 결과와 정답을 같은 잣대로 센다. 특정 문서 문구가 아니라 서식 일반 규칙(안내 상자·자리표시·번호 차례·표 모양·되풀이)만 본다.
_GUIDE_BOX = re.compile(r"[【\[<〈「『(（※]\s*작\s*성\s*(?:방\s*법|요\s*령|안\s*내|예\s*시)\s*[】\]>〉」』)）:：]?")
_PLACEHOLDER = re.compile(r"[OＯ〇◯]{3,}|(?<![가-힣])[○◦]{2,}|[△▲]{2,}|[□]{3,}|[xX×]{3,}")
_GUIDE_TEXT = re.compile(r"(?<![A-Za-z])(?:ex|e\.g)\s*[.)]|(?:^|[\s(（\[])(?:예|예시)\s*[)）:]|"
                         r"(?:기재|작성|입력|기술|서술)\s*(?:하시오|하십시오|바람|바랍니다|요망|할\s*것)")
_CONT = re.compile(r"[(（]\s*(?:이어서|계속|續|continued?)\s*[)）]", re.I)
_ROMAN = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ"
_DOTNUM = re.compile(r"^\s*(\d{1,2}(?:\s*\.\s*\d{1,2}){0,3})\s*[.．]?(?=\s)")
_BUL_A = re.compile(r"^\s*[□■○●◦◇◆❍▪•∙ㅇ\-–]\s*\S")
_BUL_B = re.compile(r"^\s*(?:\d{1,2}[.)]|[가-하][.)]|[(（]\d{1,2}[)）]|[(（][가-하][)）]|[①-⑳])\s*\S")
_SENT = re.compile(r"(?<=[.!?。])\s+|\n")
CHARS_PER_PAGE = 1000          # 쪽 근사: 공백 뺀 1,000자 ≈ A4 한 쪽(표·여백 섞인 계획서 기준 대략값)


def text_blocks(text: str) -> list[Block]:
    """글 파일(.txt·.md) 정답을 서식 점검용 블록으로 — markdown 표(| … |)와 HTML 표(<table>, 합침·안에 든 표 포함)를 표로 읽는다.
    채점(score 의 수치·글 겹침)은 지금처럼 read_blocks 의 줄 단위를 쓰고, 이것은 양식·서식 점검에만 쓴다."""
    out: list[Block] = []
    lines = norm(text).splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i]
        if "<table" in ln.lower():
            chunk, depth = [], 0
            while i < len(lines):
                chunk.append(lines[i])
                depth += len(re.findall(r"<table\b", lines[i], re.I)) - len(re.findall(r"</table>", lines[i], re.I))
                i += 1
                if depth <= 0:
                    break
            out += _html_tables("\n".join(chunk))
            continue
        if ln.strip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            if rows:
                out.append(Block("table", " | ".join(" ".join(r) for r in rows), rows))
            continue
        t = re.sub(r"\s+", " ", re.sub(r"^\s*#+\s*", "", ln)).strip()
        if t:
            out.append(Block("p", t))
        i += 1
    return out


def _html_tables(html: str) -> list[Block]:
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.stack: list[dict] = []
            self.done: list[dict] = []

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if tag == "table":
                self.stack.append({"rows": [], "spans": []})
            elif not self.stack:
                return
            elif tag == "tr":
                self.stack[-1]["rows"].append([])
                self.stack[-1]["spans"].append([])
            elif tag in ("td", "th"):
                t = self.stack[-1]
                if not t["rows"]:
                    t["rows"].append([]); t["spans"].append([])
                t["rows"][-1].append("")
                t["spans"][-1].append((int(a.get("colspan") or 1), int(a.get("rowspan") or 1)))
            elif tag == "br":
                self.handle_data(" ")

        def handle_endtag(self, tag):
            if tag == "table" and self.stack:
                self.done.append(self.stack.pop())

        def handle_data(self, data):
            if self.stack and self.stack[-1]["rows"] and self.stack[-1]["rows"][-1]:
                self.stack[-1]["rows"][-1][-1] += data

    p = P()
    p.feed(html)
    p.close()
    while p.stack:
        p.done.append(p.stack.pop())
    out = []
    for t in reversed(p.done):          # 바깥 표가 마지막에 닫히므로 거꾸로 — 바깥 먼저
        rows = [[re.sub(r"\s+", " ", c).strip() for c in r] for r in t["rows"]]
        out.append(Block("table", " | ".join(" ".join(r) for r in rows), rows, t["spans"]))
    return out


def format_blocks(path: Path) -> list[Block]:
    """양식·서식 점검용 블록 — hwpx·pdf 는 read_blocks 그대로, 글 파일은 표까지 읽는 text_blocks."""
    p = Path(path)
    data = p.read_bytes()
    if p.suffix.lower() in (".txt", ".md") and data[:2] != b"PK":
        return text_blocks(data.decode("utf-8", "replace"))
    return read_blocks(p)


def _blank_cell(c: str) -> bool:
    t = c.strip()
    return not t or bool(PENDING.fullmatch(t)) or not re.sub(r"[\s\-–_.·:：/○◦O〇□△xX×()（）]", "", t)


def _row_widths(rows: list[list[str]], spans: list[list[tuple[int, int]]]) -> list[int]:
    """행마다 차지한 열 수 — 위에서 내려온 행 합침 자리까지 센다. 합침 정보가 없으면 칸 수."""
    if not spans or len(spans) != len(rows) or any(len(s) != len(r) for s, r in zip(spans, rows)):
        return [len(r) for r in rows]
    occ: dict[int, set[int]] = {}
    for ri, sp in enumerate(spans):
        c = 0
        for cs, rs in sp:
            while c in occ.get(ri, set()):
                c += 1
            for dr in range(max(1, rs)):
                occ.setdefault(ri + dr, set()).update(range(c, c + max(1, cs)))
            c += max(1, cs)
    return [max(occ.get(ri, {-1})) + 1 for ri in range(len(rows))]


def _next_ok(prev: tuple, cur: tuple) -> bool:
    """번호 차례가 자연스러운가 — 한 단계 아래로 1부터(2.1 → 2.1.1), 같은 단계나 위 단계에서 하나 늘기(2.1.2 → 2.1.3 · 2.2 · 3),
    그 뒤에 1 이 이어 붙는 것(2.1.2 → 2.2.1), 새로 1 부터 시작하는 맨 단계 목록(→ 1.)."""
    if not prev or cur == (1,) or cur == (1,) * len(cur):
        return True
    for k in range(len(prev) + 1):
        if k < len(prev):
            base = prev[:k] + (prev[k] + 1,)
        else:
            base = prev
        if cur[:len(base)] == base and all(x == 1 for x in cur[len(base):]) and (k < len(prev) or len(cur) > len(prev)):
            return True
    return False


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT.split(text) if s and s.strip()]


def format_check(blocks: list[Block], top: int = 5) -> dict:
    """양식·서식 품질을 기계로 센다 — 안내 잔재·제목 겹침·번호 이상·빈 서식 표·깨진 표·되풀이 문장·개조식 혼용·쪽수 근사.
    examples 는 항목마다 앞에서부터 top 개(절 제목, 글)."""
    cur = bsec = "(머리)"
    guide: list[tuple[str, str]] = []
    titles: dict[str, list[str]] = {}
    cont: list[tuple[str, str]] = []
    numbad: list[tuple[str, str]] = []
    empty_t: list[tuple[str, str]] = []
    half_t: list[tuple[str, str]] = []
    broken: list[tuple[str, str]] = []
    sent_n: dict[str, int] = {}
    sent_at: dict[str, str] = {}
    bullets: dict[str, list[int]] = {}
    prev_num: tuple = ()
    tables = 0
    chars = 0

    def guide_hits(where: str, text: str):
        if _GUIDE_BOX.search(text) or _PLACEHOLDER.search(text) or _GUIDE_TEXT.search(text):
            guide.append((where, text[:80]))

    for b in blocks:
        if b.kind == "p":
            chars += len(re.sub(r"\s+", "", b.text))
            heading = is_heading(b) and bool(head_key(b.text)) and not _GUIDE_BOX.search(b.text)
            if heading and re.match(r"^\s*[가-하]\s*[.．]", b.text):
                bullets.setdefault(bsec, [0, 0])[1] += 1      # 「가.」 줄은 개조식 부호로도 센다(절은 그대로)
            elif heading:
                bsec = b.text
            if heading:
                cur = b.text
                full = re.sub(r"\s+", "", _CONT.sub("", b.text))
                titles.setdefault(full, []).append(b.text)
                if _CONT.search(b.text):
                    cont.append((b.text, b.text))
                if b.text.lstrip()[:1] in _ROMAN:
                    prev_num = ()
                m = _DOTNUM.match(b.text)
                if m:
                    num = tuple(int(x) for x in re.findall(r"\d+", m.group(1)))
                    if not _next_ok(prev_num, num):
                        numbad.append((cur, f"{'.'.join(map(str, prev_num))} 다음 {'.'.join(map(str, num))}"))
                    prev_num = num
                guide_hits(cur, b.text)
                continue
            guide_hits(cur, b.text)
            st = bullets.setdefault(bsec, [0, 0])
            if _BUL_A.match(b.text):
                st[0] += 1
            elif _BUL_B.match(b.text):
                st[1] += 1
            for s in _sentences(b.text):
                k = re.sub(r"\s+", " ", s)
                if len(re.sub(r"\s+", "", PENDING.sub("", k))) >= 20:
                    sent_n[k] = sent_n.get(k, 0) + 1
                    sent_at.setdefault(k, cur)
            continue
        # 표
        cells = [c for r in b.rows for c in r]
        chars += sum(len(re.sub(r"\s+", "", c)) for c in cells)
        for c in cells:
            if c.strip():
                guide_hits(cur, c)
            for s in _sentences(c):
                k = re.sub(r"\s+", " ", s)
                if len(re.sub(r"\s+", "", PENDING.sub("", k))) >= 20:
                    sent_n[k] = sent_n.get(k, 0) + 1
                    sent_at.setdefault(k, cur)
        if len(cells) <= 1:                      # 한 칸짜리(글 상자)는 표 점검에서 뺀다
            continue
        tables += 1
        head = " / ".join(c for c in b.rows[0] if c)[:60] if b.rows else ""
        vals = [c for r in b.rows[1:] for c in (r[1:] if len(r) > 1 else r)]
        if vals:
            blank = sum(1 for c in vals if _blank_cell(c))
            if blank == len(vals):
                empty_t.append((cur, f"{head} (값 칸 {len(vals)}개 모두 빔)"))
            if blank * 2 > len(vals):
                half_t.append((cur, f"{head} (값 칸 {blank}/{len(vals)} 빔)"))
        w = _row_widths(b.rows, b.spans)
        if len(set(w)) > 1:
            broken.append((cur, f"{head} (행별 열 수 {'·'.join(map(str, w[:8]))}{'…' if len(w) > 8 else ''})"))
    dups = [(v[0], f"{len(v)}번") for v in titles.values() if len(v) >= 2]
    rep2 = sorted(((k, n) for k, n in sent_n.items() if n >= 2), key=lambda x: -x[1])
    rep3 = [x for x in rep2 if x[1] >= 3]
    mixed = [(t, f"□○- 꼴 {a}줄 · 1.가. 꼴 {c}줄") for t, (a, c) in bullets.items() if a >= 2 and c >= 2]
    pending = sum(len(PENDING.findall(b.text if b.kind == "p" else " ".join(c for r in b.rows for c in r))) for b in blocks)

    def ex(lst):
        return [{"section": w[:50], "text": t[:80]} for w, t in lst[:top]]

    return {
        "guide_left": len(guide), "dup_titles": len(dups), "cont_titles": len(cont), "num_jumps": len(numbad),
        "tables": tables, "empty_tables": len(empty_t), "half_empty_tables": len(half_t), "broken_tables": len(broken),
        "repeat_sentences": len(rep3), "dup_sentences": len(rep2), "pending": pending, "mixed_bullets": len(mixed),
        "chars": chars, "pages": round(chars / CHARS_PER_PAGE, 1),
        "examples": {
            "guide_left": ex(guide), "dup_titles": ex(dups), "cont_titles": ex(cont), "num_jumps": ex(numbad),
            "empty_tables": ex(empty_t), "half_empty_tables": ex(half_t), "broken_tables": ex(broken),
            "repeat_sentences": [{"section": sent_at[k][:50], "text": f"{n}번: {k[:70]}"} for k, n in rep2[:top]],
            "mixed_bullets": ex(mixed),
        },
        "_guide_texts": [t for _, t in guide], "_sent": sent_n, "_sent_at": sent_at,
    }


FORMAT_KEYS = ["guide_left", "dup_titles", "cont_titles", "num_jumps", "tables", "empty_tables", "half_empty_tables",
               "broken_tables", "repeat_sentences", "dup_sentences", "pending", "mixed_bullets", "chars", "pages"]


def format_compare(answer_blocks: list[Block], result_blocks: list[Block], top: int = 5) -> dict:
    """결과·정답 양식 점검을 나란히 — {result:{…}, answer:{…}, guide_left_extra, pages_ratio, examples}.
    guide_left_extra: 결과 안내 잔재 가운데 정답에 같은 글(공백 뗀 앞 40자)로 남아 있지 않은 것 수(정답 양식에도 남은 상자는 뺀다)."""
    r, a = format_check(result_blocks, top), format_check(answer_blocks, top)
    pool: dict[str, int] = {}
    for t in a.pop("_guide_texts"):
        k = re.sub(r"\s+", "", t)[:40]
        pool[k] = pool.get(k, 0) + 1
    extra = 0
    for t in r.pop("_guide_texts"):
        k = re.sub(r"\s+", "", t)[:40]
        if pool.get(k):
            pool[k] -= 1
        else:
            extra += 1
    # 되풀이 문장 가운데 정답에 아예 없는 것(양식에 원래 있는 소제목·범례가 여러 번 나오는 것은 뺀다)
    # 견줄 때는 글자·숫자만(정답 글 파일의 「\~」·가운뎃점·줄바꿈 차이를 무시), 정답 글 어딘가에 들어 있으면 양식 글로 본다.
    a.pop("_sent"), a.pop("_sent_at")
    r_sent, r_at = r.pop("_sent"), r.pop("_sent_at")
    a_all = re.sub(r"[\W_]+", "", "".join(b.text if b.kind == "p" else "".join(c for row in b.rows for c in row) for b in answer_blocks))
    new_rep = sorted(((k, n) for k, n in r_sent.items() if n >= 2 and re.sub(r"[\W_]+", "", k) not in a_all), key=lambda x: -x[1])
    r["examples"]["repeat_sentences"] = [{"section": r_at[k][:50], "text": f"{n}번: {k[:70]}"} for k, n in new_rep[:top]]
    out = {"result": {k: r[k] for k in FORMAT_KEYS}, "answer": {k: a[k] for k in FORMAT_KEYS},
           "guide_left_extra": extra,
           "repeat_sentences_extra": sum(1 for _, n in new_rep if n >= 3), "dup_sentences_extra": len(new_rep),
           "pages_ratio": round(r["chars"] / a["chars"], 2) if a["chars"] else None,
           "chars_per_page": CHARS_PER_PAGE,
           "examples": r["examples"]}
    return out


def _safe_format_blocks(p: Path, fallback: list[Block]) -> list[Block]:
    try:
        return format_blocks(p)
    except Exception:
        return fallback


def _safe_blocks(p: Path) -> list[Block]:
    try:
        return read_blocks(p)
    except Exception:
        return []


def _pct(v) -> str:
    return "-" if v is None else f"{v * 100:.0f}%"


_FORMAT_LABELS = [
    ("guide_left", "양식 안내 잔재(작성방법 상자·자리표시·「기재 바람」 같은 안내)"),
    ("dup_titles", "같은 절 제목이 두 번 이상 나온 제목"),
    ("cont_titles", "「(이어서)」 같은 덧붙은 제목"),
    ("num_jumps", "번호가 건너뛰거나 거꾸로 간 곳"),
    ("tables", "표(한 칸짜리 글 상자 뺌)"),
    ("empty_tables", "값 칸이 모두 빈 표"),
    ("half_empty_tables", "값 칸 절반 넘게 빈 표"),
    ("broken_tables", "행마다 열 수가 다른 깨진 표(합침 반영)"),
    ("repeat_sentences", "세 번 이상 나온 문장(20자 이상)"),
    ("dup_sentences", "두 번 이상 나온 문장(20자 이상)"),
    ("pending", "「확인 필요」(문서 전체)"),
    ("mixed_bullets", "한 절 안 개조식 부호 혼용(□○- 꼴과 1.가. 꼴)"),
]
_FORMAT_EX = [("guide_left", "안내 잔재"), ("dup_titles", "제목 겹침"), ("cont_titles", "덧붙은 제목"), ("num_jumps", "번호 이상"),
              ("empty_tables", "빈 표"), ("half_empty_tables", "절반 넘게 빈 표"), ("broken_tables", "깨진 표"),
              ("repeat_sentences", "되풀이 문장(정답에 없는 것)"), ("mixed_bullets", "부호 혼용")]


def format_md(f: dict, top: int = 3) -> list[str]:
    """「양식·서식」 소절 — 항목마다 결과/정답 한 줄, 그 아래 상위 사례."""
    r, a = f["result"], f["answer"]
    lines = ["### 양식·서식", "", "| 항목 | 결과 | 정답 |", "|---|---|---|"]
    for k, label in _FORMAT_LABELS:
        extra = {"guide_left": f" (정답에 없는 글 {f.get('guide_left_extra')})",
                 "repeat_sentences": f" (정답에 없는 문장 {f.get('repeat_sentences_extra')})",
                 "dup_sentences": f" (정답에 없는 문장 {f.get('dup_sentences_extra')})"}.get(k, "")
        lines.append(f"| {label} | {r[k]}{extra} | {a[k]} |")
    ratio = f" · 정답 대비 {f['pages_ratio'] * 100:.0f}%" if f.get("pages_ratio") is not None else ""
    lines.append(f"| 쪽수 근사(공백 뺀 {f['chars_per_page']:,}자 = 1쪽) | {r['pages']}쪽 ({r['chars']:,}자){ratio} | {a['pages']}쪽 ({a['chars']:,}자) |")
    ex = f.get("examples") or {}
    shown = [(label, ex.get(k) or []) for k, label in _FORMAT_EX if ex.get(k)]
    if shown:
        lines += ["", "결과 사례(항목마다 앞에서부터):"]
        for label, items in shown:
            for it in items[:top]:
                lines.append(f"- {label} · {it['section'].replace('|', '/')} · {it['text'].replace('|', '/')}")
    return lines


def report_md(res: dict, name: str = "", run: dict | None = None) -> str:
    s = res["summary"]
    lines = [f"# 문서 작성 시험 비교{(' · ' + name) if name else ''}", ""]
    if run:
        lines += [f"- 대화 {run.get('session_id')} · 프로젝트 {run.get('project_id')} · 요청 {len(run.get('turns') or [])}개 · "
                  f"걸린 시간 합 {sum(t.get('seconds', 0) for t in run.get('turns') or [])}초", ""]
    lines += [
        "## 요약", "",
        f"- 정답 절 {s['answer_sections']}개 가운데 결과에서 찾은 절 {s['matched']}개, 글을 채운 절 {s['filled']}개",
        f"- 정답 수치 {s['num_total']}개 가운데 결과 같은 절에 나온 것 {s['num_hit']}개({_pct(s['num_hit_rate'])})",
        f"- 정답·근거 어디에도 없는 결과 수치 {s['num_only']}개(지어낸 수치 의심 — 절별 표에서 확인)",
        f"- 「확인 필요」 {s['pending']}곳",
        f"- 글 겹침(정답 문자 3글자 묶음 재현율) 평균 {_pct(s['recall3'])}",
        f"- 표 칸 채움 {_pct(s['table_fill'])} (머리줄 뺀 칸 {s['table_cells']}개)",
    ]
    if s["unmatched_result"]:
        lines.append("- 정답에 없는 결과 절: " + ", ".join(s["unmatched_result"][:12]))
    if s.get("format"):
        lines += [""] + format_md(s["format"])
    lines += ["", "## 절별", "", "| 정답 절 | 결과 절 | 채움(글자/정답) | 수치 맞음 | 근거 밖 수치 | 확인 필요 | 글 겹침 | 표 칸 |",
              "|---|---|---|---|---|---|---|---|"]
    for x in res["sections"]:
        lines.append("| {t} | {r} | {f} {c}/{ac} | {h}/{n} | {o} | {p} | {g} | {tf} |".format(
            t=x["title"][:40].replace("|", "/"), r=(x["result_title"][:40] or "(없음)").replace("|", "/"),
            f="O" if x["filled"] else "X", c=x["chars"], ac=x["answer_chars"], h=x["num_hit"], n=x["num_total"],
            o=(", ".join(x["num_only"][:4]) + (" 외" if x["num_only_n"] > 4 else "")) or "-", p=x["pending"],
            g=_pct(x["recall3"]), tf=f"{x['table_full']}/{x['table_cells']}" if x["table_cells"] else "-"))
    lines += ["", "숫자는 모두 기계 산출이다(모델 채점 없음). 절은 제목 열쇠(번호·기호 뗀 글자)로 맞추고, 같지 않으면 글자 두 개 묶음 겹침이 큰 것으로 맞춘다."]
    return "\n".join(lines) + "\n"


# ── 묶음 폴더 ──
@dataclass
class EvalSet:
    root: Path

    @property
    def blank(self) -> Path:
        return self._one("blank")

    @property
    def answer(self) -> Path | None:
        try:
            return self._one("answer")
        except FileNotFoundError:
            return None

    def _one(self, stem: str) -> Path:
        for ext in (".hwpx", ".pdf", ".hwp", ".txt"):
            p = self.root / f"{stem}{ext}"
            if p.exists():
                return p
        raise FileNotFoundError(f"{self.root}/{stem}.hwpx(또는 .pdf) 가 없습니다")

    @property
    def evidence(self) -> list[Path]:
        d = self.root / "evidence"
        return sorted(p for p in d.iterdir() if p.is_file() and not p.name.startswith(".")) if d.is_dir() else []

    @property
    def materials(self) -> list[Path]:
        """그 밖에 담당자가 함께 올리는 자료(계획서에 넣을 그림 파일 등) — materials/ 폴더. 근거 비교(score)에는 쓰지 않는다."""
        d = self.root / "materials"
        return sorted(p for p in d.iterdir() if p.is_file() and not p.name.startswith(".")) if d.is_dir() else []

    @property
    def meta(self) -> dict:
        p = self.root / "meta.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def prompts(self) -> list[dict]:
        """요청 목록 [{text, effort, name}].
        - prompts/ 폴더가 있으면 그 안 파일(.txt·.md, 이름 차례) 하나가 요청 하나 — 표·여러 줄이 든 긴 요청(11-11 특성화 86단계).
          파일 첫 줄이 「[꼼꼼]」 이면 답변 깊이 꼼꼼하게.
        - 없으면 prompts.txt 한 줄에 한 요청 — 빈 줄·「#」 줄은 건너뛰고, 「[꼼꼼]」·「[deep]」 머리는 답변 깊이 꼼꼼하게."""
        d = self.root / "prompts"
        if d.is_dir():
            out = []
            for f in sorted(x for x in d.iterdir() if x.suffix in (".txt", ".md") and not x.name.startswith(".")):
                t = f.read_text(encoding="utf-8").strip()
                effort = "fast"
                m = re.match(r"^\[(꼼꼼|deep|빠르게|fast)\]\s*", t)
                if m:
                    effort = "deep" if m.group(1) in ("꼼꼼", "deep") else "fast"
                    t = t[m.end():].strip()
                if t:
                    out.append({"text": t, "effort": effort, "name": f.stem})
            if not out:
                raise ValueError(f"{d} 에 요청이 없습니다")
            return out
        p = self.root / "prompts.txt"
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            t = line.strip()
            if not t or t.startswith("#"):
                continue
            effort = "fast"
            m = re.match(r"^\[(꼼꼼|deep|빠르게|fast)\]\s*", t)
            if m:
                effort = "deep" if m.group(1) in ("꼼꼼", "deep") else "fast"
                t = t[m.end():]
            out.append({"text": t, "effort": effort})
        if not out:
            raise ValueError(f"{p} 에 요청이 없습니다")
        return out
