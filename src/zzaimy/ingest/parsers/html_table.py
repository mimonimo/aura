"""HTML 표 → 셀 그리드 변환.

MinerU는 표를 HTML로 내보낸다. rowspan/colspan을 반영해 셀을 그리드
좌표에 배치해야 표 구조 보존 여부를 Docling 결과와 같은 기준으로
채점할 수 있다. 표준 라이브러리 html.parser만 쓴다.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

from zzaimy.ingest.parsers.base import ParsedTable, TableCell


def _span(v: str | None) -> int:
    """rowspan·colspan 값 — 「2」「"2"」「2px」 꼴도 숫자만, 없거나 이상하면 1(판독 모델 출력은 속성이 지저분하다)."""
    m = re.search(r"\d+", str(v or ""))
    return max(1, min(int(m.group()), 50)) if m else 1


class _TableHTMLParser(HTMLParser):
    """맨 바깥 표 하나의 칸 격자. 칸 안에 든 표(판독 모델이 도식 칸을 표 속 표로 옮긴 꼴)는 따로 칸을 만들지 않고
    그 칸의 글로 넣는다 — 안쪽 칸은 「 / 」, 안쪽 행·<br> 은 줄 바꿈. <table> 없이 <tr>·<td> 만 온 조각도 읽는다."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cells: list[TableCell] = []
        self._row = -1
        self._col = 0
        self._depth = 0                               # <table> 깊이 — 2 이상이면 칸 안의 표
        self._occupied: set[tuple[int, int]] = set()  # rowspan이 점유한 좌표
        self._current: dict | None = None
        self._text_parts: list[str] = []

    def _inner(self) -> bool:
        return self._depth >= 2 and self._current is not None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._depth += 1
            if self._inner():
                self._text_parts.append("\n")
            return
        if tag == "br" and self._current is not None:
            self._text_parts.append("\n")
            return
        if self._inner():                             # 칸 안 표의 행·칸 — 바깥 칸의 글로
            if tag == "tr":
                self._text_parts.append("\n")
            elif tag in ("td", "th"):
                self._text_parts.append(" / ")
            return
        if tag == "tr":
            self._close_cell()
            self._row += 1
            self._col = 0
        elif tag in ("td", "th"):
            self._close_cell()
            if self._row < 0:                         # <tr> 없이 칸부터 온 조각
                self._row, self._col = 0, 0
            attr = dict(attrs)
            col = self._col
            while (self._row, col) in self._occupied:
                col += 1
            row_span = _span(attr.get("rowspan"))
            col_span = _span(attr.get("colspan"))
            self._current = {
                "row": self._row,
                "col": col,
                "row_span": row_span,
                "col_span": col_span,
                "is_header": tag == "th",
            }
            self._text_parts = []
            for dr in range(row_span):
                for dc in range(col_span):
                    self._occupied.add((self._row + dr, col + dc))
            self._col = col + col_span

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br" and self._current is not None:
            self._text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._current is not None:
            self._text_parts.append(data)

    def _close_cell(self) -> None:
        if self._current is not None:
            raw = "".join(self._text_parts)
            lines = [" ".join(ln.replace(" / ", "\0").split()).replace("\0", " / ").strip(" /") for ln in raw.splitlines()]
            self.cells.append(TableCell(text="\n".join(ln for ln in lines if ln).strip(), **self._current))
            self._current = None

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            if self._depth >= 2 and self._current is not None:
                self._text_parts.append("\n")
            self._depth = max(0, self._depth - 1)
            if self._depth == 0:
                self._close_cell()
            return
        if self._inner():
            return
        if tag in ("td", "th"):
            self._close_cell()


def parse_html_table(html: str, page_no: int) -> ParsedTable:
    """HTML `<table>` 하나를 ParsedTable로 변환한다."""
    parser = _TableHTMLParser()
    parser.feed(html)
    parser.close()
    parser._close_cell()
    cells = tuple(parser.cells)
    n_rows = max((c.row + c.row_span for c in cells), default=0)
    n_cols = max((c.col + c.col_span for c in cells), default=0)
    return ParsedTable(page_no=page_no, n_rows=n_rows, n_cols=n_cols, cells=cells)


# 표를 이루는 태그 — 글 속에 이것이 남으면 판독 모델·MinerU 의 HTML 표가 풀리지 않은 것이다
TABLE_TAG = re.compile(r"</?\s*(?:table|thead|tbody|tfoot|tr|td|th|caption|colgroup|col)\b[^>]*>", re.I)
_OPEN_TABLE = re.compile(r"<\s*table\b[^>]*>", re.I)
_CLOSE_TABLE = re.compile(r"<\s*/\s*table\s*>", re.I)
_ROW_OR_CELL = re.compile(r"<\s*(?:tr|td|th)\b[^>]*>", re.I)


def html_table_spans(text: str) -> list[tuple[int, int]]:
    """글 속 HTML 표 자리(시작, 끝) — <table> 은 짝을 세어 바깥 표 끝까지(칸 안 표까지 한 덩어리), 닫는 태그가 없으면 글 끝까지.
    <table> 없이 <tr>·<td> 로 시작한 조각은 표 태그가 이어지는 마지막 자리까지."""
    spans: list[tuple[int, int]] = []
    i, n = 0, len(text or "")
    while i < n:
        m_open = _OPEN_TABLE.search(text, i)
        m_row = _ROW_OR_CELL.search(text, i)
        if not m_open and not m_row:
            break
        if m_open and (not m_row or m_open.start() <= m_row.start()):
            depth, j, start = 0, m_open.start(), m_open.start()
            end = n
            while j < n:
                o = _OPEN_TABLE.search(text, j)
                c = _CLOSE_TABLE.search(text, j)
                if c is None:
                    break
                if o is not None and o.start() < c.start():
                    depth += 1
                    j = o.end()
                    continue
                depth -= 1
                j = c.end()
                if depth <= 0:
                    end = j
                    break
            spans.append((start, end))
            i = end
        else:                                         # <table> 없는 행·칸 조각
            start, end = m_row.start(), m_row.end()
            for t in TABLE_TAG.finditer(text, m_row.end()):
                gap = text[end:t.start()]
                # 빈 줄이나 칸 밖의 긴 글을 사이에 둔 먼 태그는 다른 조각이다 — 사이 본문까지 표로 삼키지 않는다
                if _OPEN_TABLE.match(t.group()) or "\n\n" in gap or len(gap.strip()) > 300:
                    break
                end = t.end()
            spans.append((start, end))
            i = end
    return spans


def _rows_text(t: ParsedTable) -> str:
    """칸 격자 → 행마다 「 | 」 로 이은 줄. 병합 칸은 처음 자리에만."""
    rows: dict[int, list[tuple[int, str]]] = {}
    for c in t.cells:
        rows.setdefault(c.row, []).append((c.col, " ".join(c.text.split())))
    out = []
    for r in sorted(rows):
        vals = [v for _c, v in sorted(rows[r])]
        if any(vals):
            out.append(" | ".join(vals))
    return "\n".join(out)


def flatten_html_tables(text: str) -> str:
    """글 속 HTML 표를 행 줄(「a | b | c」)로 풀고, 그래도 남은 표 태그는 걷어 낸다. 표 태그가 없으면 그대로 돌려준다.
    그림 판독·MinerU 글이 본문·검토 입력·그림 글로 들어갈 때 <td>·<tr> 이 그대로 보이지 않게."""
    if not text or not TABLE_TAG.search(text):
        return text
    parts: list[str] = []
    last = 0
    for s, e in html_table_spans(text):
        parts.append(text[last:s])
        try:
            rows = _rows_text(parse_html_table(text[s:e], page_no=1))
        except Exception:
            rows = ""
        if not rows:
            rows = " ".join(TABLE_TAG.sub(" ", text[s:e]).split())
        parts.append(("\n" if parts and parts[-1] and not parts[-1].endswith("\n") else "") + rows + "\n")
        last = e
    parts.append(text[last:])
    out = TABLE_TAG.sub(" ", "".join(parts))
    out = re.sub(r"[ \t]+\n", "\n", out)
    return re.sub(r"\n{3,}", "\n\n", out).strip()
