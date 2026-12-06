"""12-06 서식 검토 고침 — 긴 글 칸 위 맞춤, 부호 단계 깊이 고정, 캡션 번호·정렬, 채운 표 정렬·합계·열 폭, 그림 위 간격."""
import io
import re
import zipfile

from tests.test_webhwp_form_create import DESIGN
from zzaimy.app import level_ladder as ll
from zzaimy.app import webhwp_flow as fl
from zzaimy.app import webhwp_form_create as fc
from zzaimy.app import webhwp_style as ws
from zzaimy.app import webhwp_write as ww

HDR = ('<hh:head><hh:borderFills itemCnt="2">'
       '<hh:borderFill id="1" threeD="0"><hh:leftBorder type="SOLID" width="0.12 mm" color="#000000"/>'
       '<hh:rightBorder type="SOLID" width="0.12 mm" color="#000000"/><hh:topBorder type="SOLID" width="0.12 mm" color="#000000"/>'
       '<hh:bottomBorder type="SOLID" width="0.12 mm" color="#000000"/></hh:borderFill>'
       '<hh:borderFill id="2" threeD="0"><hh:leftBorder type="SOLID" width="0.12 mm" color="#000000"/>'
       '<hh:rightBorder type="SOLID" width="0.12 mm" color="#000000"/><hh:topBorder type="SOLID" width="0.12 mm" color="#000000"/>'
       '<hh:bottomBorder type="SOLID" width="0.12 mm" color="#000000"/>'
       '<hc:fillBrush><hc:winBrush faceColor="#E5E5E5" hatchColor="#999999" alpha="0"/></hc:fillBrush></hh:borderFill>'
       '</hh:borderFills><hh:charProperties itemCnt="1"><hh:charPr id="1" height="1000" textColor="#000000"></hh:charPr>'
       '</hh:charProperties><hh:paraProperties itemCnt="3">'
       '<hh:paraPr id="1"><hh:align horizontal="JUSTIFY"/><hh:breakSetting keepWithNext="0"/><hp:default><hc:prev value="0"/></hp:default></hh:paraPr>'
       '<hh:paraPr id="2"><hh:align horizontal="CENTER"/><hh:breakSetting keepWithNext="0"/><hp:default><hc:prev value="0"/></hp:default></hh:paraPr>'
       '<hh:paraPr id="3"><hh:align horizontal="LEFT"/><hh:breakSetting keepWithNext="0"/><hp:default><hc:prev value="0"/></hp:default></hh:paraPr>'
       '</hh:paraProperties></hh:head>')


def _p(t, pp="1"):
    return f'<hp:p id="0" paraPrIDRef="{pp}"><hp:run charPrIDRef="1"><hp:t>{t}</hp:t></hp:run></hp:p>'


def _tc(r, c, paras, width=10000, bid="1", va="CENTER"):
    return (f'<hp:tc name="" borderFillIDRef="{bid}"><hp:subList id="" vertAlign="{va}">{"".join(paras)}</hp:subList>'
            f'<hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="1"/>'
            f'<hp:cellSz width="{width}" height="2000"/></hp:tc>')


def _tbl(rows, cols):
    return (f'<hp:tbl id="1" pageBreak="CELL" rowCnt="{len(rows)}" colCnt="{cols}">'
            + "".join(f"<hp:tr>{''.join(r)}</hp:tr>" for r in rows) + "</hp:tbl>")


def _grid(rows, widths, head_bid="2", pp="1"):
    return _tbl([[_tc(r, c, [_p(t, pp)], widths[c], head_bid if r == 0 else "1") for c, t in enumerate(row)]
                 for r, row in enumerate(rows)], len(widths))


# ── 1. 긴 글 칸 위 맞춤 ──
def test_long_cell_with_table_goes_top_short_cells_stay():
    inner = _grid([["날짜", "인원"], ["9월", "12명"]], [5000, 5000])
    body = [_p("활동 개요"), _p("봉사 동아리는 2학기에 어르신 대상 봉사활동을 했다. " * 3),
            '<hp:p id="0" paraPrIDRef="1"><hp:run charPrIDRef="1">' + inner + "</hp:run></hp:p>",
            _p("성과 및 만족도"), _p("어르신 만족도 조사에 21명이 응답해 평균 4.7점을 기록했다.")]
    outer = _tbl([[_tc(0, 0, [_p("이름")]), _tc(0, 1, [_p("홍길동")])], [_tc(1, 0, body, 20000)]], 2)
    out, n = fl.top_long_cells("<sec>" + outer + "</sec>")
    assert n == 1
    assert out.count('vertAlign="TOP"') == 1 and "활동 개요" in out.split('vertAlign="TOP"')[1][:200]
    assert fl.top_long_cells(out)[1] == 0                                     # 다시 돌려도 그대로


def test_style_table_keeps_long_cell_vertical_align():
    hdr = ws._Header(HDR)
    long_cell = _tc(1, 0, [_p("문단 하나 " * 30), _p("문단 둘 " * 30), _p("문단 셋 " * 30)], 20000, va="TOP")
    t = _tbl([[_tc(0, 0, [_p("구분")]), _tc(0, 1, [_p("내용")])], [long_cell, _tc(1, 1, [_p("값")])]], 2)
    out = ws.style_table(t, hdr, {})
    cells = re.findall(r"<hp:tc\b.*?</hp:tc>", out, re.S)
    assert 'vertAlign="TOP"' in cells[2] and 'vertAlign="CENTER"' in cells[3]


# ── 2. 부호 단계 깊이 고정 ──
def test_fixed_depths_same_marker_same_depth_across_runs():
    # 덩이 1: 1) → 가), 덩이 2: 가) 가 먼저 나와도(처음 나온 차례면 1단계) 문서 전체에서 가장 흔한 깊이로
    runs = [[2, 3, 3, 2, 3, 3], [3, 2, 3], [2, 3, 3]]
    dm = ww.fixed_depths(runs)
    assert dm == {2: 1, 3: 2}
    # 「1)」 아래 「가.」 처럼 편람과 다른 차례는 글쓴이 차례대로
    assert ww.fixed_depths([[2, 1, 1, 2, 1]]) == {2: 1, 1: 2}
    assert ww.marker_depths(["1) 제목", "가) 내용", "설명", "2) 제목", "가) 내용"]) == [1, 2, 2, 1, 2]


def _sizes(data, starts):
    z = zipfile.ZipFile(io.BytesIO(data))
    h = z.read("Contents/header.xml").decode()
    cps = {m.group(1): (int(m.group(2)), "<hh:bold" in m.group(0))
           for m in re.finditer(r'<hh:charPr\b[^>]*\bid="(\d+)"[^>]*\bheight="(\d+)".*?</hh:charPr>', h, re.S)}
    x = "".join(z.read(n).decode() for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n))
    out = []
    for p in re.findall(r"<hp:p\b(?:(?!<hp:p\b).)*?</hp:p>", x, re.S):
        t = "".join(re.findall(r"<hp:t>([^<]*)</hp:t>", p))
        if t.startswith(starts):
            out.append((t[:2], cps[re.search(r'charPrIDRef="(\d+)"', p).group(1)]))
    return out


def test_ladder_same_marker_same_size_and_long_first_level_not_heading():
    clean, _ = fc.validate(DESIGN)
    data = fc.build(clean)
    names = [f["name"] for f in ww.fields(data) if f["name"].startswith("절:")]
    longline = "어르신 대상 봉사활동을 하며 스마트폰 사용법을 차례로 알려 드리고 만족도 조사를 함께 실시하였음"
    a = "\n".join(["1) 운영 개요", f"가) {longline}", f"나) {longline}", "2) 운영 결과", f"가) {longline}"])
    # 둘째 절은 「가)」 가 먼저 나온다 — 처음 나온 차례로 깊이를 정하면 이 절의 「가)」 만 1단계(크게·굵게)가 됐다
    b = "\n".join([f"가) {longline}", "1) 개선 방향", f"가) {longline}", f"1) {longline}"])
    data, _ = ww.set_fields(data, {names[1]: a, names[2]: b})
    out = ll.apply(data)
    got = _sizes(out, ("가)", "나)"))
    short_head = {s for t, s in _sizes(out, ("1) 운영", "2) 운영", "1) 개선"))}     # 양식 절 제목(「1) 교육과정 운영」)은 빼고
    items = {s for t, s in got}
    assert len(items) == 1, got                                                # 같은 단계 부호는 어느 절에서나 한 크기
    assert len(short_head) == 1 and next(iter(short_head))[0] > next(iter(items))[0]
    long_first = [s for t, s in _sizes(out, ("1) 어르신",))]
    assert long_first and not long_first[0][1] and long_first[0][0] == next(iter(items))[0]   # 긴 1단계 줄은 본문 크기, 굵게 아님
    assert ll.apply(out) == out                                                # 고정점


# ── 3. 캡션 번호·정렬 ──
def _cap(t, pp="1"):
    return _p(t.replace("<", "&lt;").replace(">", "&gt;"), pp)


def test_captions_renumbered_in_order_and_alignment_unified():
    secs = {"Contents/section0.xml": "<sec>" + _cap("<표 1> 사업 개요", "2") + _cap("<표 2> 예산", "2")
            + _cap("<표 2> 성과 현황", "2") + _cap("<표> 첨부 목록", "1") + "</sec>"}
    out, hdr, n = ww.tidy_captions(secs, HDR)
    x = out["Contents/section0.xml"]
    assert re.findall(r"&lt;표 ?(\d*)&gt;", x) == ["1", "2", "3", "4"]
    pps = re.findall(r'paraPrIDRef="(\d+)"', x)
    assert len(set(pps)) == 1 and pps[0] == "2"                               # 가장 많은 정렬(가운데)로
    again = ww.tidy_captions(out, hdr)
    assert again[2] == 0


def test_captions_follow_form_when_mostly_unnumbered_and_skip_chapter_numbers():
    secs = {"s0": "<sec>" + _cap("<표> 협력 기관") + _cap("<표> 만족도") + _cap("<표 1> 예산 집행") + "</sec>"}
    out, _, n = ww.tidy_captions({"Contents/section0.xml": secs["s0"]}, HDR)
    assert re.findall(r"&lt;표 ?(\d*)&gt;", out["Contents/section0.xml"]) == ["", "", ""]   # 양식 꼴(번호 없음)
    chap = {"Contents/section0.xml": "<sec>" + _cap("<표 3-1> 가") + _cap("<표 3-1> 나") + "</sec>"}
    out2, _, n2 = ww.tidy_captions(chap, HDR)
    assert n2 == 0                                                             # 장 번호 꼴은 건드리지 않는다


# ── 4·5. 채운 표 다듬기 ──
def test_tidy_tables_numeric_alignment_total_fill_and_widths():
    hdr = ws._Header(HDR)
    rows = [["일자", "내용", "참여 인원", "비고"],
            ["8. 4.", "파이썬", "재학생 40명, 강사 2명, 조교 4명", "40"],
            ["8. 5.", "실습", "재학생 40명, 강사 2명, 조교 4명", "36"],
            ["합계", "", "", "76"]]
    widths = [8000, 25000, 7000, 7000]
    xml = "<sec>" + _grid(rows, widths) + "</sec>"
    out, n = ws.tidy_tables(xml, hdr)
    assert n == 1
    cells = {(int(m.group(2)), int(m.group(1))): m.group(0) for m in re.finditer(
        r'<hp:tc\b(?:(?!</hp:tc>).)*?colAddr="(\d+)" rowAddr="(\d+)".*?</hp:tc>', out, re.S)}
    al = {m.group(1): m.group(2) for m in re.finditer(r'<hh:paraPr id="(\d+)">.*?horizontal="(\w+)"', hdr.xml, re.S)}
    num_al = {al[re.search(r'paraPrIDRef="(\d+)"', cells[(r, 3)]).group(1)] for r in (1, 2, 3)}
    assert num_al == {"CENTER"}                                                # 수 열은 한 정렬로
    total_bids = {re.search(r'borderFillIDRef="(\d+)"', cells[(3, c)]).group(1) for c in range(4)}
    assert all(ws._fill_of(hdr, b) for b in total_bids)                        # 합계 행 음영
    new_w = [int(re.search(r'cellSz width="(\d+)"', cells[(0, c)]).group(1)) for c in range(4)]
    assert sum(new_w) == sum(widths) and new_w[2] > widths[2] and new_w[1] < widths[1]
    assert ws.tidy_tables(out, hdr)[1] == 0                                    # 다시 돌려도 그대로


def test_tidy_tables_leaves_balanced_and_headless_tables():
    hdr = ws._Header(HDR)
    ok = "<sec>" + _grid([["구분", "내용"], ["가", "짧은 글"], ["나", "짧은 글"]], [10000, 20000]) + "</sec>"
    assert ws.tidy_tables(ok, hdr)[1] == 0
    headless = "<sec>" + _grid([["", "값"], ["가", "1"], ["나", "2"]], [10000, 20000]) + "</sec>"
    assert ws.tidy_tables(headless, hdr)[1] == 0


# ── 6. 그림 문단 위 간격·제목 사슬 ──
def test_picture_paragraph_after_table_gets_space_above():
    tbl = '<hp:p id="0" paraPrIDRef="1"><hp:run charPrIDRef="1">' + _grid([["가", "나"], ["1", "2"]], [5000, 5000]) + "</hp:run></hp:p>"
    pic = '<hp:p id="0" paraPrIDRef="2"><hp:run charPrIDRef="1"><hp:pic id="5"/></hp:run></hp:p>'
    out, hdr, n = fl.space_pictures("<sec>" + tbl + pic + "</sec>", HDR)
    assert n == 1
    pp = re.findall(r'<hp:p id="0" paraPrIDRef="(\d+)"', out)[-1]
    assert pp != "2" and re.search(rf'<hh:paraPr id="{pp}".*?<hc:prev value="[1-9]', hdr, re.S)
    assert fl.space_pictures(out, hdr)[2] == 0


def test_heading_chain_skips_many_empty_paragraphs():
    empty = '<hp:p id="0" paraPrIDRef="1"><hp:run charPrIDRef="1"><hp:t/></hp:run></hp:p>'
    tbl = '<hp:p id="0" paraPrIDRef="1"><hp:run charPrIDRef="1">' + _grid([["가", "나"], ["1", "2"]], [5000, 5000]) + "</hp:run></hp:p>"
    xml = "<sec>" + _p("3. 참여 현황") + empty * 3 + tbl + "</sec>"
    assert fl.keep_headings(xml, HDR)[2] == 0
    assert fl.keep_headings("<sec>" + _p("3. 참여 현황") + empty + tbl + "</sec>", HDR)[2] == 2
