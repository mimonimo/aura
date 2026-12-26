"""합친 칸이 많은 신청서 표 — 머리 칸 지키기·값 밀림 막기·남은 □ 체크 칸 알림(12-07 캡스톤 결과보고서 대화 947).

실물 꼴만 본뜬 합성 표다(18행×9열 표지 표의 앞 13행). 작업본처럼 칸마다 「문단:N」 누름틀을 씌우고 머리 칸에 바탕색을 둔다."""
from __future__ import annotations

import pytest

from zzaimy.app import webhwp_edit_ops as eo
from zzaimy.app import webhwp_fields as wf
from zzaimy.app import webhwp_templates as wt

E = [""] * 9
VALS = [["전두용", "조교수", "2437030", "서원준"], ["", "", "2437040", "형예진"], ["", "", "2437037", "짜투바카테베"],
        ["", "", "2101087", "은수인"], ["권순혁", "오케스트로/수석", "", ""]]


def _build(workpiece: bool = True) -> tuple[bytes, int]:
    rows = [["과 제 명", "", "", "", "", "", "작품수/학생수", "", "0 개 / 0 명"],
            ["구 분", "□ 일반 (00계열)", "", "□ 교과목 (교과목명)", "", "", "", "", ""],
            ["운영기간", "2026. 00. 00 ~ 2026. 00. 00", *E[:7]],
            ["목적", *E[:8]], ["달성효과", *E[:8]],
            ["참여구성원", "지도교수", "직위(급)", "", "참여학생", "", "", "", ""],
            ["", "", "", "", "학 번", "", "", "성 명", ""],
            list(E), list(E), list(E), list(E),
            ["", "산업체인사", "산업체명/직위(급)", "", "", "", "", "", ""],
            list(E)]
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"values": rows, "at": {"after_text": "변경 사유"}})
    no = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("과 제 명")][0]["no"]
    merges = [[1, 2, 1, 6], [1, 7, 1, 8], [2, 2, 2, 3], [2, 4, 2, 9]] + [[r, 2, r, 9] for r in (3, 4, 5)] + [
        [6, 1, 13, 1], [6, 2, 7, 2], [6, 3, 7, 4], [6, 5, 6, 9], [7, 5, 7, 7], [7, 8, 7, 9]]
    for r in (8, 10):
        merges += [[r, 2, r + 1, 2], [r, 3, r + 1, 4], [r, 5, r, 7], [r, 8, r, 9], [r + 1, 5, r + 1, 7], [r + 1, 8, r + 1, 9]]
    for r in (12, 13):
        merges += [[r, 3, r, 4], [r, 5, r, 7], [r, 8, r, 9]]
    for m in merges:
        d, _ = eo.table_edit(d, {"table": no, "op": "merge", "cells": m})
    if workpiece:
        # 머리 칸(첫 열 라벨, 참여구성원 머리 두 행, 산업체 머리 행, 작품수/학생수 라벨)에 바탕색 — 서식에서 흔한 꼴
        for cells in ([1, 1, 13, 1], [6, 2, 7, 9], [12, 2, 12, 4], [1, 7, 1, 8]):
            d, _ = eo.table_edit(d, {"table": no, "op": "shade", "cells": cells, "fill": "#D6D6D6"})
        d, n = wf.wrap_rest(d)                              # 작업본처럼 문단마다 「문단:N」 누름틀
        assert n > 0
    return d, no


def _grid(d: bytes, no: int) -> eo._Table:
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["no"] == no][0]
    return eo._Table(eo._table_xml(eo._Doc(d), t))


def _row(tb, r):
    return [eo._cell_text(tb, r - 1, c) for c in range(tb.nc)]


def test_head_row_inside_member_block_keeps_label_and_value_goes_below():
    d, no = _build()
    d2, msg = eo.table_edit(d, {"table": no, "op": "set_cells", "start": [8, 2], "values": VALS})
    tb = _grid(d2, no)
    assert _row(tb, 12)[1:3] == ["산업체인사", "산업체명/직위(급)"]          # 머리 글은 그대로
    assert _row(tb, 13)[1:3] == ["권순혁", "오케스트로/수석"] and "서식 머리 칸" in msg
    assert _row(tb, 8)[1:3] == ["전두용", "조교수"] and _row(tb, 8)[4] == "2437030" and _row(tb, 8)[7] == "서원준"
    assert _row(tb, 10)[2] == "" and _row(tb, 10)[4] == "2437037" and _row(tb, 10)[7] == "짜투바카테베"
    assert _row(tb, 11)[4] == "2101087" and _row(tb, 11)[7] == "은수인"


def test_value_on_covered_spot_does_not_slide_into_merged_neighbour(monkeypatch):
    # 보이는 칸 맞추기가 듣지 않는 꼴(값 수가 칸 수와 다름)로 와도 학번이 옆 직위(급) 합친 칸에 들어가지 않는다
    d, no = _build()
    monkeypatch.setattr(eo, "_fit_visible_cells", lambda tb, r0, c0, values: (values, ""))
    d2, msg = eo.table_edit(d, {"table": no, "op": "set_cells", "start": [8, 2], "values": VALS[:4]})
    tb = _grid(d2, no)
    assert _row(tb, 10)[2] == "" and "2437037" not in _row(tb, 10)[2]
    assert "넣지 않은 값 「2437037」" in msg and "밀려 온" in msg


def test_rewriting_old_value_in_workpiece_cell_still_allowed():
    # 문단 누름틀이 든 바탕색 없는 칸의 옛 값을 고쳐 쓰는 것은 라벨 덮기로 막지 않는다
    d, no = _build()
    d, _ = eo.table_edit(d, {"table": no, "op": "set_cells", "start": [8, 2], "values": VALS})
    d2, _ = eo.table_edit(d, {"table": no, "op": "set_cells", "start": [8, 3], "values": [["부교수"]]})
    assert _row(_grid(d2, no), 8)[2] == "부교수"


def test_plain_form_without_shading_refuses_label_overwrite():
    d, no = _build(workpiece=False)
    with pytest.raises(eo.EditError, match="서식 라벨"):
        eo.table_edit(d, {"table": no, "op": "set_cells", "start": [12, 2], "values": [["권순혁", "오케스트로/수석"]]})


def test_unchecked_boxes_and_zero_placeholders_are_reported_and_replace_checks_them():
    d, no = _build()
    d2, msg = eo.table_edit(d, {"table": no, "op": "set_cells", "start": [8, 2], "values": VALS})
    assert "□ 체크 칸을 하나도 고르지 않았다" in msg and "「0 개 / 0 명」" in msg and "hwp_replace" in msg
    left = eo.form_leftovers(d2)
    assert any("체크 칸" in x for x in left) and any("0 개 / 0 명" in x for x in left)
    # 길이 있다: hwp_replace 로 □ → ■, 괄호 자리표시도 함께
    d3, _ = eo.replace_text(d2, {"find": "□ 교과목 (교과목명)", "replace": "■ 교과목 (캡스톤디자인(1))"})
    d3, _ = eo.replace_text(d3, {"find": "0 개 / 0 명", "replace": "1 개 / 4 명"})
    left3 = eo.form_leftovers(d3)
    assert not any("체크 칸" in x or "0 개" in x for x in left3), left3
    # 고른 항목의 괄호 자리표시가 그대로면 알린다
    d4, _ = eo.replace_text(d2, {"find": "□ 교과목 (교과목명)", "replace": "■ 교과목 (교과목명)"})
    assert any("괄호 자리표시" in x for x in eo.form_leftovers(d4))


def test_bullet_square_is_not_a_checkbox():
    xml = ('<hp:tbl rowCnt="1" colCnt="1"><hp:tr><hp:tc><hp:subList><hp:p><hp:run><hp:t>□ 추진 배경 및 필요성에 대한 긴 설명 문단이 이어진다 그리고 더 길게</hp:t>'
           '</hp:run></hp:p></hp:subList><hp:cellAddr colAddr="0" rowAddr="0"/><hp:cellSpan colSpan="1" rowSpan="1"/>'
           '<hp:cellSz width="100" height="100"/></hp:tc></hp:tr></hp:tbl>')
    assert eo.table_leftovers(eo._Table(xml)) == []


def test_single_value_onto_shaded_head_cell_is_refused():
    d, no = _build()
    with pytest.raises(eo.EditError, match="바탕색 서식 머리 칸"):
        eo.table_edit(d, {"table": no, "op": "set_cells", "start": [12, 2], "values": [["권순혁"]]})
    d2, _ = eo.table_edit(d, {"table": no, "op": "set_cells", "start": [13, 2], "values": [["권순혁"]]})
    assert _row(_grid(d2, no), 13)[1] == "권순혁"



def test_last_column_shaded_head_cell_is_refused():
    """행 끝 머리 칸 「모수」 는 오른쪽 칸이 없어 지나갔다 — 아래가 값 행이면 막는다(12-26 v4 1226 요청 16)."""
    rows = [["2026학년도 정원 현황", "", "", ""], ["입학정원", "모집인원", "미충원 인원", "모수"], ["명", "명", "명", "명"]]
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"values": rows, "at": {"after_text": "변경 사유"}})
    no = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("2026학년도")][0]["no"]
    d, _ = eo.table_edit(d, {"table": no, "op": "merge", "cells": [1, 1, 1, 4]})
    d, _ = eo.table_edit(d, {"table": no, "op": "shade", "cells": [2, 1, 2, 4], "fill": "#D6D6D6"})
    with pytest.raises(eo.EditError, match="바탕색 서식 머리 칸"):
        eo.table_edit(d, {"table": no, "op": "set_cells", "start": [2, 4], "values": [["2,161명"]]})
    d2, _ = eo.table_edit(d, {"table": no, "op": "set_cells", "start": [3, 4], "values": [["2,161명"]]})
    assert _row(_grid(d2, no), 2)[3] == "모수" and _row(_grid(d2, no), 3)[3] == "2,161명"
