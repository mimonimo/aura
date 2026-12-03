"""긴 글 칸을 문단마다 행으로 — 기안기는 한 쪽에 들어가는 행을 쪼개지 않아 1쪽 칸이 비고 2쪽에만 글이 들어갔다(12-02 zzdev 보고서)."""
import re

from zzaimy.app import webhwp_flow as fl

HDR = ('<hh:borderFills itemCnt="1"><hh:borderFill id="1" threeD="0"><hh:leftBorder type="SOLID" width="0.6 mm" color="#000000"/>'
       '<hh:rightBorder type="SOLID" width="0.6 mm" color="#000000"/><hh:topBorder type="SOLID" width="0.6 mm" color="#000000"/>'
       '<hh:bottomBorder type="SOLID" width="0.6 mm" color="#000000"/></hh:borderFill></hh:borderFills>')


def _p(t):
    return f'<hp:p id="0" paraPrIDRef="1"><hp:run charPrIDRef="1"><hp:t>{t}</hp:t></hp:run></hp:p>'


def _tc(row, paras, cols=2, bid="1"):
    return (f'<hp:tc name="" borderFillIDRef="{bid}"><hp:subList id="" vertAlign="CENTER">{"".join(paras)}</hp:subList>'
            f'<hp:cellAddr colAddr="0" rowAddr="{row}"/><hp:cellSpan colSpan="{cols}" rowSpan="1"/><hp:cellSz width="100" height="52305"/></hp:tc>')


def _table(rows):
    return f'<hp:tbl id="1" pageBreak="TABLE" rowCnt="{len(rows)}" colCnt="2">' + "".join(f"<hp:tr>{r}</hp:tr>" for r in rows) + "</hp:tbl>"


HEAD = ('<hp:tc name="" borderFillIDRef="1"><hp:subList id="">' + _p("이름") + '</hp:subList><hp:cellAddr colAddr="0" rowAddr="0"/>'
        '<hp:cellSpan colSpan="1" rowSpan="1"/><hp:cellSz width="50" height="2000"/></hp:tc>'
        '<hp:tc name="" borderFillIDRef="1"><hp:subList id="">' + _p("홍길동") + '</hp:subList><hp:cellAddr colAddr="1" rowAddr="0"/>'
        '<hp:cellSpan colSpan="1" rowSpan="1"/><hp:cellSz width="50" height="2000"/></hp:tc>')
BODY = [f"{k}번째 문단 " + "가나다라마바사 아자차카타파하 " * 12 for k in range(1, 5)]


def test_long_full_width_cell_becomes_rows_without_inner_lines():
    xml = "<sec>" + _table([HEAD, _tc(1, [_p(t) for t in BODY])]) + "</sec>"
    out, hdr, n = fl.flow_xml(xml, HDR)
    assert n == 1 and 'rowCnt="5"' in out
    rows = re.findall(r"<hp:tr>.*?</hp:tr>", out, re.S)
    assert [re.search(r'rowAddr="(\d+)"', r).group(1) for r in rows] == ["0", "1", "2", "3", "4"]
    assert all(BODY[k][:6] in rows[k + 1] for k in range(4))
    b = _Borders(hdr)
    first, mid, last = (re.search(r'borderFillIDRef="(\d+)"', rows[k]).group(1) for k in (1, 2, 4))
    assert b.none_side(first) == (False, True) and b.none_side(mid) == (True, True) and b.none_side(last) == (True, False)
    assert fl.flow_xml(out, hdr)[2] == 0                                    # 다시 돌려도 그대로


def test_rewritten_head_drops_duplicate_rows_but_keeps_other_text():
    xml = "<sec>" + _table([HEAD, _tc(1, [_p(t) for t in BODY])]) + "</sec>"
    out, hdr, _ = fl.flow_xml(xml, HDR)
    rows = re.findall(r"<hp:tr>.*?</hp:tr>", out, re.S)
    # 에이전트가 머리 칸에 본문을 통째로 다시 썼다(고친 글) — 이어진 행의 옛 글이 겹쳐 남지 않아야 한다
    new_body = [t.replace("가나다라", "가 나다라", 3) for t in BODY]        # 띄어쓰기만 고친 같은 문단
    head_row = re.sub(r"<hp:subList id=\"\"[^>]*>.*</hp:subList>", lambda m: m.group(0)[:m.group(0).find(">") + 1] + "".join(_p(t) for t in new_body) + "</hp:subList>", rows[1], flags=re.S)
    redo = out.replace(rows[1], head_row)
    out2, _, n2 = fl.flow_xml(redo, hdr)
    assert n2 == 1 and out2.count("1번째 문단") == 1 and 'rowCnt="5"' in out2
    # 머리 칸에 없는 다른 글이 이어진 행에 있으면 잃지 않게 뒤에 붙는다
    same = out.replace(rows[1], re.sub(r"<hp:subList id=\"\"[^>]*>.*</hp:subList>", lambda m: m.group(0)[:m.group(0).find(">") + 1] + "".join(_p(t) for t in BODY) + "</hp:subList>", rows[1], flags=re.S))
    out3, _, n3 = fl.flow_xml(same, hdr)
    assert n3 == 1 and out3.count("2번째 문단") == 1 and 'rowCnt="5"' in out3


def test_short_cell_and_multi_cell_rows_untouched():
    xml = "<sec>" + _table([HEAD, _tc(1, [_p("짧은 글"), _p("둘째")])]) + "</sec>"
    assert fl.flow_xml(xml, HDR)[2] == 0


_Borders = fl._Borders


def test_unrelated_text_in_continuation_row_is_kept():
    xml = "<sec>" + _table([HEAD, _tc(1, [_p(t) for t in BODY])]) + "</sec>"
    out, hdr, _ = fl.flow_xml(xml, HDR)
    rows = re.findall(r"<hp:tr>.*?</hp:tr>", out, re.S)
    out = out.replace("4번째 문단", "사람이 덧붙인 전혀 다른 마무리 글 4번째", 1)
    head = re.sub(r"<hp:subList id=\"\"[^>]*>.*</hp:subList>", lambda m: m.group(0)[:m.group(0).find(">") + 1] + "".join(_p(t) for t in BODY[:3]) + _p("새로 쓴 맺음말 " + "하하하 " * 30) + "</hp:subList>", rows[1], flags=re.S)
    out2, _, n = fl.flow_xml(out.replace(rows[1], head), hdr)
    assert n == 1 and "사람이 덧붙인" in out2 and out2.count("1번째 문단") == 1


def test_cell_holding_section_field_is_not_split():
    body = [_p(t) for t in BODY]
    body[0] = body[0].replace('<hp:run charPrIDRef="1">', '<hp:run charPrIDRef="1"><hp:ctrl><hp:fieldBegin id="7" type="CLICK_HERE" name="절:1. 추진 배경"></hp:fieldBegin></hp:ctrl>', 1)
    xml = "<sec>" + _table([HEAD, _tc(1, body)]) + "</sec>"
    assert fl.flow_xml(xml, HDR)[2] == 0


def test_prose_rows_get_first_line_indent_but_lists_do_not():
    hdr = HDR + ('<hh:paraProperties itemCnt="1"><hh:paraPr id="1"><hh:align horizontal="JUSTIFY"/><hp:default>'
                 '<hh:margin><hc:intent value="0"/><hc:left value="0"/><hc:prev value="0"/><hc:next value="0"/></hh:margin>'
                 '</hp:default></hh:paraPr></hh:paraProperties>')
    body = [_p(BODY[0] * 2), _p("□ 목록 문단 " + "가나다 " * 60), _p(BODY[2] * 2)]
    out, hdr2, n = fl.flow_xml("<sec>" + _table([HEAD, _tc(1, body)]) + "</sec>", hdr)
    rows = re.findall(r"<hp:tr>.*?</hp:tr>", out, re.S)
    pp = [re.search(r'<hp:p\b[^>]*paraPrIDRef="(\d+)"', rows[k]).group(1) for k in (1, 2, 3)]
    assert n == 1 and pp[0] != "1" and pp[1] == "1" and pp[2] == pp[0]
    new = re.search(rf'<hh:paraPr id="{pp[0]}".*?</hh:paraPr>', hdr2, re.S).group(0)
    assert '<hc:intent value="2000"' in new and '<hc:next value="800"' in new
    assert 'hasMargin="1"' in rows[1] and 'left="850"' in rows[1]


def test_unflow_merges_rows_back_into_one_cell():
    xml = "<sec>" + _table([HEAD, _tc(1, [_p(t) for t in BODY])]) + "</sec>"
    out, hdr, _ = fl.flow_xml(xml, HDR)
    back, n = fl.unflow_xml(out, hdr)
    assert n == 1 and 'rowCnt="2"' in back
    rows = re.findall(r"<hp:tr>.*?</hp:tr>", back, re.S)
    assert all(t[:6] in rows[1] for t in BODY) and re.search(r'borderFillIDRef="1"', rows[1])   # 원래 테두리로
    again, _, k = fl.flow_xml(back, hdr)
    assert k == 1 and again.count("1번째 문단") == 1


def test_reflow_from_a_split_row_style_restores_outer_lines():
    # 다시 나눌 때 바탕 모양이 이미 아랫줄 없는 행 모양이어도 마지막 행 아랫줄·첫 행 윗줄은 상자 옆줄로 다시 긋는다(12-02)
    xml = "<sec>" + _table([HEAD, _tc(1, [_p(t) for t in BODY])]) + "</sec>"
    out, hdr, _ = fl.flow_xml(xml, HDR)
    mid = re.search(r'borderFillIDRef="(\d+)"', re.findall(r"<hp:tr>.*?</hp:tr>", out, re.S)[2]).group(1)
    xml2 = "<sec>" + _table([HEAD, _tc(1, [_p(t) for t in BODY], bid=mid)]) + "</sec>"
    out2, hdr2, n = fl.flow_xml(xml2, hdr)
    rows = re.findall(r"<hp:tr>.*?</hp:tr>", out2, re.S)
    b = fl._Borders(hdr2)
    assert n == 1 and b.none_side(re.search(r'borderFillIDRef="(\d+)"', rows[-1]).group(1)) == (True, False)
    assert b.none_side(re.search(r'borderFillIDRef="(\d+)"', rows[1]).group(1)) == (False, True)


def test_heading_and_empty_field_paragraph_keep_with_table():
    # 「3. 참여 현황」 제목만 쪽 끝에 남고 표가 다음 쪽으로 — 제목과 표 사이 빈 절 필드 문단의 「다음 문단과 함께」 가 꺼져 사슬이 끊겼다(12-03 시나리오 D)
    hdr = HDR + ('<hh:paraProperties itemCnt="1"><hh:paraPr id="1"><hh:align horizontal="JUSTIFY"/>'
                 '<hh:breakSetting keepWithNext="0" keepLines="0"/></hh:paraPr></hh:paraProperties>')
    xml = ("<sec>" + _p("3. 참여 현황") + '<hp:p id="0" paraPrIDRef="1"><hp:run charPrIDRef="1"><hp:t/></hp:run></hp:p>'
           + '<hp:p id="0" paraPrIDRef="1"><hp:run charPrIDRef="1">' + _table([HEAD]) + "</hp:run></hp:p>" + _p("본문 문장이 길게 이어진다") + "</sec>")
    out, hdr2, n = fl.keep_headings(xml, hdr)
    assert n == 2
    ids = re.findall(r'<hp:p id="0" paraPrIDRef="(\d+)"', out)
    keep = {m.group(1) for m in re.finditer(r'<hh:paraPr id="(\d+)".*?</hh:paraPr>', hdr2, re.S) if 'keepWithNext="1"' in m.group(0)}
    assert ids[0] in keep and ids[1] in keep and ids[-1] == "1"
    assert fl.keep_headings(out, hdr2)[2] == 0


def test_empty_field_only_paragraphs_do_not_become_rows():
    # 글 없이 빈 누름틀만 든 문단(「문단:14」)이 다 빈 행으로 남았다(12-04 G 39차) — 빈 문단은 행으로 만들지 않는다
    empty = ('<hp:p id="0" paraPrIDRef="1"><hp:run charPrIDRef="1"><hp:ctrl><hp:fieldBegin id="9" type="CLICK_HERE" name="문단:14">'
             '<hp:parameters cnt="1"><hp:stringParam name="Direction">x</hp:stringParam></hp:parameters></hp:fieldBegin></hp:ctrl>'
             '<hp:ctrl><hp:fieldEnd beginIDRef="9"/></hp:ctrl><hp:t/></hp:run></hp:p>')
    xml = "<sec>" + _table([HEAD, _tc(1, [_p(BODY[0]), empty, _p(BODY[1]), empty, _p(BODY[2]), _p(BODY[3])])]) + "</sec>"
    out, _, n = fl.flow_xml(xml, HDR)
    assert n == 1 and 'rowCnt="5"' in out                  # 머리 행 + 글 문단 넷
