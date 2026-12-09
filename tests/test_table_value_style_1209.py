"""12-09 표 값 칸 서식 하나로 — 인적사항 같은 양식 표를 채우면 칸마다 글꼴·크기·정렬이 섞이던 것.

양식의 빈 칸 문단이 저마다 다른 글자 모양(한 열만 11pt 다른 글꼴)을 들고 있었고, 저장 때 손질이 학번(일곱 자리 수)을
금액으로 보고 오른쪽에 붙였다. 저장 때 손질(webhwp_style.tidy_tables)이 값 칸을 열의 다수 정렬·표의 다수 글꼴·크기로 맞추고,
식별 수는 오른쪽 정렬에서 뺀다. 머리 칸·음영 칸·굵은 칸·합계 행은 그대로.
"""
import io
import re
import zipfile

from zzaimy.app import webhwp_style as ws
from zzaimy.app import webhwp_write as ww
from zzaimy.export import house_style as hs
from zzaimy.export import table_kinds as tk


def _cp(i, font, height, bold=False):
    return (f'<hh:charPr id="{i}" height="{height}" textColor="#000000" borderFillIDRef="1">'
            f'<hh:fontRef hangul="{font}" latin="{font}" hanja="{font}" japanese="{font}" other="{font}" symbol="{font}" user="{font}"/>'
            '<hh:ratio hangul="100" latin="100" hanja="100" japanese="100" other="100" symbol="100" user="100"/>'
            '<hh:spacing hangul="0" latin="0" hanja="0" japanese="0" other="0" symbol="0" user="0"/>'
            '<hh:relSz hangul="100" latin="100" hanja="100" japanese="100" other="100" symbol="100" user="100"/>'
            + ("<hh:bold/>" if bold else "") + '<hh:underline type="NONE" shape="SOLID" color="#000000"/></hh:charPr>')


def _pp(i, align):
    return (f'<hh:paraPr id="{i}"><hh:align horizontal="{align}"/><hh:breakSetting keepWithNext="0"/>'
            '<hp:default><hc:prev value="0"/></hp:default></hh:paraPr>')


_BF = ('<hh:borderFill id="{i}" threeD="0"><hh:leftBorder type="SOLID" width="0.12 mm" color="#000000"/>'
       '<hh:rightBorder type="SOLID" width="0.12 mm" color="#000000"/><hh:topBorder type="SOLID" width="0.12 mm" color="#000000"/>'
       '<hh:bottomBorder type="SOLID" width="0.12 mm" color="#000000"/>{fill}</hh:borderFill>')
# 글꼴 0=굴림, 1=한양중고딕 / 글자 1=굴림 10pt, 2=한양중고딕 11pt, 3=한양중고딕 10pt, 4=굴림 10pt 굵게
# 문단 1=가운데, 2=오른쪽, 3=양쪽 / 테두리 1=음영 없음, 2=머리 음영
HDR = ('<hh:head><hh:fontfaces><hh:fontface lang="HANGUL"><hh:font id="0" face="굴림"/><hh:font id="1" face="한양중고딕"/>'
       '</hh:fontface></hh:fontfaces><hh:borderFills itemCnt="2">'
       + _BF.format(i=1, fill="")
       + _BF.format(i=2, fill='<hc:fillBrush><hc:winBrush faceColor="#E5E5E5" hatchColor="#999999" alpha="0"/></hc:fillBrush>')
       + '</hh:borderFills><hh:charProperties itemCnt="4">'
       + _cp(1, 0, 1000) + _cp(2, 1, 1100) + _cp(3, 1, 1000) + _cp(4, 0, 1000, bold=True)
       + '</hh:charProperties><hh:paraProperties itemCnt="3">'
       + _pp(1, "CENTER") + _pp(2, "RIGHT") + _pp(3, "JUSTIFY")
       + "</hh:paraProperties></hh:head>")


def _tc(r, c, text, cp="1", pp="1", bid="1", width=6000):
    run = f'<hp:run charPrIDRef="{cp}"><hp:t>{text}</hp:t></hp:run>' if text else f'<hp:run charPrIDRef="{cp}"/>'
    return (f'<hp:tc name="" borderFillIDRef="{bid}"><hp:subList id="" vertAlign="CENTER">'
            f'<hp:p id="0" paraPrIDRef="{pp}">{run}</hp:p></hp:subList>'
            f'<hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="1"/>'
            f'<hp:cellSz width="{width}" height="2000"/></hp:tc>')


def _tbl(rows):
    return (f'<hp:tbl id="1" pageBreak="CELL" rowCnt="{len(rows)}" colCnt="{len(rows[0])}">'
            + "".join(f"<hp:tr>{''.join(r)}</hp:tr>" for r in rows) + "</hp:tbl>")


def _people_table():
    """인적사항 꼴 — 학년 열은 양식 빈 칸이 한양중고딕 11pt, 업무 열은 한양중고딕 10pt·굴림이 섞이고, 학번은 오른쪽에 붙어 있다."""
    head = [_tc(0, c, t, cp="4", bid="2") for c, t in enumerate(["순번", "학과", "학년", "학번", "성명", "업무", "비고"])]
    people = [("사이버보안과", "2437030", "서원준", "총괄", "3"), ("사이버보안과", "2437040", "형예진", "RAG 구축", "3"),
              ("사이버보안과", "2437037", "카테베", "문서 정리", "1"), ("사이버보안과", "2101087", "은수인", "문서 정리", "1")]
    rows = [head]
    for i, (dept, sid, name, job, job_cp) in enumerate(people, 1):
        rows.append([_tc(i, 0, str(i)), _tc(i, 1, dept), _tc(i, 2, "3", cp="2"), _tc(i, 3, sid, pp="2"),
                     _tc(i, 4, name), _tc(i, 5, job, cp=job_cp), _tc(i, 6, "")])
    return _tbl(rows)


def _cells(xml):
    return {(int(m.group(2)), int(m.group(1))): m.group(0) for m in re.finditer(
        r'<hp:tc\b(?:(?!</hp:tc>).)*?colAddr="(\d+)" rowAddr="(\d+)".*?</hp:tc>', xml, re.S)}


def _look(hdr_xml, cell):
    """칸 → (정렬, 한글 글꼴 id, 크기, 굵게)."""
    pp = re.search(r'paraPrIDRef="(\d+)"', cell).group(1)
    cp = re.search(r'charPrIDRef="(\d+)"', cell).group(1)
    al = re.search(rf'<hh:paraPr id="{pp}">.*?horizontal="(\w+)"', hdr_xml, re.S).group(1)
    body = re.search(rf'<hh:charPr id="{cp}".*?</hh:charPr>', hdr_xml, re.S).group(0)
    return (al, re.search(r'hangul="(\d+)"', body).group(1), re.search(r'height="(\d+)"', body).group(1), "<hh:bold/>" in body)


def test_identifier_numbers_are_not_amounts():
    assert hs.is_identifier(["2437030", "2437040", "2101087"])             # 같은 자릿수 학번 — 머리 없이도
    assert hs.is_identifier(["1", "2", "3"], "순번") and hs.is_identifier(["010-1234-5678"], "연락처")
    assert not hs.is_identifier(["1,200,000", "300,000"], "금액")
    assert not hs.is_identifier(["12000", "15000"])                       # 끝이 00 으로 고른 수 — 금액·수량
    assert not hs.is_identifier(["1200", "35", "480"], "수량")
    assert not hs.is_identifier(["2437030"], "사업비 코드")                # 금액 머리가 앞선다
    assert hs.value_align("2437030", "학번") == "CENTER"
    assert hs.value_align("1200000", "금액") == "RIGHT"
    assert tk.value_type("2437030", "학번") == "number" and tk.value_type("1200000", "금액") == "money"


def test_people_table_values_get_one_look_and_heads_stay():
    hdr = ws._Header(HDR)
    out, n = ws.tidy_tables("<sec>" + _people_table() + "</sec>", hdr)
    assert n == 1
    cells = _cells(out)
    looks = {k: _look(hdr.xml, v) for k, v in cells.items() if re.search(r"<hp:t>", v)}
    body = {k: v for k, v in looks.items() if k[0] >= 1}
    assert {v[1:] for v in body.values()} == {("0", "1000", False)}         # 값 칸은 모두 굴림 10pt
    assert {v[0] for k, v in body.items() if k[1] == 3} == {"CENTER"}       # 학번은 금액이 아니다 — 열의 다른 값처럼 가운데
    assert {v[0] for v in body.values()} == {"CENTER"}
    assert {looks[(0, c)] for c in range(7)} == {("CENTER", "0", "1000", True)}   # 머리 칸은 그대로(굵게)
    assert all(re.search(r'borderFillIDRef="2"', cells[(0, c)]) for c in range(7))
    assert ws.tidy_tables(out, hdr)[1] == 0                                 # 다시 돌려도 그대로


def test_money_column_still_right_and_total_row_bold_kept():
    hdr = ws._Header(HDR)
    rows = [[_tc(0, c, t, cp="4", bid="2") for c, t in enumerate(["항목", "금액", "비고"])],
            [_tc(1, 0, "재료비"), _tc(1, 1, "1,200,000"), _tc(1, 2, "구입")],
            [_tc(2, 0, "인쇄비"), _tc(2, 1, "300,000"), _tc(2, 2, "제본", cp="2")],
            [_tc(3, 0, "회의비"), _tc(3, 1, "150,000"), _tc(3, 2, "다과")],
            [_tc(4, 0, "합계", cp="4"), _tc(4, 1, "1,650,000", cp="4"), _tc(4, 2, "")]]
    out, _ = ws.tidy_tables("<sec>" + _tbl(rows) + "</sec>", hdr)
    cells = _cells(out)
    assert {_look(hdr.xml, cells[(r, 1)])[0] for r in (1, 2, 3, 4)} == {"RIGHT"}   # 더하는 수는 오른쪽
    assert _look(hdr.xml, cells[(2, 2)])[1:3] == ("0", "1000")                   # 섞인 글꼴은 다수로
    assert _look(hdr.xml, cells[(4, 0)])[3] and _look(hdr.xml, cells[(4, 1)])[3]   # 합계 행 굵게는 그대로


def test_column_alignment_follows_majority_and_shaded_label_cells_stay():
    hdr = ws._Header(HDR)
    rows = [[_tc(0, c, t, cp="4", bid="2") for c, t in enumerate(["구분", "내용"])],
            [_tc(1, 0, "가", bid="2", cp="2"), _tc(1, 1, "첫째 내용을 적은 칸", pp="3")],
            [_tc(2, 0, "나", bid="2", cp="2"), _tc(2, 1, "둘째 내용을 적은 칸", pp="3")],
            [_tc(3, 0, "다", bid="2", cp="2"), _tc(3, 1, "셋째 내용을 적은 칸", pp="1")],
            [_tc(4, 0, "라", bid="2", cp="2"), _tc(4, 1, "넷째 내용을 적은 칸", pp="3")]]
    out, _ = ws.tidy_tables("<sec>" + _tbl(rows) + "</sec>", hdr)
    cells = _cells(out)
    assert {_look(hdr.xml, cells[(r, 1)])[0] for r in range(1, 5)} == {"JUSTIFY"}  # 열의 다수(양쪽)로
    assert {_look(hdr.xml, cells[(r, 0)])[1:3] for r in range(1, 5)} == {("1", "1100")}   # 음영 라벨 칸은 그대로


def test_save_pass_on_hwpx_fixes_people_table():
    sec = ('<hs:sec xmlns:hs="s" xmlns:hp="p"><hp:p id="0" paraPrIDRef="3"><hp:run charPrIDRef="1">'
           + _people_table() + "</hp:run></hp:p></hs:sec>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/header.xml", HDR)
        z.writestr("Contents/section0.xml", sec)
    out, n = ww.split_tables(buf.getvalue())
    assert n >= 1
    z = zipfile.ZipFile(io.BytesIO(out))
    hdr_xml, x = z.read("Contents/header.xml").decode(), z.read("Contents/section0.xml").decode()
    cells = _cells(x)
    body = {_look(hdr_xml, v) for k, v in cells.items() if k[0] >= 1 and "<hp:t>" in v}
    assert body == {("CENTER", "0", "1000", False)}
