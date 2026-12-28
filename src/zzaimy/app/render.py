"""추출 결과 렌더링 — doc_chunks를 문서 모양의 HTML 블록으로 바꾼다.

표 조각은 JSON 구조({n_rows, n_cols, cells})로 저장되며, 병합 셀(rowspan/colspan)과
머리글(th)을 유지한 채 실제 표로 그린다. 셀 내용은 전부 이스케이프한다.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict

from markupsafe import Markup, escape


# 판독 본문의 그림 자리(![image](image_001.jpg)) — 글자 그대로 보이면 안 된다. 그림이 플랫폼에 있으면 그림으로, 없으면 「[그림]」
_IMG_REF = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")


def _img_refs(escaped: str, doc_id: int | None = None, assets: dict[str, int] | None = None) -> str:
    """이스케이프된 글의 그림 자리를 바꾼다 — 그림 이름은 이스케이프된 글에서 꺼내므로 따로 끼워 넣을 글자가 없다."""
    def sub(m: re.Match) -> str:
        aid = (assets or {}).get(m.group(1).rsplit("/", 1)[-1])
        if doc_id is not None and aid is not None:
            return f'<img src="/doc/{int(doc_id)}/asset/{int(aid)}" alt="그림" style="max-width:100%; height:auto;">'
        return '<span class="img-ref" title="원본의 그림 자리">[그림]</span>'
    return _IMG_REF.sub(sub, escaped)


def _rich(text: str, doc_id: int | None = None, assets: dict[str, int] | None = None) -> Markup:
    """이스케이프 후 **굵게**만 살린다 — 비전 판독의 강조 보존. 그림 자리는 그림·「[그림]」 으로."""
    escaped = str(escape(text))
    return Markup(_img_refs(re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped), doc_id, assets))


_TOC_LINE = re.compile(r"[·.…]{3,}\s*\d{1,3}")


def _toc_html(rows: dict[int, list], n_rows: int) -> Markup:
    """목차 표 → 항목·쪽번호 목록. 2단 목차는 열 우선(왼쪽 열 먼저)으로 읽는다."""
    cols: dict[int, list[str]] = defaultdict(list)
    for r in range(n_rows):
        for c, _rs, _cs, _hd, txt in sorted(rows.get(r, [])):
            if str(txt).strip():
                cols[c].append(str(txt))
    items: list[tuple[str, str]] = []
    for c in sorted(cols):
        for cell in cols[c]:
            # 셀 안에 여러 항목이 붙어 있으면 '제목 ···· 쪽수' 단위로 자른다
            for m in re.finditer(r"(.+?)[·.…]{3,}\s*(\d{1,3})", cell):
                title = m.group(1).strip(" ·.…-")
                if title:
                    items.append((title, m.group(2)))
    if not items:
        return Markup('<pre class="doc-text">{}</pre>').format(
            "\n".join(t for col in cols.values() for t in col)
        )
    parts = ['<div class="extract-toc"><div class="extract-toc-title">목차</div>']
    for title, page in items:
        parts.append(
            f'<div class="toc-row"><span class="toc-t">{escape(title)}</span>'
            f'<span class="toc-p">{escape(page)}</span></div>'
        )
    parts.append("</div>")
    return Markup("".join(parts))


def table_html(content: str, doc_id: int | None = None, assets: dict[str, int] | None = None) -> Markup:
    try:
        data = json.loads(content)
        cells = data["cells"]
        n_rows = int(data["n_rows"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        # 구조를 못 읽으면 원문 그대로 (구버전 조각 호환)
        return Markup('<pre class="doc-text">{}</pre>').format(content)

    rows: dict[int, list] = defaultdict(list)
    from zzaimy.app.text_repair import normalize_numbering

    for r, c, rs, cs, hd, txt in cells:
        rows[int(r)].append((int(c), int(rs), int(cs), bool(hd), normalize_numbering(str(txt))))

    # 목차 표 감지 — 점선 리더(····)+쪽번호 셀이 많으면 표 대신 목차로 그린다
    all_texts = [str(t) for *_, t in cells if str(t).strip()]
    n_toc = sum(1 for t in all_texts if _TOC_LINE.search(t))
    if all_texts and n_toc * 2 >= len(all_texts):
        return _toc_html(rows, int(data["n_rows"]))

    col_w = data.get("col_w") or []
    if col_w:
        # 괘선 직독의 원본 열 폭 비율 — 고정 레이아웃이어야 비율이 지켜진다
        parts = [
            '<div class="table-scroll">'
            '<table class="extract" style="table-layout:fixed; width:100%;">'
            "<colgroup>"
        ]
        for w in col_w:
            parts.append(f'<col style="width:{w * 100:.2f}%;">')
        parts.append("</colgroup>")
    else:
        parts = ['<div class="table-scroll"><table class="extract">']
    occupied: set[tuple[int, int]] = set()
    n_cols = int(data.get("n_cols") or max((int(c) + int(cs) for _, c, _, cs, _, _ in cells), default=0))
    # 양식 표의 빈 줄(적을 칸만 그어 둔 줄)이 셋 이상 이어지면 한 줄 「빈 줄 N개」 로 접는다.
    # 병합 칸이 걸친 줄과 글자가 있는 줄은 그대로 그린다 — 표 모양은 원문 보기에서 확인한다
    spanned: set[int] = set()
    texted: set[int] = set()
    for r, _c, rs, _cs, _hd, txt in cells:
        if int(rs) > 1:
            spanned.update(range(int(r), int(r) + int(rs)))
        if str(txt).strip():
            texted.add(int(r))
    blank = [r not in spanned and r not in texted for r in range(n_rows)]
    fold: dict[int, int] = {}                     # 접는 묶음의 첫 줄 → 줄 수
    r = 0
    while r < n_rows:
        if blank[r]:
            end = r
            while end + 1 < n_rows and blank[end + 1]:
                end += 1
            if end - r + 1 >= 3:
                fold[r] = end - r + 1
            r = end + 1
        else:
            r += 1
    skip = {i for start, n in fold.items() for i in range(start, start + n)}
    for r in range(n_rows):
        if r in fold:
            parts.append(f'<tr class="extract-fold"><td colspan="{max(n_cols, 1)}">빈 줄 {fold[r]}개</td></tr>')
        if r in skip:
            continue
        parts.append("<tr>")
        cursor = 0
        for c, rs, cs, hd, txt in sorted(rows.get(r, [])):
            while cursor < c:
                if (r, cursor) not in occupied:
                    parts.append('<td></td>')
                cursor += 1
            tag = "th" if hd else "td"
            attrs = (f' rowspan="{rs}"' if rs > 1 else "") + (
                f' colspan="{cs}"' if cs > 1 else ""
            )
            parts.append(f"<{tag}{attrs}>{_img_refs(str(escape(txt)), doc_id, assets)}</{tag}>")
            for dr in range(rs):
                for dc in range(cs):
                    occupied.add((r + dr, c + dc))
            cursor = c + cs
        while cursor < n_cols:
            if (r, cursor) not in occupied:
                parts.append('<td></td>')
            cursor += 1
        parts.append("</tr>")
    parts.append("</table></div>")
    return Markup("".join(parts))


def table_csv(content: str) -> str:
    """표 JSON → CSV (엑셀 호환, 병합 셀은 좌상단 셀에만 값)."""
    import csv
    import io

    data = json.loads(content)
    grid = [["" for _ in range(int(data["n_cols"]))] for _ in range(int(data["n_rows"]))]
    for r, c, _rs, _cs, _hd, txt in data["cells"]:
        if int(r) < len(grid) and int(c) < len(grid[0]):
            grid[int(r)][int(c)] = str(txt)
    buf = io.StringIO()
    csv.writer(buf).writerows(grid)
    return buf.getvalue()


def table_grid(data: dict, fill_spans: bool = False) -> list[list[str]]:
    """표 JSON → 2차원 문자열 격자. fill_spans면 병합 범위 전체에 같은 값을 채운다."""
    n_rows, n_cols = int(data["n_rows"]), int(data["n_cols"])
    grid = [["" for _ in range(n_cols)] for _ in range(n_rows)]
    for r, c, rs, cs, _hd, txt in data["cells"]:
        r, c, rs, cs = int(r), int(c), int(rs), int(cs)
        if not (0 <= r < n_rows and 0 <= c < n_cols):
            continue
        t = " ".join(str(txt).split())
        if not fill_spans:
            grid[r][c] = t
            continue
        for dr in range(max(rs, 1)):
            for dc in range(max(cs, 1)):
                if r + dr < n_rows and c + dc < n_cols:
                    grid[r + dr][c + dc] = t
    return grid


def _row_texts(data: dict, keep_blanks: bool = False) -> list[list[str]]:
    """행별 셀 글 — 병합 셀의 글은 한 번만 쓴다.

    가로 병합(colspan)은 첫 칸에만 쓴다. 칸마다 되풀이하면 'X | X | X'가 되어 본문·검색 조각이
    같은 말로 채워진다. 세로 병합(rowspan)은 아래 행에도 채운다 — '예산' 머리글 아래 수치 행이
    머리글 맥락을 잃지 않아야 근거로 쓰인다. 다만 아래 행에 새 글이 하나도 없으면(병합 칸의 되풀이뿐)
    그 행은 내지 않는다. 빈 칸은 내지 않는다.

    keep_blanks — 읽기용(table_text): 행 가운데 빈 칸을 빈 자리로 남긴다(가로 병합에 덮인 칸과 행 끝 빈 칸만 뺀다). 빈 칸을
    빼고 이으면 뒤 값이 앞 열로 당겨진다: 「전년 대비 감축 인원 | (빈 2027) | 70명 | 0명 | 0명」 이 「… | 70명 | 0명 | 0명」 으로
    읽혀 2028학년도 감축 70명이 2027학년도 칸에 들어갔다(12-26 v4 1226 요청 16). 넣을 때 쓰는 글(가리기 대상)은 옛 꼴 그대로 —
    「성명 |  | 홍길동」 처럼 빈 자리가 끼면 라벨 뒤 이름 가리기가 놓친다(보안 점검).
    """
    n_rows, n_cols = int(data["n_rows"]), int(data["n_cols"])
    n_rows, n_cols = max(0, min(n_rows, 2000)), max(0, min(n_cols, 200))
    grid = [["" for _ in range(n_cols)] for _ in range(n_rows)]
    fresh = [[False] * n_cols for _ in range(n_rows)]     # 이 칸이 병합의 첫 행인가
    covered = [[False] * n_cols for _ in range(n_rows)]   # 가로 병합의 둘째 칸부터 — 자리가 아니다
    budget = n_rows * n_cols * 4 + 64                     # 겹친 큰 병합 칸이 많아도 일이 표 크기에 비례하게
    for r, c, rs, cs, _hd, txt in data["cells"]:
        r, c, rs, cs = int(r), int(c), int(rs), int(cs)
        if not (0 <= r < n_rows and 0 <= c < n_cols):
            continue
        rs_ = max(1, min(rs, n_rows - r))
        cs_ = max(1, min(cs, n_cols - c))
        if keep_blanks and cs_ > 1 and budget > 0:
            for dr in range(rs_):
                for dc in range(1, cs_):
                    covered[r + dr][c + dc] = True
                budget -= cs_
        t = " ".join(str(txt).split())
        if not t:
            continue
        for dr in range(rs_):
            grid[r + dr][c] = t
            fresh[r + dr][c] = dr == 0
        budget -= rs_
    if keep_blanks and any(_pii_label_cell(v) for row_ in grid for v in row_ if v):
        # 사람 정보 라벨 칸이 든 표는 통째로 빈 자리 없이(행을 건너는 가리기 대비, 보안 점검). 라벨이 긴 이름의 일부일 뿐인 칸
        # (「·교수학습지원센터」 의 「교수」)까지 걸어 사업 표 전체의 빈 자리를 지워 값이 앞 열로 당겨졌다 — 수치 관문이 65,000(천원)을
        # 글 열 값으로 읽어 가렸다(12-28 v4 1229 요청 24). 표 전체는 라벨 칸일 때만, 행 단위(아래)는 지금처럼 넓게
        keep_blanks = False
    out = []
    for r in range(n_rows):
        if not any(fresh[r]):
            continue
        if not keep_blanks:
            out.append([v for v in grid[r] if v])
            continue
        flat_ = [v for v in grid[r] if v]
        if any(_pii_label_cell(v) for v in flat_):
            # 사람 정보 라벨이 든 행은 빈 자리를 넣지 않는다 — 「성명 |  | 홍길동」 꼴은 밖으로 보낼 때의 라벨 뒤 가리기가 놓친다(보안 점검)
            out.append(flat_)
            continue
        row = [v for c, v in enumerate(grid[r]) if not covered[r][c]]
        while row and not row[-1]:
            row.pop()
        out.append(row)
    return out


# 사람 정보 라벨(ingest/pii 의 성명·직위·학번·생년월일 라벨과 연락처 낱말) — pii 모듈은 spacy 를 불러 무거워 여기 따로 둔다.
# 시험(test_render)이 pii 목록을 모두 덮는지 확인한다
_PII_LABELS = ("성명", "이름", "학생명", "성함", "대표자명", "담당자명", "담당자", "책임자", "작성자", "확인자", "신청인", "신청자",
               "지원자", "대표자", "연구책임자", "학번", "수험번호", "사번", "응시번호", "군번", "생년월일", "출생일", "생일",
               "연락처", "전화", "휴대", "이메일", "메일", "주소", "주민", "계좌",
               "과장", "국장", "실장", "팀장", "부장", "사무관", "주무관", "서기관", "연구관", "교수", "부교수", "조교수", "강사",
               "총장", "학장", "처장", "센터장", "원장", "소장", "대표", "차장", "계장", "주임")
def _pii_label_cell(v: str) -> bool:
    """칸이 사람 정보 라벨 칸인가 — 칸 글(빈칸·글머리표·괄호 속 뺌)이 라벨로 시작하거나 라벨로 끝나고 나머지가 짧을 때
    (「성명」「연락처(휴대폰)」「전화번호」「담당자:」「지도교수」「성명: 홍길동」). 라벨이 긴 이름 안에 들었을 뿐이면(「교수학습지원센터」) 아니다.
    애매한 짧은 칸은 라벨로 친다(가리기 쪽으로)."""
    if _PII_WORD.search(str(v or "")):
        return True                                       # 띄어 쓴 낱말로 든 라벨 — 「참여 교수 명단」「담당 교수」
    t = re.sub(r"\([^()]*\)|[\s·•∙\-–*※○●◦▪■□:：/|]", "", str(v or ""))
    if not t:
        return False
    for w in _PII_LABELS:
        if t.startswith(w) and len(t) - len(w) <= 4:
            return True
        if t.endswith(w) and len(t) - len(w) <= 4:
            return True
    return False


_PII_WORD = re.compile(r"(?:^|[\s·•/|(])(?:" + "|".join(re.escape(w) for w in sorted(_PII_LABELS, key=len, reverse=True))
                       + r")(?=$|[\s:：(/|,])")
_PII_ROW = re.compile("|".join(r"\s*".join(re.escape(ch) for ch in w) for w in sorted(_PII_LABELS, key=len, reverse=True)))


def render_table_text(data: dict, max_chars: int = 6000, keep_blanks: bool = False) -> str:
    """표 JSON(dict) → 검색·인용용 평문 — 캡션 줄, 행마다 ' | '로 이은 셀, 각주 줄.

    세로 병합 셀 값은 아래 행에도 채워 각 행이 머리글 맥락을 잃지 않게 한다
    (단위·연도 머리글이 붙어야 수치가 근거로 쓰인다). 화면 표는 table_html이 그린다.
    """
    lines: list[str] = []
    caption = " ".join(str(data.get("caption") or "").split())
    if caption:
        lines.append(caption)
    for row in _row_texts(data, keep_blanks):
        if any(v for v in row):
            lines.append(" | ".join(row))
    note = " ".join(str(data.get("note") or "").split())
    if note:
        lines.append(note)
    return "\n".join(lines)[:max_chars]


def table_text(content: str, keep_blanks: bool = False) -> str:
    """표 조각 content → 평문. 저장된 text가 있으면 그것, 없으면 셀에서 만든다.

    JSON이 아니면(구버전·파이프 조각) 원문 그대로 돌려준다.
    """
    try:
        data = json.loads(content)
        data["cells"]
        int(data["n_rows"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return content
    # 읽을 때는 행 가운데 빈 칸을 빈 자리로 남긴 글을 낸다 — 넣을 때 붙인 text 는 빈 칸을 뺀 꼴이라 값이 앞 열로 당겨져
    # 읽혔다(12-26 v4 1226 요청 16). 다만 칸이 저장 글과 같은 내용일 때만(빈 칸을 뺀 꼴로 그린 글이 저장 글과 같을 때):
    # 저장 글만 가려진 조각(직렬 JSON 을 통째로 가린 경로)에서 칸으로 다시 그리면 가린 것이 풀린다(보안 점검)
    stored = data.get("text")
    try:
        # 빈 자리 살린 글은 이미 가려 넣은 조각을 읽을 때만(keep_blanks) — 넣는 길(_md_to_text 뒤 가리기)·밖으로 보낼 글이
        # 「성명 |  | 홍길동」 꼴이면 라벨 뒤 이름 가리기가 놓친다(보안 점검)
        if keep_blanks and data.get("cells"):
            flat = render_table_text(data)
            if not (isinstance(stored, str) and stored.strip()) or flat == stored:
                got = render_table_text(data, keep_blanks=True)
                if got.strip():
                    return got
    except Exception:
        pass
    if isinstance(stored, str) and stored.strip():
        return stored
    return render_table_text(data)


def table_context(content: str) -> tuple[str, str]:
    """표 조각의 (캡션, 각주) — 없으면 빈 문자열."""
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, TypeError, ValueError):
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    return (
        " ".join(str(data.get("caption") or "").split()),
        " ".join(str(data.get("note") or "").split()),
    )


def export_markdown(filename: str, chunks: list[dict]) -> str:
    """추출 결과 전체를 마크다운으로 — 소제목·문단·표(캡션+파이프 그리드)·그림 글자."""
    lines = [f"# {filename} — 추출 결과", ""]
    for c in chunks:
        if c["kind"] == "heading":
            lines += [f"### {c['content']}", ""]
        elif c["kind"] == "table":
            try:
                data = json.loads(c["content"])
            except (json.JSONDecodeError, TypeError):
                lines += [c["content"], ""]
                continue
            caption, note = table_context(c["content"])
            if caption:
                lines += [f"**{caption}**", ""]
            grid = [
                ["" for _ in range(int(data["n_cols"]))]
                for _ in range(int(data["n_rows"]))
            ]
            for r, col, _rs, _cs, _hd, txt in data["cells"]:
                if int(r) < len(grid) and int(col) < len(grid[0]):
                    grid[int(r)][int(col)] = str(txt).replace("\n", " ")
            if grid:
                lines.append("| " + " | ".join(grid[0]) + " |")
                lines.append("|" + "---|" * len(grid[0]))
                for row in grid[1:]:
                    lines.append("| " + " | ".join(row) + " |")
                lines.append("")
            if note:
                lines += [note, ""]
        elif c["kind"] == "image_text":
            # 그림 캡션·그림 속 글자 — 인용부로 표시해 본문과 구분한다
            lines += ["> " + c["content"].replace("\n", "\n> "), ""]
        else:
            lines += [c["content"], ""]
    return "\n".join(lines)


# 번호만 있는 줄 — 「0」「1.」「가.」「①」「Ⅱ」처럼 제목 번호가 떨어져 나온 조각
_LONE_MARK = re.compile(r"^\s*(?:\d{1,3}|[가-하]|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]{1,4}|[IVX]{1,4})?\s*[.)]?\s*$|^\s*[①-⑳○●□■◦▶▷※-]\s*$")
# 제목 앞 번호 — 「0 사업 …」「1.1. …」「Ⅱ. …」「가) …」
_LEAD_NUM = re.compile(r"^\s*(?:(?:\d{1,3}\.)+\d{0,3}|\d{1,3}|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]{1,4}\.?|[가-하][.)]|[①-⑳])\s+")
# 값이 빈 목차·양식 칸 — 「1.11. (자율지표)성과지표명 :」처럼 이름 뒤에 쌍점만 있고 내용이 없는 줄
_EMPTY_FIELD = re.compile(r"[:：]\s*$")


def _empty_field(body: str) -> bool:
    """번호 붙은 한 줄 항목인데 쌍점 뒤가 비었다 — 뒤 조각도 내용이 아니면 빈 칸으로 본다."""
    return len(body) <= 60 and "\n" not in body and bool(_LEAD_NUM.match(body)) and bool(_EMPTY_FIELD.search(body))


def _squash_text(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", text or "")


def _heading_key(text: str) -> str:
    """같은 제목 판정 열쇠 — 앞 번호와 기호·띄어쓰기를 뗀 글자."""
    return _squash_text(_LEAD_NUM.sub("", text or "", count=1))


def _table_squash(content: str) -> str:
    try:
        return _squash_text(table_text(content))
    except Exception:
        return ""


def _skip_chunk(c: dict, prev: dict | None, nxt: dict | None, last_key: str) -> bool:
    """화면에 그리지 않을 조각 — 추출이 남긴 군더더기. 원래 조각(검색·내보내기)은 그대로 둔다.

    - 번호만 남은 조각(제목 번호가 떨어져 나온 것)
    - 바로 앞 제목과 앞 번호만 다른 같은 제목(「0 사업 가신청서…」 다음의 「사업 가신청서…」)
    - 값이 빈 번호 항목(이름 뒤 쌍점만 있고 다음도 제목이거나 빈 항목)
    - 바로 앞·뒤 표와 글자가 같은 평문(표를 글과 표로 두 번 그리지 않는다)
    어느 문서에나 같은 규칙이다 — 특정 문서의 글을 보지 않는다."""
    if c.get("kind") not in ("text", "heading"):
        return False
    body = (c.get("content") or "").strip()
    if not body or _LONE_MARK.match(body):
        return True
    if last_key and _heading_key(body) == last_key:
        return True
    if _empty_field(body) and (nxt is None or nxt.get("kind") == "heading"
                               or _empty_field((nxt.get("content") or "").strip())):
        return True
    flat = _squash_text(body)
    if len(flat) >= 12:
        for other in (prev, nxt):
            if other and other.get("kind") == "table":
                tflat = _table_squash(other.get("content") or "")
                if tflat and (flat == tflat or (len(flat) >= 0.9 * len(tflat) and flat in tflat)
                              or (len(tflat) >= 0.9 * len(flat) and tflat in flat)):
                    return True
    return False


def chunk_blocks(
    chunks: list[dict],
    doc_id: int | None = None,
    asset_by_name: dict[str, int] | None = None,
) -> list[Markup]:
    """조각 목록을 순서대로 HTML 블록으로 — 문단·표·그림이 원래 순서·페이지대로 흐른다."""
    blocks: list[Markup] = []
    last_page: int | None = None
    prev_kind = ""
    last_key = ""                                       # 바로 앞에 그린 제목·문단의 같은 제목 열쇠
    for i, c in enumerate(chunks):
        if _skip_chunk(c, chunks[i - 1] if i else None, chunks[i + 1] if i + 1 < len(chunks) else None, last_key):
            continue
        if c.get("kind") in ("text", "heading"):
            last_key = _heading_key(c.get("content") or "")
        else:
            last_key = ""
        pg = c.get("page_no")
        # 문서 보기의 탭(본문·표·그림)과 문서 내 검색이 쓰는 표지 — 갈래와 쪽
        at = Markup(' data-kind="{}" data-page="{}"').format(
            "table" if c["kind"] == "table"
            else "image" if c["kind"] in ("image", "image_text") else "text",
            pg or last_page or "",
        )
        if pg and pg != last_page:
            if last_page is not None:
                blocks.append(
                    Markup('<div class="extract-page" data-kind="page">{}쪽</div>').format(pg)
                )
            last_page = pg
        if c["kind"] == "image":
            aid = (asset_by_name or {}).get(c["content"])
            if doc_id is not None and aid:
                blocks.append(Markup(
                    '<figure{at} style="margin:6px 0 16px;">'
                    '<img src="/doc/{d}/asset/{a}" style="max-width:70%; border:1px solid'
                    ' var(--line); border-radius:10px; display:block;">'
                    '<figcaption class="muted" style="font-size:11px; margin-top:3px;">'
                    '추출 그림 · <a href="/doc/{d}/asset/{a}?dl=1">내려받기</a>'
                    '</figcaption></figure>'
                ).format(d=doc_id, a=aid, at=at))
            prev_kind = "image"
            continue
        if c["kind"] == "image_text":
            # 그림 캡션·그림 속 글자(OCR) — 바로 앞 그림 아래에 작은 글씨로
            style = (
                "font-size:12px; line-height:1.55; white-space:pre-wrap;"
                + (" margin:-10px 0 16px;" if prev_kind == "image" else " margin:0 0 12px;")
            )
            blocks.append(Markup(
                '<div class="extract-figtext muted"{} style="{}">'
                '<span style="font-weight:700;">그림 설명·글자</span> {}</div>'
            ).format(at, Markup(style), _rich(c["content"], doc_id, asset_by_name)))
            prev_kind = "image_text"
            continue
        prev_kind = c["kind"]
        if c["kind"] == "table":
            caption, note = table_context(c["content"])
            block = Markup('<div class="extract-table"{}>').format(at)
            if caption:
                block += Markup(
                    '<div class="extract-caption" style="font-size:13px; font-weight:700;'
                    ' color:var(--navy); margin:8px 0 4px;">{}</div>'
                ).format(caption)
            block += table_html(c["content"], doc_id, asset_by_name)
            if note:
                block += Markup(
                    '<div class="extract-note muted" style="font-size:12px;'
                    ' margin:-10px 0 12px;">{}</div>'
                ).format(note)
            if doc_id is not None and c.get("id"):
                block += Markup(
                    '<p class="table-dl" style="margin:-10px 0 14px; text-align:right;">'
                    '<a href="/doc/{}/table/{}.csv" class="muted"'
                    ' style="font-size:11.5px;">표 내려받기(CSV)</a></p>'
                ).format(doc_id, c["id"])
            blocks.append(block + Markup("</div>"))
        elif c["kind"] == "heading":
            from zzaimy.app.text_repair import normalize_numbering

            head = normalize_numbering(c["content"])
            if _empty_field(head.strip()):
                # 값이 빈 양식 칸 제목(「1.11. ○○명 :」) — 본문에는 두되 목차(h4)에는 올리지 않는다
                blocks.append(Markup('<p class="extract-p extract-field"{}>{}</p>').format(at, _rich(head)))
            else:
                blocks.append(Markup('<h4 class="extract-h"{}>{}</h4>').format(at, _rich(head)))
        else:
            from zzaimy.app.text_repair import normalize_numbering

            blocks.append(Markup('<p class="extract-p"{}>{}</p>').format(at, _rich(normalize_numbering(c["content"]), doc_id, asset_by_name)))
    return blocks


def layout_pages(*_args: object, **_kwargs: object) -> None:
    """좌표 기반 재현은 쓰지 않는다 — 문서 보기는 글자층 PDF 뷰어가 맡는다.

    원본 쪽 그림 위에 글자층만 얹은 PDF를 브라우저 내장 뷰어로 띄우므로
    배치·비율·글자 크기를 웹에서 다시 맞출 일이 없다. 아직 이 이름을 부르는
    호출부(main.py)가 있어 None만 돌려 흐름 보기로 물러나게 한다.
    """
    return None


def trailing_image_blocks(doc_id: int, assets: list[dict]) -> list[Markup]:
    """위치 정보가 없는 추출 그림을 프리뷰 말미 섹션으로 — 복원 문서와 동일 구성."""
    if not assets:
        return []
    blocks = [Markup('<h4 class="extract-h" data-kind="image">추출 그림</h4>')]
    for a in assets:
        blocks.append(Markup(
            '<figure data-kind="image" data-page="{p}" style="margin:6px 0 16px;">'
            '<img src="/doc/{d}/asset/{a}" style="max-width:70%; border:1px solid'
            ' var(--line); border-radius:10px; display:block;">'
            '<figcaption class="muted" style="font-size:11px; margin-top:3px;">'
            'p{p} · <a href="/doc/{d}/asset/{a}?dl=1">내려받기</a>'
            '</figcaption></figure>'
        ).format(d=doc_id, a=a["id"], p=a.get("page_no") or "?"))
    return blocks


def build_docx(
    filename: str,
    chunks: list[dict],
    asset_paths: dict[str, str] | None = None,
    extra_images: list[str] | None = None,
) -> bytes:
    """추출 조각을 편집 가능한 워드 문서로 복원 — 제목·문단·병합 표·그림.

    전자 문서 복원이 이 파이프라인의 최종 목표다 (ADR-0007).
    """
    import io

    from docx import Document
    from docx.shared import Inches, Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.size = Pt(10.5)

    for c in chunks:
        kind = c["kind"]
        if kind == "heading":
            doc.add_heading(c["content"], level=2)
        elif kind == "table":
            try:
                data = json.loads(c["content"])
                n_rows, n_cols = int(data["n_rows"]), int(data["n_cols"])
                if n_rows < 1 or n_cols < 1:
                    continue
                caption, note = table_context(c["content"])
                if caption:
                    doc.add_paragraph(caption).runs[0].bold = True
                t = doc.add_table(rows=n_rows, cols=n_cols)
                t.style = "Table Grid"
                col_w = data.get("col_w") or []
                if len(col_w) == n_cols:
                    # 괘선 직독의 원본 열 폭 비율 → 실제 열 너비 (A4 본문 6.3in)
                    t.autofit = False
                    for ci, w in enumerate(col_w):
                        width = Inches(6.3 * float(w))
                        for row in t.rows:
                            row.cells[ci].width = width
                for r, col, rs, cs, hd, txt in data["cells"]:
                    r, col, rs, cs = int(r), int(col), int(rs), int(cs)
                    if r >= n_rows or col >= n_cols:
                        continue
                    cell = t.cell(r, col)
                    end_r = min(r + rs - 1, n_rows - 1)
                    end_c = min(col + cs - 1, n_cols - 1)
                    if (end_r, end_c) != (r, col):
                        cell = cell.merge(t.cell(end_r, end_c))
                    cell.text = str(txt)
                    if hd:
                        for para in cell.paragraphs:
                            for run in para.runs:
                                run.bold = True
                doc.add_paragraph(note if note else "")
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                doc.add_paragraph(c["content"])
        elif kind == "image":
            path = (asset_paths or {}).get(c["content"])
            if path:
                try:
                    doc.add_picture(path, width=Inches(5.2))
                except Exception:
                    pass
        else:
            # **굵게** 강조를 워드 굵기로 옮긴다
            para = doc.add_paragraph()
            for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", c["content"])):
                run = para.add_run(part)
                run.bold = i % 2 == 1

    # 본문에 그림 위치가 없는 경우(비전 전사 등) — 추출 그림을 끝에 첨부한다
    placed = any(c["kind"] == "image" for c in chunks)
    if not placed and extra_images:
        doc.add_heading("추출 그림", level=2)
        for path in extra_images[:20]:
            try:
                doc.add_picture(path, width=Inches(5.2))
            except Exception:
                continue

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
