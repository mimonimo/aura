"""합친 칸이 있는 행은 값을 보이는 칸 차례로(12-07 캡스톤 표지 참여구성원)."""
from zzaimy.app import webhwp_edit_ops as eo


def _cell(r, c, rs, cs, t=""):
    return (f'<hp:tc><hp:subList><hp:p><hp:run><hp:t>{t}</hp:t></hp:run></hp:p></hp:subList>'
            f'<hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/><hp:cellSz width="100" height="100"/></hp:tc>')


def test_values_go_to_visible_cells():
    # 0행: 구분(0) | 지도교수(1) | 직위(2-3 합침) | 학번(4) | 성명(5-6 합침)  → 보이는 칸 5개, 격자 7열
    xml = ('<hp:tbl rowCnt="2" colCnt="7"><hp:tr>' + _cell(0, 0, 2, 1, "참여") + _cell(0, 1, 2, 1) + _cell(0, 2, 2, 2) + _cell(0, 4, 1, 1) + _cell(0, 5, 1, 2)
           + '</hp:tr><hp:tr>' + _cell(1, 4, 1, 1) + _cell(1, 5, 1, 2) + '</hp:tr></hp:tbl>')
    tb = eo._Table(xml)
    vals, note = eo._fit_visible_cells(tb, 0, 1, [["전두용", "조교수", "2437030", "서원준"], ["", "", "2437040", "형예진"]])
    assert vals[0] == ["전두용", "조교수", None, "2437030", "서원준", None]
    assert vals[1] == [None, None, None, "2437040", "형예진", None] and "보이는 칸" in note


def test_grid_aligned_rows_untouched_and_trailing_blanks_trimmed():
    xml = '<hp:tbl rowCnt="1" colCnt="3"><hp:tr>' + _cell(0, 0, 1, 1) + _cell(0, 1, 1, 1) + _cell(0, 2, 1, 1) + '</hp:tr></hp:tbl>'
    tb = eo._Table(xml)
    vals, note = eo._fit_visible_cells(tb, 0, 0, [["a", "b", "c", "", ""]])
    assert vals == [["a", "b", "c"]] and note == ""
