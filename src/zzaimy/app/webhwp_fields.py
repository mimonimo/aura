"""한글 양식에 누름틀 필드 박기 — 기안기에서 사람과 에이전트가 「어디에 쓸지」를 같은 이름으로 짚게 한다.

왜(10-22). 학교 양식은 서식 전체가 큰 테두리 표 안에 들어 있거나(절 제목이 표 칸 안), 번호 절 없이 라벨 칸만 있는 신청서·서명부가 많다.
문단 위치로 절을 찾는 채우기(hwpx_fill)는 이런 양식을 놓친다. 쓸 자리에 이름 붙은 누름틀을 미리 박아 두면
기안기 API(MoveToField·PutFieldText·Insert)로 표 안 제목 아래든 칸이든 같은 방법으로 쓴다.

필드 이름(사람이 읽는 꼴, 같은 이름이 겹치면 뒤에 「#2」):
- 「절:<제목>」 — 번호 붙은 절 제목 문단(표 칸 안 포함) 바로 다음에 새 빈 문단을 넣고 그 안에 필드. 본문·표·그림은 여기에 끼워 넣는다.
  코드로 짠 양식은 만든 쪽이 잎 절 목록(slots)을 넘겨 짐작 없이 잎 절에만 박는다(10-25).
- 「칸:<라벨>」 — 같은 행에서 라벨 칸 바로 오른쪽의 빈 칸 첫 문단.
- 「표<n>:<머리 칸>」 — 머리행 + 빈 행으로 된 목록표의 첫 빈 행 칸(행 늘리기는 기안기 표 동작으로).
- 「입력:<라벨>」 — 코드로 짠 양식이 사람 칸으로 정한 칸(날짜·서명·결재·달성률). 에이전트는 담당자에게 물어 받은 값만 넣는다.
필드 XML 꼴은 기안기가 저장한 것을 그대로 따른다(CLICK_HERE, Direction = 안내 글). 이미 필드가 있는 양식은 그 필드를 그대로 두고 더하지 않는다.
"""
from __future__ import annotations

import io
import random
import re
import zipfile
from copy import copy as _zcopy   # 읽는 zip 의 ZipInfo 를 writestr 에 그대로 주면 위치 값이 새 zip 것으로 바뀌어 읽던 zip 을 다시 못 읽는다(11-27)
from xml.sax.saxutils import escape

from zzaimy.app import section_context as sc

_SEC = re.compile(r"Contents/section\d+\.xml$")
_LEAF_P = re.compile(r"<hp:p\b[^>]*>(?:(?!<hp:p\b).)*?</hp:p>", re.S)
_TC = re.compile(r"<hp:tc\b.*?</hp:tc>", re.S)
_TR = re.compile(r"<hp:tr\b.*?</hp:tr>", re.S)
_TBL_OPEN = re.compile(r"<hp:tbl\b")


MIN_SLOT_W = 2800        # 쓸 자리로 볼 칸의 최소 폭(HWPUNIT, 약 10mm) — 이보다 좁은 칸은 도식·차트의 여백 칸

_LINESEG = re.compile(r"<hp:linesegarray>.*?</hp:linesegarray>", re.S)

# XML 1.0 이 받지 않는 글자 — 제어 문자(탭·줄바꿈 빼고)·짝 없는 대리 쌍·U+FFFE/FFFF. 하나라도 들어가면 한글이 파일을 열지 못한다
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
TEXT_MAX = 1_000_000                    # 한 칸·한 번에 넣는 글의 상한(절 하나 약 600쪽 분량) — 50,000자일 때 30쪽 넘는 절의 끝이 잘렸다(ADR-0070)
DOC_TEXT_MAX = 8_000_000                # 한 문서 칸 글 합계 상한(공동 편집 표) — 넘는 고침은 받지 않고 알린다


# 모델이 칸 안 줄바꿈을 HTML 로 쓴 꼴(「<br>」「<br/>」) — 한글 문서에 글자 그대로 찍혔다(11-10 결과보고서 표 칸). 줄바꿈으로 읽는다
HTML_BREAK = re.compile(r"<\s*br\s*/?\s*>", re.I)


def clean_text(value, limit: int | None = TEXT_MAX, breaks: bool = True) -> str:
    """문서에 넣을 글 — XML 이 받지 않는 글자를 빼고 줄바꿈을 \\n 하나로, 너무 길면 자른다. 이모지·특수문자는 그대로(이스케이프는 넣는 쪽이).
    breaks 면 「<br>」 도 줄바꿈으로 — 마크다운 표 줄을 아직 나누기 전(parse_body)에는 끄고, 칸 글로 나눈 뒤 바꾼다(표 줄이 끊기지 않게)."""
    s = "" if value is None else str(value)
    s = _BAD_XML.sub("", s.replace("\r\n", "\n").replace("\r", "\n"))
    if breaks:
        s = HTML_BREAK.sub("\n", s)
    return s[:limit] if limit else s


def clean_args(v, limit: int | None = TEXT_MAX):
    """도구 인자(사전·목록·글) 안의 글을 모두 clean_text 로 — 숫자·참거짓·None 은 그대로."""
    if isinstance(v, str):
        return clean_text(v, limit)
    if isinstance(v, dict):
        return {(clean_text(k, 200) if isinstance(k, str) else k): clean_args(x, limit) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return type(v)(clean_args(x, limit) for x in v)
    return v


def strip_lineseg_in(xml: str, pred) -> str:
    """pred(문단 xml) 가 참인 가장 안쪽 문단에서만 줄 배치 캐시(linesegarray)를 지운다.
    문서 전체에서 지우면 기안기가 상자·표·그림 둘레를 다시 배치하면서 글이 상자 밖으로 넘치고 그림 표가 늘어난다(10-22 실물 확인).
    글을 바꾸지 않은 문단은 원본 배치를 그대로 둔다."""
    out, pos = [], 0
    for m in _LEAF_P.finditer(xml):
        p = m.group(0)
        if "<hp:linesegarray>" in p and pred(p):
            out.append(xml[pos:m.start()])
            out.append(_LINESEG.sub("", p))
            pos = m.end()
    out.append(xml[pos:])
    return "".join(out)


def _text(frag: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", frag)).strip()


_PLACEHOLDER = re.compile(r"[ㅇ○◯0OoＯ\-/·.,:()\s원년월일시분명건개%~]*")


def _blankish(t: str) -> bool:
    """비었거나 예시 글자(ㅇㅇ·○○·000-00·0000. 00. 00.)만 있는 칸 — 쓸 자리로 본다."""
    return not t or bool(_PLACEHOLDER.fullmatch(t)) and bool(re.search(r"[ㅇ○◯0]", t))


def _wrap_placeholder(p: str, fxml_begin: str, fxml_end: str) -> str | None:
    """예시 글자가 한 run 의 한 <hp:t> 에만 있을 때 그 글자를 필드로 감싼다(필드에 쓰면 예시 글자가 바뀐다)."""
    ts = re.findall(r"<hp:t>[^<]*</hp:t>", p)
    if len(ts) != 1:
        return None
    return p.replace(ts[0], f"{fxml_begin}{ts[0]}{fxml_end}", 1)


def _wrap_span(p: str, fxml_begin: str, fxml_end: str) -> str | None:
    """문단의 글 조각(<hp:t>) 전체를 필드로 — 첫 글 조각 앞에 여는 조각, 끝 글 조각 뒤에 닫는 조각. 글 조각 사이에 다른 개체(표·그림)가 있으면 하지 않는다."""
    first, last = p.find("<hp:t>"), p.rfind("</hp:t>")
    if first < 0 or last < 0 or re.search(r"<hp:(tbl|pic|rect|ctrl)\b", p[first:last]):
        return None
    last += len("</hp:t>")
    return p[:first] + fxml_begin + p[first:last] + fxml_end + p[last:]


_GUIDE = re.compile(r"【\s*(작성\s*방법|작성\s*요령|작성\s*가이드|증빙\s*자료|유의\s*사항|작성\s*예시)|작성\s*요령|작성\s*예시|※\s*작성|\(예시\)|<예시>"
                    r"|제출\s*요령|작성\s*및\s*제출")
# 서식 설명 쪽의 머리 — 「사업계획서 작성 및 제출 요령」「작성 안내」「유의사항」 처럼 표 첫머리가 서식 안내인 쪽(그 안의 번호 줄은 본문 절이 아니다)
_GUIDE_HEAD = re.compile(r"요령|작성\s*방법|작성\s*안내|작성\s*서식|유의\s*사항|작성\s*지침|일러두기")
# 목차 쪽 — 「사업계획서 목차」「차례」 머리의 표. 그 안의 번호 줄(쪽 번호가 붙은 제목)은 본문 절이 아니다(11-10 대화 187: 목차 줄이 절 12개로 잡힘)
_TOC_HEAD = re.compile(r"^\s*(?:\S+\s+){0,3}(?:목\s*차|차\s*례)\s*$")
_TOC = re.compile(r"(\s\d{1,3}$|·{3,}|…{2,}|\.{4,}|-{4,})")


def _num_rank(t: str) -> int | None:
    """제목 번호의 층 — 로마 숫자 0, 「1.」 1, 「1.1」 2, 「가.」 3, 「1)」「(1)」 4. 번호가 없으면 None."""
    num, _ = sc.split_number(t or "")
    if not num:
        return None
    if re.fullmatch(r"[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫIVX]+", num):
        return 0
    if re.fullmatch(r"\d+", num):
        return 4 if re.match(r"^\s*\(?\d+\)", t) else 1
    if re.fullmatch(r"\d+(?:[.\-]\d+)+", num):
        return 2
    return 3


def _is_heading(t: str) -> bool:
    num, title = sc.split_number(t)
    return (bool(num) and 2 <= len(title) <= 40 and not re.search(r"\d{4}\.\s*\d", t)
            and not _TOC.search(t) and not re.match(r"^\s*예\s*\)", t) and not _NOTE.search(title))


# 작성 안내 문장 — 「~기재」「~가능」「~작성」「~(반올림)」 으로 끝나는 번호 줄은 제목이 아니라 서식의 안내다
_NOTE = re.compile(r"(기재|가능|작성|기입|삭제|추가|반올림|생략|제출|첨부|유의|참고|불가|금지|준수)\s*(할\s*것|하시오|함|바람|합니다|\))?\s*[.)]?\s*$")


_INSTRUCT = re.compile(r"작성|기재|기입|제출|유의|참고|하여야|해야|바랍니다|할\s*것|하시오|가능하|불가|해당\s*시|경우에는|으로\s*한다")


def _real_label(t: str) -> bool:
    """칸 라벨다운 글 — 한글 낱말이 있고, 숫자·퍼센트·예시 기호(ㅇㅇ·OO·○○·000)만이 아닌 것."""
    if not t or len(t) > 15 or not re.search(r"[가-힣]{2,}", t):
        return False
    core = re.sub(r"[\s\d.,%()\-·:~/]", "", t)
    return (not re.fullmatch(r"[ㅇOo○◯ㅁ0명원개년월일]*", core) and not re.search(r"ㅇㅇ|OO|○○|ㅁㅁ", t)
            and not re.search(r"목차|차례", t)
            and not re.search(r"(?:^|[\s(])[OoㅇＯ○◯](?:개|명|%|건|원|\)|\s|$)", t))     # 「O개 학과(O%)」 — 예시 값이지 라벨이 아니다


# 칸 안 작성 안내 — 라벨 오른쪽 칸에 「~을 요약 기술」「~를 작성」 처럼 무엇을 쓸지 적어 둔 글. 그 글이 쓸 자리다(쓰면 안내가 바뀐다)
_INSTR_CELL = re.compile(r"(기술|작성|기재|제시|서술|요약)\s*(하시오|할\s*것|함|바람)?\s*[.)]?\s*$")


def _instruction_cell(t: str) -> bool:
    return 10 <= len(t) <= 200 and bool(_INSTR_CELL.search(t)) and not re.match(r"^\s*[※*]", t)


def _all_tables(xml: str) -> list[tuple[int, int]]:
    """모든 표 범위(겹친 표 포함) — 여는 태그와 짝이 맞는 닫는 태그까지."""
    out, stack = [], []
    for m in re.finditer(r"<hp:tbl\b|</hp:tbl>", xml):
        if m.group(0) == "</hp:tbl>":
            if stack:
                out.append((stack.pop(), m.end()))
        else:
            stack.append(m.start())
    return sorted(out)


def _own_paras(tbl: str) -> list[str]:
    """표 자신의 문단 글(안쪽 표의 글은 빼고) — 차례대로, 빈 문단 빼고."""
    inner = [(a + 1, b + 1) for a, b in _all_tables(tbl[1:])]          # 겉 표 자신은 빼고 안쪽 표만
    top = [(a, b) for a, b in inner if not any(x < a and b <= y for x, y in inner)]
    body = tbl
    for a, b in sorted(top, reverse=True):
        body = body[:a] + body[b:]
    return [t for t in (_text(m.group(0)) for m in _LEAF_P.finditer(body)) if t]


def _guide_spans(xml: str) -> list[tuple[int, int]]:
    """작성방법·작성요령·예시 상자(표)와 서식 설명 쪽·목차 표 범위 — 그 안의 번호 줄·칸은 쓸 자리가 아니다.
    안쪽 표는 글 어디에든 안내 표시가 있으면, 겉 표(안에 표를 품은 것)는 첫머리 두 문단이 서식 안내·목차 머리일 때만
    (본문 전체를 감싼 겉 표가 안쪽 작성방법 상자 때문에 통째로 안내가 되지 않게, 11-10 대화 187)."""
    out = []
    for a, b in _all_tables(xml):
        t = xml[a:b]
        nested = "<hp:tbl" in t[1:]
        head = _own_paras(t)[:2] if nested else [x for x in (_text(m.group(0)) for m in _LEAF_P.finditer(t)) if x][:2]
        if (not nested and _GUIDE.search(_text(t))) or any(_TOC_HEAD.match(h) or (_GUIDE_HEAD.search(h) and len(h) <= 40) for h in head):
            out.append((a, b))
    return out


_LEADER_CHARS = " \t\u00a0.·…-"


def _strip_page_tail(t: str) -> str:
    """목차 줄 끝의 쪽 번호와 앞 점선·빈칸을 뗀다(「1. 개요 ….. 3」 → 「1. 개요」). 정규식 중첩 반복 없이 뒤에서부터 잘라
    아주 긴 점선·빈칸 줄에서도 곧 끝난다(12-11 보안 점검)."""
    s = t.rstrip()
    k = len(s)
    while k > 0 and s[k - 1].isdigit() and len(s) - k < 3:
        k -= 1
    if k == len(s) or (k > 0 and s[k - 1].isdigit()):
        return t                                         # 끝이 쪽 번호(1~3자리)가 아니다
    head = s[:k]
    lead = head.rstrip(_LEADER_CHARS)
    if lead == head:
        return t                                         # 번호 앞에 점선·빈칸이 없다 — 제목의 일부(「제2」 등)
    return lead


def _toc_spans(xml: str) -> list[tuple[int, int]]:
    """표가 아닌 문단으로 쓴 목차 — 「목차」「차례」 머리 문단 뒤에 이어지는 번호 제목 줄(쪽 번호가 없어도). 그 줄은 본문 절이 아니다:
    쪽 번호 없는 목차 줄을 절 제목으로 읽으면 절 필드가 목차 안에 박히고 진짜 제목은 「#2」 가 되어, 그 절을 쓰면 글이 목차에 들어간다(12-11).
    머리 뒤 빈 줄은 건너뛰고, 번호 제목 꼴이 아닌 글이 나오면 끝. 제목 줄이 둘 넘을 때만 목차로 본다."""
    out = []
    tops = _top_level(xml)
    i = 0
    while i < len(tops):
        a, b = tops[i]
        if "<hp:tbl" not in xml[a:b] and _TOC_HEAD.match(_text(xml[a:b])):
            j, lines, end, seen = i + 1, 0, b, set()
            while j < len(tops):
                pa, pb = tops[j]
                blk = xml[pa:pb]
                t = _strip_page_tail(_text(blk)).strip()
                if re.search(r"<hp:(?:tbl|pic|rect|ellipse|polygon|container|drawText|ole)\b", blk) or re.match(r'<hp:p\b[^>]*\bpageBreak="1"', blk):
                    break                                    # 표·그림·글상자·쪽 나눔 — 목차 쪽이 끝났다
                if t and not (_num_rank(t) is not None and len(t) <= 60):
                    break
                k = re.sub(r"\s+", "", t)
                if k and k in seen:
                    break                                    # 목차에 적은 제목이 다시 나오면 거기서부터 본문
                seen.add(k)
                lines += 1 if t else 0
                end = pb
                j += 1
            if lines >= 2:
                out.append((a, end))
            i = j
            continue
        i += 1
    return out


def _grid_cell(xml: str, pos: int, tables: list[tuple[int, int]]) -> bool:
    """이 자리가 여러 열 표의 한 칸 안인가(한 줄을 다 차지한 칸이 아닌) — 총괄표 칸의 「1. OOO」 같은 번호 글은 표 내용이지 절 제목이 아니다."""
    inner = [(a, b) for a, b in tables if a <= pos < b]
    if not inner:
        return False
    a, b = max(inner)                                        # 가장 안쪽 표
    m = re.match(r"<hp:tbl\b[^>]*>", xml[a:b])
    cols = re.search(r'colCnt="(\d+)"', m.group(0)) if m else None
    if not cols or int(cols.group(1)) <= 1:
        return False
    tc = xml.rfind("<hp:tc", a, pos)
    if tc < 0:
        return False
    end = xml.find("</hp:tc>", pos)
    span = re.search(r'<hp:cellSpan\b[^>]*colSpan="(\d+)"', xml[tc:end if end > 0 else b])
    return not span or int(span.group(1)) < int(cols.group(1))


def _inside(pos: int, spans: list[tuple[int, int]]) -> bool:
    return any(a <= pos < b for a, b in spans)


_SHAPE_TEXT = re.compile(r"<hp:drawText\b.*?</hp:drawText>", re.S)


def shape_spans(xml: str) -> list[tuple[int, int]]:
    """글상자·도형 글(drawText) 범위 — 장 제목을 담은 사각형처럼 모양으로 그린 상자. 그 안은 쓸 자리가 아니다:
    제목 상자 안에 절 필드를 박으면 본문·표가 상자 안에 들어가 상자가 쪽을 넘게 커진다(12-11 특성화 v4 요청 15: 총괄표 23행이 「Ⅱ.」 상자 안)."""
    return [(m.start(), m.end()) for m in _SHAPE_TEXT.finditer(xml)]


def _top_para_at(xml: str, pos: int) -> tuple[int, int] | None:
    """pos 를 품은 맨 바깥 문단(표 칸·글상자 안이 아닌 것)의 범위."""
    return next(((a, b) for a, b in _top_level(xml) if a <= pos < b), None)


class _Ids:
    def __init__(self, xmls: list[str]):
        used = set(re.findall(r'\bid="(\d+)"', "".join(xmls)))
        self.used = used

    def new(self) -> str:
        while True:
            v = str(random.randint(1_000_000_000, 2_147_000_000))
            if v not in self.used:
                self.used.add(v)
                return v


def field_parts(name: str, hint: str, ids: _Ids) -> tuple[str, str]:
    """필드 여는 조각과 닫는 조각 — 사이에 글(<hp:t>)을 둔다."""
    whole = field_xml(name, hint, ids)
    a, b = whole.split("<hp:t/>", 1)
    return a, b


def field_xml(name: str, hint: str, ids: _Ids) -> str:
    bid, fid = ids.new(), ids.new()
    hint = hint[:60]
    cmd = f"Clickhere:set:{len(hint) + 42}:Direction:wstring:{len(hint)}:{hint} HelpState:wstring:0:  "
    return (f'<hp:ctrl><hp:fieldBegin id="{bid}" type="CLICK_HERE" name="{escape(name, {chr(34): "&quot;"})}" editable="1" dirty="0" '
            f'zorder="-1" fieldid="{fid}"><hp:parameters cnt="3" name=""><hp:integerParam name="Prop">9</hp:integerParam>'
            f'<hp:stringParam name="Command" xml:space="preserve">{escape(cmd)}</hp:stringParam>'
            f'<hp:stringParam name="Direction">{escape(hint)}</hp:stringParam></hp:parameters></hp:fieldBegin></hp:ctrl>'
            f'<hp:t/><hp:ctrl><hp:fieldEnd beginIDRef="{bid}" fieldid="{fid}"/></hp:ctrl>')


_DIRTY0 = re.compile(r'(<hp:fieldBegin\b(?=[^>]*\btype="CLICK_HERE")[^>]*?\bdirty=")0(")')


def mark_filled(begin: str, text) -> str:
    """누름틀 여는 조각(들)을 채운 상태(dirty="1")로 — 넣는 값이 빈 글이 아닐 때만. 이미 채운 누름틀·다른 필드는 그대로.
    한글이 저장한 서식에서 사람이 채운 누름틀은 dirty="1" 이다. 표 칸 쓰기(set_cells)는 값을 누름틀 안에 넣고도 dirty="0" 으로 둬
    편집기가 아직 안 채운 칸으로 보고 안내문을 앞에 띄워 칸이 「안내문+값」 꼴이 됐다(12-29 v4 1230 요청 34)."""
    if not str(text if text is not None else "").strip():
        return begin
    return _DIRTY0.sub(r"\g<1>1\g<2>", begin)


def _inject_into_para(p: str, fxml: str) -> str:
    """빈 문단의 첫 run 안에 필드를 넣는다(run 이 없거나 닫힌 꼴이면 run 을 만든다)."""
    m = re.search(r"<hp:run\b([^>]*?)/>", p)
    if m and p.find("<hp:run") == m.start():
        return p[:m.start()] + f"<hp:run{m.group(1)}>{fxml}</hp:run>" + p[m.end():]
    m = re.search(r"<hp:run\b[^>]*>", p)
    if m:
        return p[:m.end()] + fxml + p[m.end():]
    m = re.search(r"<hp:p\b[^>]*>", p)
    return p[:m.end()] + f'<hp:run charPrIDRef="0">{fxml}</hp:run>' + p[m.end():]


def _empty_para_after(p: str, fxml: str, ids: _Ids, body_cp: str = "0") -> str:
    """제목 문단과 같은 문단 모양의 새 빈 문단 + 필드. 글자 모양은 본문(charPr 0, 바탕글) — 제목의 굵고 큰 글자를 물려받으면
    쓴 본문이 제목처럼 보인다."""
    head = re.match(r"<hp:p\b[^>]*>", p).group(0)
    head = re.sub(r'\bid="\d+"', f'id="{ids.new()}"', head, count=1)
    head = re.sub(r'\bpageBreak="1"', 'pageBreak="0"', head)
    return f'{head}<hp:run charPrIDRef="{body_cp}">{fxml}</hp:run></hp:p>'


class _Names:
    def __init__(self):
        self.seen: dict[str, int] = {}

    def __call__(self, base: str) -> str:
        base = re.sub(r"\s+", " ", base).strip()[:40] or "칸"
        n = self.seen.get(base, 0) + 1
        self.seen[base] = n
        return base if n == 1 else f"{base}#{n}"


class Slots:
    """만든 쪽(webhwp_templates.build)이 아는 제목 차례 — [(제목 글, 잎 절인가)…]. 문서 차례대로 제목 문단을 하나씩 짚고
    잎 절에만 절 필드를 박는다. 글 꼴로 짐작하지 않으므로 번호 없는 절(「사업 요약」)·로마 숫자 잎 장·붙임·첨부에도 박히고,
    아래 절이 있는 위 제목에는 박히지 않는다. 섹션이 여럿이어도 차례를 잇는다."""

    def __init__(self, heads):
        self.heads = [(re.sub(r"\s+", " ", str(t)).strip(), bool(leaf)) for t, leaf in heads]
        self.at = 0

    def take(self, text: str) -> bool | None:
        """이 문단 글이 다음 제목이면 잎 절인지(참·거짓), 아니면 None."""
        if self.at < len(self.heads) and text == self.heads[self.at][0]:
            self.at += 1
            return self.heads[self.at - 1][1]
        return None


def fieldize_xml(xml: str, ids: _Ids, names: _Names, slots: Slots | None = None,
                 people: dict | None = None, heads: dict | None = None) -> tuple[str, list[dict]]:
    out: list[dict] = []
    # 1) 표 — 라벨 칸 오른쪽 빈 칸, 목록표(머리행 + 빈 행) 첫 빈 행
    def do_table_rows(tbl_xml: str, tno: int) -> str:
        placed = len(out)
        tbl_xml = _table_rows(tbl_xml, tno)
        if len(out) == placed and heads and tno in heads:
            tbl_xml = _spec_list_row(tbl_xml, tno, *heads[tno])
        return tbl_xml

    def _spec_list_row(tbl_xml: str, tno: int, head_rows: int, cols: list[str]) -> str:
        """만든 쪽이 머리줄 수·열 이름을 아는 목록표 — 짐작으로 필드가 하나도 안 박힌 표(2단 머리줄, 12자 넘는 머리)의
        첫 본문 행 빈 칸에 「표n:<열 이름>」. 행 이름(라벨)이 든 칸·좁은 칸은 건너뛴다."""
        rows = _TR.findall(tbl_xml)
        if head_rows >= len(rows):
            return tbl_xml
        r = rows[head_rows]
        r2 = r
        for c in _TC.findall(r):
            col = re.search(r'colAddr="(\d+)"', c)
            w = re.search(r'<hp:cellSz width="(\d+)"', c)
            if not col or _text(c) or "fieldBegin" in c or (w and int(w.group(1)) < MIN_SLOT_W):
                continue
            ci = int(col.group(1))
            head = cols[ci] if ci < len(cols) and cols[ci] else str(ci + 1)
            person = (people or {}).get(tno, False)
            name = names(f"입력:{head}" if person is None or person and head in person else f"표{tno}:{head}")
            pm = _LEAF_P.search(c)
            if not pm:
                continue
            c2 = c[:pm.start()] + _inject_into_para(pm.group(0), field_xml(name, f"{head} 입력", ids)) + c[pm.end():]
            r2 = r2.replace(c, c2, 1)
            out.append({"name": name, "kind": "입력" if name.startswith("입력:") else "표"})
        return tbl_xml.replace(r, r2, 1)

    def _table_rows(tbl_xml: str, tno: int) -> str:
        rows = _TR.findall(tbl_xml)
        texts = [[_text(c) for c in _TC.findall(r)] for r in rows]
        # 목록표 — 머리행(짧은 이름 칸)과 그 아래 빈 행 또는 예시 행(ㅇㅇ·○○·000 이 든 행)
        def example_row(r):
            return all(_blankish(c) for c in r) or any(re.search(r"ㅇㅇ|○○|◯◯|000", c) for c in r)
        listlike = (len(rows) >= 2 and len(texts[0]) >= 2 and all(texts[0]) and all(len(t) <= 12 for t in texts[0])
                    and not any(_blankish(t) and t for t in texts[0]) and all(example_row(r) for r in texts[1:]))
        new_rows = []
        for ri, r in enumerate(rows):
            cells = _TC.findall(r)
            ctexts = texts[ri]
            r2 = r
            for ci, c in enumerate(cells):
                if "<hp:tbl" in c or "fieldBegin" in c:
                    continue
                w = re.search(r'<hp:cellSz width="(\d+)"', c)
                if w and int(w.group(1)) < MIN_SLOT_W:            # 그림처럼 짠 표의 좁은 여백 칸 — 필드를 박으면 표가 늘어난다
                    continue
                target = None
                person = (people or {}).get(tno, False)      # 사람 칸 — None 이면 표 전체, 글 묶음이면 그 라벨·머리만
                if listlike and ri == 1:
                    head = texts[0][ci] if ci < len(texts[0]) else ""
                    mine = person is None or person and head in person
                    target = (names(f"입력:{head}" if mine else f"표{tno}:{head or ci + 1}"), head)
                elif not ctexts[ci] and ci > 0 and _real_label(ctexts[ci - 1]) and not listlike:
                    lab = ctexts[ci - 1]
                    mine = person is None or person and lab in person
                    target = (names(f"입력:{lab}" if mine else f"칸:{lab}"), lab)
                elif (ctexts[ci] and ci > 0 and _real_label(ctexts[ci - 1]) and not listlike and _instruction_cell(ctexts[ci])
                      and len([x for x in _LEAF_P.findall(c) if _text(x)]) == 1):
                    # 라벨 옆 칸의 작성 안내(「~을 요약 기술」) — 그 글을 필드로 감싸 쓸 자리로(안내는 필드 안내문으로 남긴다, 11-10 대화 187 요약본)
                    lab = ctexts[ci - 1]
                    target = (names(f"칸:{lab}"), lab, ctexts[ci][:60])
                if target:
                    pm = _LEAF_P.search(c)
                    if pm:
                        para = pm.group(0)
                        if ctexts[ci]:                       # 예시 글자(ㅇㅇㅇ) 칸 — 그 글자를 필드로 감싼다
                            a, b = field_parts(target[0], target[2] if len(target) > 2 else f"{target[1]} 입력", ids)
                            np_ = _wrap_placeholder(para, a, b)
                            if np_ is None and len(target) > 2:      # 작성 안내 글이 여러 조각(run) — 첫 조각 앞부터 끝 조각 뒤까지 감싼다
                                np_ = _wrap_span(para, a, b)
                            if np_ is None:
                                continue
                        else:
                            np_ = _inject_into_para(para, field_xml(target[0], target[2] if len(target) > 2 else f"{target[1]} 입력", ids))
                        c2 = c[:pm.start()] + np_ + c[pm.end():]
                        r2 = r2.replace(c, c2, 1)
                        out.append({"name": target[0], "kind": target[0].split(":", 1)[0] if target[0].startswith(("칸:", "입력:")) else "표"})
            new_rows.append((r, r2))
        for a, b in new_rows:
            if a != b:
                tbl_xml = tbl_xml.replace(a, b, 1)
        return tbl_xml

    # 가장 안쪽 표부터(표 안의 표) — 중첩 없는 표 조각만 골라 바꾼다
    tno = 0
    pos = 0
    pieces = []
    guide0 = _guide_spans(xml)                          # 서식 설명 쪽·목차 표 안의 표도 칸을 박지 않는다
    for m in re.finditer(r"<hp:tbl\b(?:(?!<hp:tbl\b).)*?</hp:tbl>", xml, re.S):
        tno += 1
        if _GUIDE.search(_text(m.group(0))) or _inside(m.start(), guide0):   # 작성방법·예시 상자 — 칸을 박지 않는다
            continue
        pieces.append((m.start(), m.end(), do_table_rows(m.group(0), tno)))
    if pieces:
        buf = []
        for a, b, rep in pieces:
            buf.append(xml[pos:a])
            buf.append(rep)
            pos = b
        buf.append(xml[pos:])
        xml = "".join(buf)
    # 2) 절 제목 — 번호 붙은 제목 문단(어디에 있든) 다음에 빈 문단 + 필드. 본문 글자 모양은 제목이 아닌 문단에서 가장 흔한 것
    body_cp = _body_cp(xml)

    guides = _guide_spans(xml) + _toc_spans(xml)          # 목차(표든 문단이든) 줄은 절 제목이 아니다
    tables = [(m.start(), m.end()) for m in re.finditer(r"<hp:tbl\b.*?</hp:tbl>", xml, re.S)]
    all_tables = _all_tables(xml)
    leaves = [(m.start(), m.end(), "" if "fieldBegin" in m.group(0) else _text(m.group(0)), "<hp:tbl" in m.group(0))
              for m in _LEAF_P.finditer(xml)]             # 이미 필드를 박은 칸은 빈 자리로 본다
    shapes = shape_spans(xml)

    def slot_follows(i: int) -> bool:
        """제목 뒤가 쓸 자리인가 — 빈 문단·작성방법 상자·빈 표·다음 제목이 먼저 오면 쓸 자리, 긴 설명 글이 먼저 오면 안내문.
        바로 다음 제목이 이 제목의 하위(「Ⅰ.」 아래 「1.」)면 상위 제목은 쓸 자리가 아니다 — 글은 하위 절에 쓴다."""
        me = _num_rank(leaves[i][2])
        for a, b, t, _ in leaves[i + 1:i + 6]:
            if _is_heading(t):
                return not (me == 0 and (_num_rank(t) or 0) > me)   # 로마 숫자 장 제목 바로 아래 하위 절만(「2.」 아래 「2.1」 은 예전처럼 쓸 자리)
            if _inside(a, guides):
                return True
            if not t:
                if me == 0:
                    continue                                     # 장 제목 상자 뒤 빈 줄 — 그 뒤가 하위 절이면 장 제목은 쓸 자리가 아니다(12-11 「Ⅰ.」 상자 아래 빈 줄 뒤 「1.」)
                return True
            if _NOTE_LINE.match(t) or re.fullmatch(r"\s*[(（<〈\[].*[)）>〉\]]\s*", t):
                continue                                         # 「※ …」「(…)」 줄은 제목에 달린 작성 안내다 — 제목인지 판단은 그 뒤 문단으로(12-07 결과보고서 「4)」 절 필드 빠짐)
            if len(t) >= 20 and _INSTRUCT.search(t):            # 작성·제출 지시 글이 먼저 오면 서식 안내의 번호 줄이다
                return False
        return True

    buf, pos = [], 0
    for i, (a, b, t, has_tbl) in enumerate(leaves):
        p = xml[a:b]
        if slots is not None:                           # 만든 쪽이 아는 제목 차례 — 짐작하지 않는다(표 칸 안 글은 제목이 아니다)
            if "fieldBegin" in p or has_tbl or not t or _inside(a, tables) or not slots.take(t):
                continue
        elif ("fieldBegin" in p or has_tbl or not _is_heading(t) or _inside(a, guides) or _grid_cell(xml, a, all_tables)
              or not slot_follows(i)):
            continue
        if _inside(a, shapes):
            # 제목이 글상자(장 제목 사각형) 안 — 쓸 자리는 그 상자를 품은 바깥 문단 뒤다(상자 안에 쓰면 본문·표가 상자를 키운다)
            top = _top_para_at(xml, a)
            if top is None or top[1] <= pos:
                continue
            p, b = xml[top[0]:top[1]], top[1]
        if a < pos:
            continue
        name = names(f"절:{t}")
        out.append({"name": name, "kind": "절"})
        at = b
        # 제목 바로 뒤 작성방법 상자가 있으면 쓸 자리는 그 상자 아래 — 읽는 차례가 「제목 → 안내 → 본문」
        while True:
            nxt = re.match(r"\s*<hp:p\b[^>]*>\s*<hp:run\b[^>]*>\s*<hp:tbl\b", xml[at:])
            g = next(((ga, gb) for ga, gb in guides if nxt and ga == at + nxt.end() - len("<hp:tbl")), None)
            if not g:
                break
            close = xml.find("</hp:p>", g[1])
            if close < 0:
                break
            at = close + len("</hp:p>")
        box = _empty_box_after(xml, at)
        if box:
            # 제목 아래 빈 작성 상자(칸 하나 빈 표) — 원본 작성자는 그 상자 안에 썼다(4번 4-4: 상자 안에 글·표·사진). 필드를 상자 칸에 박아
            # 본문이 상자 안에 들어가게 한다. 상자 밖에 쓰면 빈 상자가 아래에 남거나(8차) 상자를 떼야 했다(9차)
            pa, pb = box
            buf.append(xml[pos:pa])
            buf.append(_inject_into_para(xml[pa:pb], field_xml(name, "본문 입력", ids)))
            pos = pb
            continue
        buf.append(xml[pos:at])
        buf.append(_empty_para_after(p, field_xml(name, "본문 입력", ids), ids, body_cp))
        pos = at
    buf.append(xml[pos:])
    return "".join(buf), out


def _body_cp(xml: str) -> str:
    """본문 글자 모양 — 제목이 아닌 글 문단에서 가장 흔한 charPr(절 필드 새 문단이 제목의 굵은 글자를 물려받지 않게)."""
    from collections import Counter as _C
    cps = _C(re.search(r'charPrIDRef="(\d+)"', p).group(1) for p in _LEAF_P.findall(xml)
             if 'charPrIDRef="' in p and _text(p) and not _is_heading(_text(p)))
    return cps.most_common(1)[0][0] if cps else "0"


def _field_spans(xml: str) -> list[tuple[int, int, str]]:
    """누름틀 범위 [(여는 자리, 닫는 자리, 이름)] — 문단을 넘는 절 필드 안의 글인지 가르는 데 쓴다."""
    open_: dict[str, tuple[int, str]] = {}
    out = []
    for m in re.finditer(r'<hp:fieldBegin\b([^>]*)>|<hp:fieldEnd\b([^>]*)/>', xml):
        if m.group(1) is not None:
            i = re.search(r'\bid="(\d+)"', m.group(1))
            nm = re.search(r'\bname="([^"]*)"', m.group(1))
            if i:
                open_[i.group(1)] = (m.start(), nm.group(1) if nm else "")
        else:
            r = re.search(r'\bbeginIDRef="(\d+)"', m.group(2))
            if r and r.group(1) in open_:
                a, nm = open_.pop(r.group(1))
                out.append((a, m.end(), nm.replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")))
    return out


def add_heading_slot(data: bytes, title: str) -> tuple[bytes, str, list[str]] | None:
    """절 필드가 없는 제목 문단 뒤에 빈 절 필드 문단을 만든다(이미 만든 작업본에서 쓸 때 고치기, 12-07).
    제목 글(띄어쓰기 무시)이 같고 번호 제목 꼴(_is_heading)이며 표 밖·다른 절 필드 글 밖인 문단 — 그 뒤에 fieldize 와 같은 꼴
    (제목 문단 모양 + 본문 글자 모양)의 「절:<제목>」 문단. 돌려주는 것은 (새 바이트, 필드 이름, 같은 소제목을 이미 글에 단 절 이름들).
    그런 제목이 없거나 같은 이름 필드가 이미 있으면 None."""
    key = re.sub(r"\s+", "", str(title or ""))
    if not key:
        return None
    try:
        zin = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return None
    check_zip(zin)
    secs = sorted((n for n in zin.namelist() if _SEC.search(n)), key=lambda s: int(re.search(r"(\d+)", s.rsplit("/", 1)[-1]).group(1)))
    xmls = {n: zin.read(n).decode("utf-8") for n in secs}
    name = ("절:" + re.sub(r"\s+", " ", str(title)).strip())[:40]
    if any(nm == name for x in xmls.values() for *_, nm in _field_spans(x)):
        return None
    hit, dup = None, []
    for n in secs:
        xml = xmls[n]
        tables = _all_tables(xml)
        tocs = _toc_spans(xml)
        spans = [(a, b, nm) for a, b, nm in _field_spans(xml) if not nm.startswith(PARA)]
        for m in _LEAF_P.finditer(xml):
            t = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", m.group(0), flags=re.S))
            if re.sub(r"\s+", "", t) != key or not _is_heading(t) or _inside(m.start(), tables) or _inside(m.start(), tocs):
                continue
            own = next((nm for a, b, nm in spans if a < m.start() and m.end() <= b), None)
            if own:                                          # 앞 절 글에 소제목으로 단 같은 제목 — 건드리지 않고 알리기만
                if own not in dup:
                    dup.append(own)
                continue
            if hit is None:
                hit = (n, m)
    if hit is None:
        return None
    n, m = hit
    xml = xmls[n]
    ids = _Ids(list(xmls.values()))
    at, head_p = m.end(), m.group(0)
    if _inside(m.start(), shape_spans(xml)):              # 장 제목 상자 안 제목 — 상자를 품은 문단 뒤에(상자 안에 쓰지 않게)
        top = _top_para_at(xml, m.start())
        if top:
            at, head_p = top[1], xml[top[0]:top[1]]
    para = _empty_para_after(head_p, field_xml(name, "본문 입력", ids), ids, _body_cp(xml))
    new = {n: xml[:at] + para + xml[at:]}
    return _rezip(zin, new), name, dup


_EMPTY_P = re.compile(r"\s*<hp:p\b[^>]*>(?:(?!<hp:p\b|</hp:p>|<hp:tbl\b|<hp:pic\b|<hp:ctrl\b).)*</hp:p>", re.S)


def _empty_box_after(xml: str, at: int) -> tuple[int, int] | None:
    """at 뒤(빈 문단은 건너뜀) 첫 문단이 칸 하나짜리 빈 표(글·그림·필드·안쪽 표 없음)면 그 칸 첫 문단의 (시작, 끝). 아니면 None."""
    i = at
    while True:
        m = _EMPTY_P.match(xml, i)
        if not m or _text(m.group(0)):
            break
        i = m.end()
    m = re.match(r"\s*<hp:p\b[^>]*>\s*<hp:run\b[^>]*>\s*<hp:tbl\b", xml[i:i + 2000])
    if not m:
        return None
    t0 = i + m.end() - len("<hp:tbl")
    depth, j = 0, t0
    for tm in re.finditer(r"<hp:tbl\b|</hp:tbl>", xml[t0:]):
        depth += 1 if tm.group(0) != "</hp:tbl>" else -1
        if depth == 0:
            j = t0 + tm.end()
            break
    else:
        return None
    tbl = xml[t0:j]
    if (tbl.count("<hp:tbl") != 1 or len(re.findall(r"<hp:tc\b", tbl)) != 1 or "<hp:pic" in tbl or "fieldBegin" in tbl
            or _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", tbl, flags=re.S))):
        return None
    pm = _LEAF_P.search(tbl)
    return (t0 + pm.start(), t0 + pm.end()) if pm else None


# ── 양식 틀 표시 ── 코드로 짠 양식의 표에서 양식이 미리 적은 글(머리줄·라벨·행 이름)이 든 문단에 붙이는 문단 스타일.
# 본문에 표를 쓰면 같은 절의 빈 양식 표를 지우는데(webhwp_write), 「빈 틀」은 사용자 글이 있는가로 가른다 — 이 스타일이 아닌 문단의 글과
# 누름틀에 쓴 글이 사용자 글이다. 스타일은 한글이 저장해도 남고, 빈 칸에 친 글은 그 칸 문단(바탕글)을 따르므로 사용자 글로 읽힌다.
FORM_STYLE = "양식 틀"
FORM_KEEP_STYLE = "양식 틀 고정"       # 결재란·서명란 — 비어 있어도 본문 표로 바뀌는 자리가 아니다(지우지 않는다)


def form_style_id(header: str, name: str = FORM_STYLE) -> str | None:
    m = re.search(r'<hh:style\b[^>]*\bid="(\d+)"[^>]*\bname="%s"' % re.escape(name), header)
    return m.group(1) if m else None


def _ensure_form_style(header: str, name: str = FORM_STYLE) -> tuple[str, str]:
    sid = form_style_id(header, name)
    if sid is not None:
        return header, sid
    ids_ = [int(x) for x in re.findall(r'<hh:style\b[^>]*\bid="(\d+)"', header)]
    sid = str(max(ids_) + 1 if ids_ else 0)
    tag = (f'<hh:style id="{sid}" type="PARA" name="{name}" engName="Form Frame" paraPrIDRef="0" charPrIDRef="0" '
           f'nextStyleIDRef="0" langID="1042" lockForm="0"/>')
    header = header.replace("</hh:styles>", tag + "</hh:styles>", 1)
    header = re.sub(r'(<hh:styles\b[^>]*\bitemCnt=")(\d+)(")', lambda m: f"{m.group(1)}{int(m.group(2)) + 1}{m.group(3)}", header, count=1)
    return header, sid


def mark_form_text(data: bytes, keep: set[int] | None = None) -> bytes:
    """표 칸 안의 글 있는 문단(누름틀이 없는 것)에 「양식 틀」 스타일을 붙인다 — 양식을 만든 직후에만 부른다.
    keep — 문서 차례 표 번호(1부터, 작성방법 상자 포함) 가운데 결재란·서명란처럼 늘 남길 표. 그 표는 「양식 틀 고정」.
    작성방법 상자는 건너뛴다(지우는 대상이 아니다)."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    header, sid = _ensure_form_style(zin.read("Contents/header.xml").decode("utf-8"))
    if keep:
        header, kid = _ensure_form_style(header, FORM_KEEP_STYLE)
    count = [0]

    def mark_para(p: str, style: str) -> str:
        if "fieldBegin" in p or not _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", p, flags=re.S)):
            return p
        return re.sub(r'(<hp:p\b[^>]*\bstyleIDRef=")\d+', rf"\g<1>{style}", p, count=1)

    def mark_tbl(m: re.Match) -> str:
        t = m.group(0)
        count[0] += 1
        if _GUIDE.search(_text(t)):
            return t
        style = kid if keep and count[0] in keep else sid
        return _LEAF_P.sub(lambda pm: mark_para(pm.group(0), style), t)
    new = {"Contents/header.xml": header}
    for n in zin.namelist():
        if _SEC.search(n):
            new[n] = re.sub(r"<hp:tbl\b(?:(?!<hp:tbl\b).)*?</hp:tbl>", mark_tbl, zin.read(n).decode("utf-8"), flags=re.S)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            body = new[info.filename].encode("utf-8") if info.filename in new else zin.read(info.filename)
            zout.writestr(_zcopy(info), body, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def user_text_in_table(tbl: str, form_sid: str | None) -> bool | None:
    """양식 표에 사용자 글이 있는가 — 「양식 틀」 표시가 없는 표면 None(판정 못 함). 표시가 있으면 그 스타일이 아닌 문단에
    예시 글자(○○·0000)가 아닌 글이 하나라도 있으면 참."""
    if form_sid is None or not re.search(rf'<hp:p\b[^>]*\bstyleIDRef="{form_sid}"', tbl):
        return None
    # 이 함수가 받는 form_sid 는 「양식 틀」 하나 — 「양식 틀 고정」 표는 부르는 쪽(webhwp_write)이 먼저 거른다
    for m in _LEAF_P.finditer(tbl):
        p = m.group(0)
        if re.search(rf'^<hp:p\b[^>]*\bstyleIDRef="{form_sid}"', p):
            continue
        t = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", p, flags=re.S))
        if t and not _blankish(t):
            return True
    return False


MAX_UNZIPPED = 300 * 1024 * 1024        # 풀었을 때 전체 크기 한도 — 압축 폭탄 막기
MAX_RATIO = 200                          # 항목 하나의 압축률 한도(정상 hwpx 본문 XML 은 수십 배 안쪽)


def check_zip(zin: zipfile.ZipFile) -> None:
    """풀기 전에 크기·압축률을 잰다 — 작은 파일이 풀면서 메모리를 다 쓰지 않게."""
    total = 0
    for info in zin.infolist():
        total += info.file_size
        if info.compress_size and info.file_size > 1024 * 1024 and info.file_size / info.compress_size > MAX_RATIO:
            raise ValueError("한글 파일 구조가 비정상입니다(압축률이 지나치게 큼)")
    if total > MAX_UNZIPPED:
        raise ValueError("한글 파일이 너무 큽니다(풀었을 때 300MB 초과)")


_RUN_OPEN = re.compile(r"<hp:run\b[^>]*>")


def _split_lead_table_para(p: str) -> list[str] | None:
    """문단 맨 앞에 표가 앉고 그 뒤에 글이 이어지면 [표만 든 문단, 글 문단] 으로 나눈다. 못 나누면 None.
    표는 위·아래로 글을 비키는(TOP_AND_BOTTOM) 문단 기준 위치 0 표만 — 그래야 나눠도 보이는 차례(표 → 글)가 같다."""
    m0 = re.match(r"(<hp:p\b[^>]*>)(.*)(</hp:p>)$", p, re.S)
    if not m0:
        return None
    open_, body, close = m0.groups()
    body = re.sub(r"<hp:linesegarray>(?:(?!<hp:linesegarray>).)*?</hp:linesegarray>\s*$", "", body, flags=re.S)   # 이 문단 것만(표 칸 안 배치는 그대로)
    rm = _RUN_OPEN.match(body.lstrip())
    if not rm:
        return None
    lead = len(body) - len(body.lstrip())
    run_open = rm.group(0)
    i = lead + rm.end()
    # 첫 run 안: 표 앞에 글이 있으면 제목 뒤에 붙은 표가 아니다
    tb = body.find("<hp:tbl", i)
    if tb < 0 or _text(body[i:tb]):
        return None
    depth, j = 0, tb
    for m in re.finditer(r"<hp:tbl\b|</hp:tbl>", body[tb:]):
        depth += 1 if m.group(0) != "</hp:tbl>" else -1
        if depth == 0:
            j = tb + m.end()
            break
    else:
        return None
    tbl = body[tb:j]
    pos = re.search(r"<hp:pos\b[^>]*/>", tbl)
    if not pos or 'treatAsChar="0"' not in pos.group(0) or 'vertRelTo="PARA"' not in pos.group(0) \
            or not re.search(r'vertOffset="0"', pos.group(0)) or 'textWrap="TOP_AND_BOTTOM"' not in tbl[:400]:
        return None
    end_run = body.find("</hp:run>", j)
    if end_run < 0:
        return None
    rest_in_run = body[j:end_run]
    after = body[end_run + len("</hp:run>"):]
    if not _text(rest_in_run + after):
        return None
    table_para = open_ + body[:j] + "</hp:run>" + close
    text_body = (run_open + rest_in_run + "</hp:run>" if rest_in_run.strip() else "") + after
    return [table_para, open_ + text_body + close]


def split_lead_tables(data: bytes) -> tuple[bytes, int]:
    """다른 형식(워드)을 한글로 바꾸면 앞 표가 다음 제목 문단 안에 붙어 들어간다(「[표]2.2 분야별 추진 실적」).
    그러면 제목이 표 든 문단이라 절로 잡히지 않아, 그 절에 쓸 자리가 없고 앞 절의 표가 덮어써졌다(11-20 결과보고서 2차 시험).
    맨 바깥 문단만 보고, 표만 든 문단과 글 문단으로 나눈다. 바꾼 문단 수를 함께 돌려준다."""
    try:
        zin = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return data, 0
    check_zip(zin)
    new, total = {}, 0
    for n in zin.namelist():
        if not _SEC.search(n):
            continue
        xml = zin.read(n).decode("utf-8")
        out, pos, k = [], 0, 0
        for a, b in _top_level(xml):
            parts = _split_lead_table_para(xml[a:b]) if "<hp:tbl" in xml[a:b] else None
            if parts:
                out += [xml[pos:a], "".join(parts)]
                pos, k = b, k + 1
        if k:
            out.append(xml[pos:])
            new[n], total = "".join(out), total + k
    if not total:
        return data, 0
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            body = new[info.filename].encode("utf-8") if info.filename in new else zin.read(info.filename)
            ct = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            zout.writestr(_zcopy(info), body, compress_type=ct)
    return buf.getvalue(), total


_P_TAG = re.compile(r"<hp:p\b[^>]*>|</hp:p>")


def split_text_after_tables(xml: str, ids: "_Ids") -> str:
    """표가 든 바깥 문단에서 표 뒤에 이어 붙은 글(「</hp:tbl></hp:run><hp:run><hp:t>Ⅱ. 과제별 추진 실적</hp:t>」)을 새 문단으로 뗀다.
    11-23 묶음 B: docx 를 한글로 바꾼 작년 보고서에서 다음 절 제목이 앞 표와 같은 문단 안에 붙어, 절 찾기(잎 문단만 본다)가 Ⅱ~Ⅴ 를
    놓쳐 절 필드가 둘만 생겼다. 보이는 차례는 같다(표 다음 줄에 제목) — 문단 모양은 원래 문단 것을 그대로 쓴다."""
    out, pos, depth, start = [], 0, 0, None
    spans = []
    for m in _P_TAG.finditer(xml):
        if m.group(0).startswith("</"):
            depth -= 1
            if depth == 0 and start is not None:
                spans.append((start[0], start[1], m.end()))
                start = None
        else:
            if depth == 0:
                start = (m.start(), m.group(0))
            depth += 1
    for a, open_tag, b in spans:
        seg = xml[a:b]
        k = seg.rfind("</hp:tbl></hp:run>")
        if k < 0:
            continue
        tail = seg[k + len("</hp:tbl></hp:run>"):-len("</hp:p>")]
        if "<hp:tbl" in tail or "<hp:p" in tail or not re.search(r"<hp:t>[^<]*\S[^<]*</hp:t>", tail):
            continue
        new_open = re.sub(r'\bid="\d+"', f'id="{ids.new()}"', open_tag, count=1)
        out.append(xml[pos:a])
        out.append(seg[:k + len("</hp:tbl></hp:run>")] + "</hp:p>" + new_open + tail + "</hp:p>")
        pos = b
    out.append(xml[pos:])
    return "".join(out)


_BULLET_ONLY = re.compile(r"[❏❑□■○●◦▪▫◇◆·∙\-\s]+")
_PUA_ONLY = re.compile("[\ue000-\uf8ff\U000f0000-\U000ffffd]+[-\\d\\s]*")   # 양식 자리표시 글자(「󰊱」「󰊱-1」) — 12-05 53차 E: 「스마트 출석-1」


def bullet_slots(xml: str, ids: _Ids, taken: set) -> tuple[str, list[str]]:
    """글머리표(❏)만 든 내용 칸을 쓸 칸으로 — 라벨 칸(「목 적」「활용방안」) 오른쪽 칸의 글이 글머리표뿐이면 첫 문단의 글머리표 뒤에
    「칸:<라벨>」 필드를 박고 나머지 글머리표만 든 문단은 걷는다. (새 xml, 새 필드 이름). 12-05 51·53차 E(RISE 결과보고서 양식):
    칸에 ❏ 두 개만 있어 빈 칸 목록에 안 나오고, 다시 읽기 후보로 두 번 알려도 채우지 않고 끝났다."""
    tables = [t for t in _all_tables(xml) if xml[t[0]:t[1]].count("<hp:tbl") == 1]
    edits, names = [], []
    for a, b in tables:
        seg = xml[a:b]
        for tr in _TR.finditer(seg):
            cells = list(_TC.finditer(tr.group(0)))
            for i in range(1, len(cells)):
                cx = cells[i].group(0)
                if "fieldBegin" in cx or "<hp:pic" in cx:
                    continue
                body = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cx, flags=re.S))
                pua = bool(_PUA_ONLY.fullmatch(body.strip()))
                if not body.strip() or not (_BULLET_ONLY.fullmatch(body) or pua):
                    continue
                lab = _text(cells[i - 1].group(0)).strip()
                if not (2 <= len(re.sub(r"\s+", "", lab)) <= 14) or re.search(r"\d", lab) or _BULLET_ONLY.fullmatch(lab):
                    continue
                ps = list(_LEAF_P.finditer(cx))
                first = next((p for p in ps if _text(p.group(0)).strip()), None)
                if first is None:
                    continue
                name = f"칸:{lab}"
                k = 2
                while name in taken:
                    name, k = f"칸:{lab}#{k}", k + 1
                taken.add(name)
                p0 = first.group(0)
                tm = re.search(r"<hp:t>([^<]*)</hp:t>", p0)
                if not tm:
                    continue
                glyph = "" if pua else (tm.group(1).strip()[:1] or "❏")
                newp = p0[:tm.start()] + (f"<hp:t>{glyph} </hp:t>" if glyph else "") + field_xml(name, "내용 입력", ids) + p0[tm.end():]
                newp = re.sub(r"(<hp:ctrl><hp:fieldEnd\b[^>]*/></hp:ctrl>)(.*?)(</hp:run>)",
                              lambda m: m.group(1) + re.sub(r"<hp:t>[^<]*</hp:t>", "", m.group(2)) + m.group(3), newp, count=1, flags=re.S)
                cell_new = cx
                for p in reversed(ps):
                    if p is first:
                        cell_new = cell_new[:p.start()] + newp + cell_new[p.end():]
                    elif _BULLET_ONLY.fullmatch(_text(p.group(0)) or " ") and _text(p.group(0)).strip():
                        cell_new = cell_new[:p.start()] + cell_new[p.end():]
                base = a + tr.start() + cells[i].start()
                edits.append((base, base + len(cx), cell_new))
                names.append(name)
    for s0, e0, rep in sorted(edits, reverse=True):
        xml = xml[:s0] + rep + xml[e0:]
    return xml, names


def _rezip(zin: zipfile.ZipFile, new: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            body = new[info.filename].encode("utf-8") if info.filename in new else zin.read(info.filename)
            ct = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            zout.writestr(_zcopy(info), body, compress_type=ct)
    return buf.getvalue()


def fieldize(data: bytes, slots=None, people: dict | None = None, heads: dict | None = None) -> tuple[bytes, list[dict]]:
    """hwpx 바이트 → 필드를 박은 hwpx 바이트와 필드 목록. 이미 필드가 있으면 손대지 않는다(그 목록만).
    slots — 만든 쪽이 아는 제목 차례 [(제목 글, 잎 절인가)…](코드로 짠 공통 양식). 주면 그 잎 절에만 절 필드를 박고,
    없으면(학교 실물 서식) 글 꼴로 제목을 짐작한다.
    people — {표 번호(문서 차례, 1부터): 사람 칸 라벨 묶음 또는 None(표 전체)}. 날짜·서명·결재·달성률처럼 사람이 정하는 칸은
    「입력:<라벨>」 — 에이전트는 담당자에게 물어 받은 값만 넣는다(webhwp_agent.fill).
    heads — {표 번호: (머리줄 수, 열 이름들)}. 짐작으로 필드가 하나도 안 박힌 목록표(2단 머리줄 등)의 첫 본문 행에 「표n:<열>」."""
    try:
        zin = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("hwpx 파일이 아닙니다")
    check_zip(zin)
    names_ = zin.namelist()
    secs = [n for n in names_ if _SEC.search(n)]
    xmls = {n: zin.read(n).decode("utf-8") for n in secs}
    existing = re.findall(r'<hp:fieldBegin\b[^>]*type="CLICK_HERE"[^>]*name="([^"]*)"', "".join(xmls.values()))
    if existing:
        # 예전 규칙으로 박힌 절 필드는 지금 규칙으로 바로잡는다(옮김·뺌) — 문서함 양식은 반입 때 박은 필드를 그대로 써서 고친 규칙이 닿지 않았다
        ids0 = _Ids(list(xmls.values()))
        taken0 = set(existing)
        fixed = {}
        for n in secs:
            x0 = repair_section_fields(xmls[n], ids0)[0] if 'name="절:' in xmls[n] else xmls[n]
            x0 = lift_shape_fields(x0, ids0)[0] if "<hp:drawText" in x0 else x0
            x0 = bullet_slots(x0, ids0, taken0)[0]
            if x0 != xmls[n]:
                fixed[n] = x0
        if not fixed:
            return data, [{"name": n, "kind": "기존"} for n in existing]
        xmls.update(fixed)
        data = _rezip(zin, fixed)
        existing = re.findall(r'<hp:fieldBegin\b[^>]*type="CLICK_HERE"[^>]*name="([^"]*)"', "".join(xmls.values()))
        return data, [{"name": n, "kind": "기존"} for n in existing]
    ids, names = _Ids(list(xmls.values())), _Names()
    order = Slots(slots) if slots is not None else None
    fields: list[dict] = []
    new = {}
    for n in sorted(secs, key=lambda s: int(re.search(r"(\d+)", s.rsplit("/", 1)[-1]).group(1))):
        x, f = fieldize_xml(split_text_after_tables(xmls[n], ids), ids, names, order, people, heads)
        x, gone = repair_section_fields(x, ids)
        f = [d for d in f if d["name"] not in gone]
        x, extra = bullet_slots(x, ids, {d["name"] for d in fields + f})
        f += [{"name": nm, "kind": "칸"} for nm in extra]
        new[n] = strip_lineseg_in(x, lambda p: "fieldBegin" in p)    # 줄 배치 정보는 필드를 박은 문단만 지운다
        fields += f
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            body = new[info.filename].encode("utf-8") if info.filename in new else zin.read(info.filename)
            ct = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            zout.writestr(_zcopy(info), body, compress_type=ct)
    return buf.getvalue(), fields


_SEC_BEGIN = re.compile(r'<hp:fieldBegin\b[^>]*type="CLICK_HERE"[^>]*name="(절:[^"]*)"')


def _cell_at(xml: str, pos: int, tables: list[tuple[int, int]]) -> dict | None:
    """pos 를 품은 가장 안쪽 표 칸 — {s, e, r, c, rs, cs, tbl:(시작, 끝), cols}. 표 밖이면 None."""
    inner = [(a, b) for a, b in tables if a <= pos < b]
    if not inner:
        return None
    a, b = max(inner)
    tc = xml.rfind("<hp:tc ", a, pos)
    if tc < 0:
        return None
    end = xml.find("</hp:tc>", tc)
    if end < pos:                                            # 칸 안 안쪽 표의 칸이 잡혔다
        return None
    seg = xml[tc:end]
    ad = re.search(r'<hp:cellAddr colAddr="(\d+)" rowAddr="(\d+)"', seg[seg.rfind("<hp:cellAddr"):] if "<hp:cellAddr" in seg else "")
    sp = re.search(r'colSpan="(\d+)" rowSpan="(\d+)"', seg[seg.rfind("<hp:cellSpan"):] if "<hp:cellSpan" in seg else "")
    cols = re.search(r'colCnt="(\d+)"', xml[a:a + 600])
    if not ad or not sp or not cols:
        return None
    return {"s": tc, "e": end + len("</hp:tc>"), "c": int(ad.group(1)), "r": int(ad.group(2)), "cs": int(sp.group(1)),
            "rs": int(sp.group(2)), "tbl": (a, b), "cols": int(cols.group(1))}


def _row_cells(xml: str, tbl: tuple[int, int], row: int) -> list[dict]:
    """표의 한 행(바로 그 표의 칸만 — 안쪽 표 칸은 뺀다)의 칸들."""
    a, b = tbl
    out, depth, start = [], 0, None
    for m in re.finditer(r"<hp:tbl\b|</hp:tbl>|<hp:tc |</hp:tc>", xml[a:b]):
        g = m.group(0)
        if g == "<hp:tbl":
            depth += 1
        elif g == "</hp:tbl>":
            depth -= 1
        elif depth == 1 and g == "<hp:tc ":
            start = a + m.start()
        elif depth == 1 and g == "</hp:tc>" and start is not None:
            seg = xml[start:a + m.end()]
            tail = seg[seg.rfind("<hp:cellAddr"):]
            ad = re.search(r'colAddr="(\d+)" rowAddr="(\d+)"', tail)
            sp = re.search(r'colSpan="(\d+)" rowSpan="(\d+)"', tail)
            if ad and int(ad.group(2)) == row:
                out.append({"s": start, "e": a + m.end(), "c": int(ad.group(1)), "cs": int(sp.group(1)) if sp else 1, "xml": seg})
            start = None
    return out


def repair_section_fields(xml: str, ids: _Ids) -> tuple[str, list[str]]:
    """예전에 박힌 절 필드 바로잡기(12-05 51차 E, RISE 결과보고서 양식) — 고친 섹션 xml 과 뺀 필드 이름.
    1) 제목만 든 표 칸 아래 행에 같은 폭의 빈 칸이 있으면 쓸 자리는 그 빈 칸이다(「1. 수행내용」 / 빈 행). 제목 칸에 쓰면 글이 제목 칸에 붙고 아래 행이 비어 남았다.
    2) 한 행에 번호 글 칸이 둘 넘게 나란한 것(「붙임 | 1. 실적보고서 | 2. CQI보고서」)은 붙임 목록이지 절이 아니다 — 빈 절로 보고 아무 글이나 써 넣었다."""
    tables = _all_tables(xml)
    edits, dropped = [], []
    key = lambda t: re.sub(r"\s+", "", t)
    for m in _SEC_BEGIN.finditer(xml):
        name = m.group(1).replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
        pm = next((p for p in _LEAF_P.finditer(xml, max(0, xml.rfind("<hp:p ", 0, m.start()) - 1)) if p.start() <= m.start() < p.end()), None)
        if pm is None or _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", pm.group(0), flags=re.S)):
            continue                                         # 이미 글을 쓴 절은 그대로
        cell = _cell_at(xml, m.start(), tables)
        if cell is None:
            continue
        rest = xml[cell["s"]:pm.start()] + xml[pm.end():cell["e"]]
        if "<hp:tbl" in rest or "<hp:pic" in rest:
            continue
        head = key(_text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", rest, flags=re.S)))
        if head != key(name.split(":", 1)[1]):
            continue                                         # 칸에 제목 말고 다른 글도 있다 — 쓸 자리 판단을 바꾸지 않는다
        row = _row_cells(xml, cell["tbl"], cell["r"])
        numbered = [x for x in row if _is_heading(_text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", x["xml"], flags=re.S)))]
        if cell["cs"] < cell["cols"] and len(numbered) >= 2:
            edits.append((pm.start(), pm.end(), ""))
            dropped.append(name)
            continue
        below = [x for x in _row_cells(xml, cell["tbl"], cell["r"] + cell["rs"]) if x["c"] == cell["c"] and x["cs"] == cell["cs"]]
        if not below:
            continue
        bx = below[0]["xml"]
        if (_text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", bx, flags=re.S)) or "fieldBegin" in bx or "<hp:pic" in bx
                or bx.count("<hp:tbl") or "<hp:ctrl" in bx):
            continue
        bp = _LEAF_P.search(bx)
        if not bp:
            continue
        f = re.search(r"<hp:ctrl><hp:fieldBegin\b.*?</hp:fieldBegin></hp:ctrl>.*?<hp:ctrl><hp:fieldEnd\b[^>]*/></hp:ctrl>", pm.group(0), re.S)
        if not f:
            continue
        s0 = below[0]["s"] + bp.start()
        edits.append((s0, below[0]["s"] + bp.end(), _inject_into_para(bp.group(0), f.group(0))))
        edits.append((pm.start(), pm.end(), ""))
    for a, b, rep in sorted(edits, reverse=True):
        xml = xml[:a] + rep + xml[b:]
    return xml, dropped


def _unq_name(n: str) -> str:
    return n.replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _sibling_end(xml: str, at: int) -> int | None:
    """at 에서 바로 시작하는 문단(앞 공백 허용)의 끝 — 안쪽 문단(표 칸)까지 짝을 맞춘다. 문단이 아니면 None."""
    m = re.match(r"\s*<hp:p\b", xml[at:at + 4000])
    if not m:
        return None
    depth = 0
    for t in re.finditer(r"<hp:p\b[^>]*?(/?)>|</hp:p>", xml[at + m.start():]):
        if t.group(0).startswith("</"):
            depth -= 1
            if depth == 0:
                return at + m.start() + t.end()
        elif t.group(1) != "/":
            depth += 1
    return None


def lift_shape_fields(xml: str, ids: _Ids, only: set[str] | None = None) -> tuple[str, list[str]]:
    """글상자(장 제목 사각형 등) 안에 박힌 절 필드를 상자 밖 — 상자를 품은 바깥 문단 바로 뒤 — 로 옮긴다. (고친 xml, 옮긴 필드 이름).
    예전 fieldize 는 상자 안 제목 바로 뒤에 필드 문단을 넣어, 그 절에 쓴 본문·표가 제목 상자 안에 들어갔다(12-11 특성화 v4 요청 15).
    옮기는 것은 필드가 든 문단부터 닫는 문단까지와, 그 뒤 같은 상자 안에 이어진 표·그림 문단·같은 절의 이어 쓰기 필드 문단(앞서 쓴 결과)이다.
    새 문단 머리는 바깥 문단 모양을 따르고(새 id·쪽 나눔 없음), 아직 빈 필드면 글자 모양도 본문 글자로 바꾼다."""
    moved: list[str] = []
    while True:
        shapes = shape_spans(xml)
        if not shapes:
            return xml, moved
        hit = None
        for m in re.finditer(r'<hp:fieldBegin\b[^>]*\bid="(\d+)"[^>]*type="CLICK_HERE"[^>]*\bname="(절:[^"]*)"', xml):
            name = _unq_name(m.group(2))
            if (only is None or name in only) and name not in moved and _inside(m.start(), shapes):
                hit = (m, name)
                break
        if hit is None:
            return xml, moved
        m, name = hit
        moved.append(name)
        ps = xml.rfind("<hp:p ", 0, m.start())
        endm = re.search(rf'<hp:fieldEnd\b[^>]*beginIDRef="{m.group(1)}"', xml[m.end():])
        if ps < 0 or not endm:
            continue
        pe = xml.find("</hp:p>", m.end() + endm.end())
        if pe < 0:
            continue
        pe += len("</hp:p>")
        sec = name[2:]
        while True:                                          # 같은 상자 안에 이어진 이 절의 결과(표·그림·이어 쓰기 필드 문단)
            e = _sibling_end(xml, pe)
            if e is None:
                break
            blk = xml[pe:e]
            cont = re.search(r'<hp:fieldBegin\b[^>]*name="이어:([^"]*) \(\d+\)"', blk)
            if "<hp:tbl" in blk or "<hp:pic" in blk or (cont and _unq_name(cont.group(1)) == sec):
                pe = e
                continue
            break
        chunk = xml[ps:pe]
        xml = xml[:ps] + xml[pe:]
        top = _top_para_at(xml, ps)
        if top is None:
            xml = xml[:ps] + chunk + xml[ps:]               # 바깥 문단을 못 찾으면 그대로 둔다
            continue
        outer = re.match(r"<hp:p\b[^>]*>", xml[top[0]:]).group(0)
        head = re.sub(r'\bid="\d+"', f'id="{ids.new()}"', outer, count=1)
        head = re.sub(r'\bpageBreak="1"', 'pageBreak="0"', head)
        first = re.match(r"<hp:p\b[^>]*>", chunk)
        val = _span_text(chunk)
        chunk = head + chunk[first.end():]
        if not val:
            chunk = re.sub(r'(<hp:run\b[^>]*\bcharPrIDRef=")\d+(")', lambda r: r.group(1) + _body_cp(xml) + r.group(2), chunk, count=1)
        k = chunk.find("</hp:p>") + len("</hp:p>")
        if "<hp:p" not in chunk[1:k]:                       # 필드 문단의 줄 배치는 상자 폭으로 잰 것 — 지워 한글이 새 폭으로 다시 잰다
            chunk = _LINESEG.sub("", chunk[:k]) + chunk[k:]
        xml = xml[:top[1]] + chunk + xml[top[1]:]


def _span_text(chunk: str) -> str:
    return _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", chunk, flags=re.S))


# ── 문서 전체 공동 편집(10-26) — 칸 밖 문단도 이름 없는 칸(「문단:n」)으로 감싼다 ──
# 칸(누름틀) 안만 여럿이 실시간으로 고칠 수 있어, 제목·소제목·안내 글·표 칸은 「문서 틀 고치기」 로 한 사람씩만 고쳤다.
# 사용자 — 「칸 있는 곳만 수정하는 게 아니잖아. 전체 영역에 대한 수정이 가능해야 하고, 표기도 떠야」.
# 글만 든 문단(표 칸 안 포함)을 안내 글 없는 칸으로 감싸면 칸 공동 편집(임대·바뀐 부분·이름표)이 문서 전체에 그대로 듣는다.
# 그림·표·머리말 같은 개체가 든 문단, 머리말·꼬리말·각주·글상자 안, 이미 칸 안인 문단은 건너뛴다(그런 고침은 여전히 문서 틀).
PARA = "문단:"
_PLAIN_TAGS = {"hp:p", "hp:run", "hp:t", "hp:tab", "hp:lineBreak", "hp:linesegarray", "hp:lineseg", "hp:nbSpace",
               "hp:fwSpace", "hp:hyphen", "hp:markpenBegin", "hp:markpenEnd"}
_TAG = re.compile(r"<(hp:[A-Za-z]+)\b")
_NO_WRAP = re.compile(r"<(hp:header|hp:footer|hp:footNote|hp:endNote|hp:drawText)\b.*?</\1>", re.S)


def is_para(name: str) -> bool:
    return str(name or "").startswith(PARA)


def _plain(p: str) -> bool:
    return all(t in _PLAIN_TAGS for t in _TAG.findall(p))


def _wrap_para(p: str, begin: str, end: str) -> str:
    p = _LINESEG.sub("", p)
    m = re.search(r"<hp:run\b[^>]*?/>", p)
    if m and p.find("<hp:run") == m.start():                    # 닫힌 꼴 run 하나뿐인 빈 문단
        p = p[:m.start()] + re.sub(r"/>$", ">", m.group(0)) + "</hp:run>" + p[m.end():]
    first = re.search(r"<hp:run\b[^>]*>", p)
    if not first:
        head = re.match(r"<hp:p\b[^>]*>", p)
        return p[:head.end()] + f'<hp:run charPrIDRef="0">{begin}<hp:t/>{end}</hp:run>' + p[head.end():]
    p = p[:first.end()] + begin + p[first.end():]
    last = p.rfind("</hp:run>")
    return p[:last] + end + p[last:]


def wrap_rest_xml(xml: str, ids: _Ids, start: int) -> tuple[str, int]:
    """한 섹션 — 감싼 문단 수와 함께. start 는 이어 붙일 「문단:n」 번호."""
    skip = [(m.start(), m.end()) for m in _NO_WRAP.finditer(xml)] + _guide_spans(xml)   # 작성방법 안내 상자는 쓸 칸이 아니다(감싸면 다 쓴 절에서 떼지 못했다, 11-10)
    out, pos, open_, n = [], 0, 0, start
    for m in _LEAF_P.finditer(xml):
        p = m.group(0)
        b, e = p.count("<hp:fieldBegin"), p.count("<hp:fieldEnd")
        inside = open_ > 0
        open_ = max(0, open_ + b - e)
        if inside or b or e or _inside(m.start(), skip) or not _plain(p):
            continue
        n += 1
        begin, end = field_parts(f"{PARA}{n}", "", ids)
        out.append(xml[pos:m.start()])
        out.append(_wrap_para(p, begin, end))
        pos = m.end()
    out.append(xml[pos:])
    return "".join(out), n - start


def count_rest(data: bytes) -> int:
    """감쌀 문단 수(바꾸지 않고 세기만)."""
    _, k = wrap_rest(data, dry=True)
    return k


def wrap_rest(data: bytes, limit: int | None = None, dry: bool = False) -> tuple[bytes, int]:
    """hwpx → 칸 밖 글 문단을 모두 「문단:n」 칸으로 감싼 hwpx 와 감싼 수. 감쌀 것이 없거나 limit 을 넘으면 그대로(수는 셈)."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    check_zip(zin)
    secs = sorted([n for n in zin.namelist() if _SEC.search(n)], key=lambda s: int(re.search(r"(\d+)", s.rsplit("/", 1)[-1]).group(1)))
    xmls = {n: zin.read(n).decode("utf-8") for n in secs}
    used = [int(x) for x in re.findall(r'name="' + PARA + r'(\d+)"', "".join(xmls.values()))]
    ids, k0 = _Ids(list(xmls.values())), max(used, default=0)
    new, k = {}, k0
    # 같은 이름 칸이 둘이면(칸째 복사해 붙여 넣음) 하나만 이름을 지키고 나머지는 새 「문단:n」 으로 — 같은 이름이면 칸 글이 엉뚱한 칸에 들어간다.
    # 지키는 쪽은 다른 칸 안에 들어가지 않은 것(원래 자리), 없으면 앞의 것. 붙여 넣은 복사본은 붙인 칸 안에 들어가 있다
    tok = re.compile(r'(<hp:fieldBegin\b[^>]*?\s)name="([^"]*)"|<hp:fieldEnd\b')
    occ: dict[str, list[tuple[str, int, bool]]] = {}
    for n in secs:
        depth = 0
        for m in tok.finditer(xmls[n]):
            if m.group(0).startswith("<hp:fieldEnd"):
                depth = max(0, depth - 1)
                continue
            if "CLICK_HERE" in m.group(1):
                occ.setdefault(m.group(2), []).append((n, m.start(), depth > 0))
            depth += 1
    rename_at: set[tuple[str, int]] = set()
    for name, lst in occ.items():
        if len(lst) < 2:
            continue
        keep = next((o for o in lst if not o[2]), lst[0])
        rename_at |= {(o[0], o[1]) for o in lst if o is not keep}
    for n in secs:
        def rename(m, n=n):
            nonlocal k
            if (n, m.start()) not in rename_at:
                return m.group(0)
            k += 1
            return m.group(1) + f'name="{PARA}{k}"'
        x = re.sub(r'(<hp:fieldBegin\b[^>]*?\s)name="([^"]*)"', rename, xmls[n])
        new[n], c = wrap_rest_xml(x, ids, k)
        k += c
    total = k - k0
    if dry or not total or (limit is not None and total > limit):
        return data, total
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            body = new[info.filename].encode("utf-8") if info.filename in new else zin.read(info.filename)
            ct = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            zout.writestr(_zcopy(info), body, compress_type=ct)
    return buf.getvalue(), total


# ── 첨부 서식을 제출본 꼴로(11-10 사용자: 「작성 서식·예시 등등 이런 부분은 지우고 실제 필요한 부분을 가지고 작업」) ──
# 사업이 준 작성 서식에는 서식 설명 쪽(작성·제출 요령, 규격, 제출 서류, 유의사항), 【작성방법】 상자, 견본 값(「예) 수도권」), 서식 번호 머리가
# 들어 있다. 작업본은 표지·장·절 제목·쓸 자리·제출용 표 틀만 남기고, 뺀 안내는 다음 쓸 자리 이름으로 묶어 돌려준다(작업본 기록 meta guides —
# 에이전트가 절마다 읽는다). 가르는 기준은 일반 낱말·모양(상자 표, 안내 머리, ※ 안내 줄, 예시 표시)이다.
_SAMPLE = re.compile(r"^\s*(?:예\s*\)|\(\s*예\s*시?\s*\)|예시\s*[:)\]]|<\s*예시?\s*>)")
_FORM_NO = re.compile(r"^\s*[\[【〔<(]\s*(?:서식|별지|별첨|양식|붙임)\s*(?:제\s*)?[\dⅠ-Ⅹ][\d\-–.]*\s*(?:호)?\s*[\]】〕>)]")
_NOTE_LINE = re.compile(r"^\s*[※*]\s*\S")
_FORM_NOTE = re.compile(r"분량|쪽\s*이내|면\s*이내|제외|삭제\s*후|서식")          # 「※ 본문 분량에서 제외」 처럼 서식 쪽수·제출 규칙을 적은 ※ 줄
_OUR_FIELD = re.compile(r'<hp:fieldBegin\b[^>]*type="CLICK_HERE"')
# 표 칸의 견본 값 — 자리표시 글자(OO·○○·ㅇㅇ·ㅁㅁ)·0 으로 채운 수(00명·000·(0000000))·말줄임 하나. 칸 글이 이것뿐이면 비운다
_PH_RUN = re.compile(r"[OＯ○◯ㅇ](?:\s?[OＯ○◯ㅇ])+|ㅁ{2,}|ㅇ(?=\s*[가-힣(])|(?<![\d,.])0{2,}(?![\d,.])")
_PH_REST = re.compile(r"[\s()\[\]·.,:~\-/%①-⑳]|학과|학부|전공|단과대학|대학교|대학|과|명|개|원|건|점|년|월|일|호|번")
_PH_UNI = re.compile(r"[OＯ○◯ㅇ]{2,}\s*(?=대학교|대학(?!원))")
_PH_SIGN = re.compile(r"[OＯ○◯ㅇ](?:\s*[OＯ○◯ㅇ]){1,}(?=\s*\(\s*인\s*\))")
_ELLIPSIS = re.compile(r"^\s*(?:…|⋯|\.{3}|·{3})\s*$")


def sample_cell(t: str) -> bool:
    """표 칸 글이 견본 값뿐인가 — 「OO학과(OO전공)」「00명」「000」「(0000000)」「ㅇㅇ학부(과)」「① ㅇㅇㅇㅇㅇ」「…」.
    자리표시를 떼고 단위·흔한 꼬리말(학과·명·개·대학교 …)까지 떼면 남는 글이 없는 것만(라벨·실제 값은 남는다)."""
    t = (t or "").strip()
    if not t or len(t) > 40:
        return False
    if _ELLIPSIS.match(t):
        return True
    if not _PH_RUN.search(t):
        return False
    return not _PH_REST.sub("", _PH_RUN.sub("", t))


def _top_level(xml: str) -> list[tuple[int, int]]:
    """맨 바깥 문단 범위(표 칸 안 문단이 아닌 것)."""
    out, depth, start = [], 0, 0
    for m in re.finditer(r"<hp:p\b[^>]*?(/?)>|</hp:p>", xml):
        if m.group(0).startswith("</"):
            depth -= 1
            if depth == 0:
                out.append((start, m.end()))
        elif m.group(1) != "/":
            if depth == 0:
                start = m.start()
            depth += 1
    return out


def _fill_known(t: str, facts: dict | None) -> str:
    """견본 기관 이름·서명 자리(「○○대학교」「○ ○ ○ (인)」)를 기관 정보로 — 값은 institution.facts 에서만, 모르면 그대로."""
    if not facts:
        return t
    uni = (facts.get("대학명") or "").strip()
    head = (facts.get("총장") or "").strip()
    if uni:
        t = _PH_UNI.sub(lambda m: re.sub(r"(대학교|대학)$", "", uni) if uni.endswith(("대학교", "대학")) else uni, t)
    if head:
        t = _PH_SIGN.sub(" ".join(head), t)
    return t


def clear_samples(data: bytes, facts: dict | None = None) -> tuple[bytes, int]:
    """표 칸의 견본 값을 비운다 — 「예) 수도권」「(예시) …」 와 자리표시뿐인 칸(「OO학과(OO전공)」「00명」「ㅇㅇㅇ」「…」, sample_cell).
    비운 칸은 라벨 옆 빈 칸이 되어 쓸 자리로 잡힌다. 견본 기관 이름·서명 자리는 기관 정보(facts)로 알면 그 값으로(_fill_known).
    안내 상자·서식 설명 쪽 안은 그대로."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    check_zip(zin)
    new, n_ = {}, 0
    for name in zin.namelist():
        if not _SEC.search(name):
            continue
        xml = zin.read(name).decode("utf-8")
        guides = _guide_spans(xml)
        cells = [(m.start(), m.end()) for m in _TC.finditer(xml)]
        parts, pos = [], 0
        for m in _LEAF_P.finditer(xml):
            if "<hp:tbl" in m.group(0) or _inside(m.start(), guides):
                continue
            t = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", m.group(0), flags=re.S))
            if not t or _OUR_FIELD.search(m.group(0)):
                continue
            in_cell = _inside(m.start(), cells)
            if in_cell and ((_SAMPLE.match(t) and len(t) <= 80) or sample_cell(t)):
                body = re.sub(r"<hp:t>[^<]*</hp:t>", "<hp:t></hp:t>", m.group(0))
            else:
                body = re.sub(r"<hp:t>([^<]*)</hp:t>", lambda k: f"<hp:t>{_fill_known(k.group(1), facts)}</hp:t>", m.group(0))
                if body == m.group(0):
                    continue
            parts.append(xml[pos:m.start()])
            parts.append(body)
            pos = m.end()
            n_ += 1
        if parts:
            parts.append(xml[pos:])
            new[name] = "".join(parts)
    if not new:
        return data, 0
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            body = new[info.filename].encode("utf-8") if info.filename in new else zin.read(info.filename)
            zout.writestr(_zcopy(info), body, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    return buf.getvalue(), n_


def _block_kind(xml: str, a: int, b: int, guides: list[tuple[int, int]]) -> str | None:
    """맨 바깥 문단 하나가 뺄 덩어리면 그 갈래, 아니면 None. 필드(쓸 자리)가 든 문단은 늘 남긴다."""
    p = xml[a:b]
    if _OUR_FIELD.search(p):
        return None                                       # 쓸 자리(누름틀)가 든 문단 — 하이퍼링크 같은 다른 필드는 세지 않는다(제출 요령 쪽의 누리집 주소, 11-10)
    t = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", p, flags=re.S))
    if "<hp:tbl" in p:
        if "<hp:pic" in p:
            return None
        tb = _all_tables(p)
        outer = p[tb[0][0]:tb[0][1]] if tb else ""
        first = (_own_paras(outer)[:1] or [""])[0]
        if _TOC_HEAD.match(first):
            return None                                   # 목차 표는 제출본에도 있다
        rows = len(re.findall(r"<hp:tr\b", outer)) - sum(len(re.findall(r"<hp:tr\b", p[x:y])) for x, y in tb[1:] if not any(x2 < x and y <= y2 for x2, y2 in tb[1:]))
        # 안내 상자 — 첫 줄이 【작성방법】 같은 안내 표시이거나, 한 줄짜리 상자에 안내 표시가 든 것(제출용 표의 칸 글 「(예시)」 로는 빼지 않는다)
        if re.match(r"^\s*【", first) and _GUIDE.search(first) or re.match(r"^\s*【[^】]{2,20}】", first) and _INSTRUCT.search(t) \
                or rows == 1 and _GUIDE.search(t):
            return "작성방법 상자"
        if _GUIDE_HEAD.search(first) and len(first) <= 40:
            return "서식 설명 쪽"                           # 「사업계획서 작성 및 제출 요령」 처럼 첫머리가 서식 안내인 쪽
        return None
    if not t:
        return None
    if _FORM_NO.match(t) and len(t) <= 60 and not re.match(r"^\s*[\[【〔<(]\s*(?:붙임|별첨)", t):
        return "서식 번호 머리"                             # 「[붙임 1]」「[별첨 2]」 머리는 제출본에도 남는다(12-07 캡스톤: 사람이 쓴 완성본에 그대로)
    if _NOTE_LINE.match(t) and (_INSTRUCT.search(t) or _FORM_NOTE.search(t) or "예시" in t) and len(t) <= 300:
        return "안내 줄"
    if re.match(r"^\s*#\s*\S", t) and len(t) <= 30:
        return "서식 표시 줄"                               # 「# 사업계획서 표지」 처럼 서식 쪽 이름을 적은 줄
    return None


_COVER_FORM = re.compile(r"((?:계획|보고|신청|제안|명세|결과)서)\s*(?:작성\s*)?(?:서식|양식)\s*$")


def _cover_title(xml: str) -> tuple[str, int]:
    """첫 쪽(표지) 제목의 「…계획서 작성 서식」 → 「…계획서」 — 서식 표지 제목 그대로면 제출본 표지가 「작성 서식」 으로 남았다(11-10).
    첫 구역 앞부분(필드 앞)의 짧은 글 조각만 본다. 안의 글이 아니라 끝말(작성 서식·양식)만 뗀다."""
    head_end = xml.find("fieldBegin")
    head_end = head_end if head_end > 0 else len(xml)
    n_ = 0

    def fix(m):
        nonlocal n_
        t = m.group(1)
        if len(t) > 60 or m.start() > head_end:
            return m.group(0)
        u = _COVER_FORM.sub(r"\1", t)
        if u != t:
            n_ += 1
            return f"<hp:t>{u}</hp:t>"
        return m.group(0)
    return re.sub(r"<hp:t>([^<]*)</hp:t>", fix, xml), n_


def _is_guide_box(tbl: str) -> bool:
    """표 하나가 【작성방법】 같은 안내 상자인가 — 첫 줄이 【…】 안내 표시이거나, 한 칸짜리 표에 안내 표시가 든 것. 쓸 자리가 든 표는 아니다."""
    if _OUR_FIELD.search(tbl):
        return False
    own = _own_paras(tbl)
    first = (own[:1] or [""])[0]
    if re.match(r"^\s*【", first) and (_GUIDE.search(first) or _INSTRUCT.search(" ".join(own[:3]))):
        return True
    m = re.match(r"<hp:tbl\b[^>]*>", tbl)
    one = bool(m and re.search(r'rowCnt="1"', m.group(0)) and re.search(r'colCnt="1"', m.group(0)))
    return one and bool(_GUIDE.search(" ".join(own[:2])))


def _drop_inner_boxes(xml: str) -> tuple[str, list[tuple[int, str]]]:
    """다른 표 옆·안에 붙은 안내 상자 표를 뺀다 — 신청서·요약 표 바로 아래 【작성방법】 상자가 같은 문단에 든 꼴(11-10 서식2-1 에서 일곱 곳 남음).
    돌려주는 것은 (새 글, [(뺀 자리, 뺀 글)]). 가장 바깥 상자만(상자 안의 표는 함께 빠진다)."""
    boxes = [(a, b) for a, b in _all_tables(xml) if _is_guide_box(xml[a:b])]
    outer = [(a, b) for a, b in boxes if not any(x < a and b <= y for x, y in boxes)]
    out = []
    for a, b in reversed(outer):
        out.insert(0, (a, _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", xml[a:b], flags=re.S))))
        xml = xml[:a] + xml[b:]
    return xml, out


def _keep_guides(boxes, xml, xmls, order, si, guides_out, removed) -> None:
    """뺀 안내 상자 글을 다음 쓸 자리 이름으로 묶어 둔다(작업본 기록 meta guides — 에이전트가 절마다 읽는다)."""
    for at, txt in reversed(boxes):
        nxt = re.search(r'<hp:fieldBegin\b[^>]*name="([^"]*)"', xml[at:])
        if not nxt:
            nxt = re.search(r'<hp:fieldBegin\b[^>]*name="([^"]*)"', "".join(xmls[n] for n in order[si + 1:]))
        key = nxt.group(1) if nxt else "서식 안내"
        if txt:
            guides_out[key] = (txt + ("\n" + guides_out[key] if key in guides_out else ""))[:4000]
        removed.append(f"작성방법 상자: {txt[:60]}")


def submission_clean(data: bytes) -> tuple[bytes, dict[str, str], list[str]]:
    """필드를 박은 작업본 → (제출본 꼴 작업본, {다음 쓸 자리 이름: 뺀 안내 글}, 뺀 덩어리 목록). 쓸 자리가 없는 쪽 첫머리 안내는 「서식 안내」 로 묶는다."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    check_zip(zin)
    new: dict[str, str] = {}
    guides_out: dict[str, str] = {}
    removed: list[str] = []
    order = sorted((n for n in zin.namelist() if _SEC.search(n)), key=lambda s: int(re.search(r"(\d+)", s.rsplit("/", 1)[-1]).group(1)))
    xmls = {n: zin.read(n).decode("utf-8") for n in order}
    for si, name in enumerate(order):
        xml = xmls[name]
        if si == 0:
            xml, n_cover = _cover_title(xml)
            if n_cover:
                new[name] = xml
                removed.append("표지 제목의 「작성 서식」")
        guides = _guide_spans(xml)
        cut = []
        for a, b in _top_level(xml):
            k = _block_kind(xml, a, b, guides)
            if k:
                cut.append((a, b, k))
        if not cut:
            xml2, boxes = _drop_inner_boxes(xml)
            if boxes:
                _keep_guides(boxes, xml2, xmls, order, si, guides_out, removed)
                new[name] = xml2
            continue
        # 남는 문단이 하나도 없으면 빈 문단 하나는 둔다(구역 설정·쪽 모양을 품은 첫 문단은 지우지 않는다)
        keep_first = _top_level(xml)[0] if _top_level(xml) else None
        for a, b, k in reversed(cut):
            frag = xml[a:b]
            txt = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", frag, flags=re.S))
            nxt = re.search(r'<hp:fieldBegin\b[^>]*name="([^"]*)"', xml[b:])
            if not nxt:
                later = "".join(xmls[n] for n in order[si + 1:])
                nxt = re.search(r'<hp:fieldBegin\b[^>]*name="([^"]*)"', later)
            key = "서식 안내" if k == "서식 설명 쪽" or not nxt else nxt.group(1)
            if txt:
                guides_out[key] = (txt + ("\n" + guides_out[key] if key in guides_out else ""))[:4000]
            removed.insert(0, f"{k}: {txt[:60]}")
            if keep_first and a == keep_first[0] and "<hp:secPr" in frag:
                # 구역 설정이 든 첫 문단 — 글·표만 비우고 문단은 남긴다
                head = re.match(r"<hp:p\b[^>]*>", frag).group(0)
                sec = re.search(r"<hp:run\b[^>]*>\s*<hp:secPr\b.*?</hp:secPr>.*?</hp:run>", frag, re.S)
                xml = xml[:a] + head + (re.sub(r"<hp:tbl\b.*</hp:tbl>", "", sec.group(0), flags=re.S) if sec else "") + "</hp:p>" + xml[b:]
            else:
                xml = xml[:a] + xml[b:]
                # 뺀 문단이 쪽·단 나누기를 품었으면 다음 문단이 이어받는다 — 12-07 캡스톤: 「[붙임 1]」 머리의 쪽 나누기가 함께 빠져
                # 경비 내역서 제목·표가 갈리고 [붙임 3] 표지 상자가 잘리며 「1. 개요」 가 앞 쪽과 겹쳤다
                head_ = re.match(r"<hp:p\b[^>]*>", frag)
                if head_:
                    for attr_ in ("pageBreak", "columnBreak"):
                        if f'{attr_}="1"' in head_.group(0):
                            m_ = re.compile(r"<hp:p\b[^>]*>").match(xml, a)
                            if m_ and f'{attr_}="0"' in m_.group(0):
                                xml = xml[:a] + m_.group(0).replace(f'{attr_}="0"', f'{attr_}="1"', 1) + xml[m_.end():]
        xml, boxes = _drop_inner_boxes(xml)
        _keep_guides(boxes, xml, xmls, order, si, guides_out, removed)
        new[name] = xml
    if not new:
        return data, {}, []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            body = new[info.filename].encode("utf-8") if info.filename in new else zin.read(info.filename)
            zout.writestr(_zcopy(info), body, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    return buf.getvalue(), guides_out, removed
