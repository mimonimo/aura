"""새 표의 앞 라벨 열에서 되풀이된 묶음 이름을 세로로 합친다 — 사람이 쓴 계획서처럼(12-27 실사용: 「경쟁력」·「기존 재정사업」 이 줄마다 되풀이).
합친 뒤에도 표 보기 번호·set_cells 가 칸을 맞게 짚는지, 합친 표의 XML(행·열 수, 덮인 칸 빠짐)이 어긋나지 않는지 본다."""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile

import pytest

from zzaimy.app import webhwp_edit_ops as eo
from zzaimy.app import webhwp_templates as wt
from zzaimy.ingest import hwpx_fill as hf

EVAL = [["평가영역", "평가항목", "배점"],
        ["경쟁력", "교육 여건", "10"],
        ["경쟁력", "교육 성과", "20"],
        ["경쟁력", "교육 성과", "5"],
        ["지속가능성", "재정 계획", "15"],
        ["합계", "", "50"]]


def _spans(tbl_xml: str) -> list[tuple[int, int, int, int]]:
    """(행, 열, 행 합침, 열 합침) — 칸 차례대로."""
    return [(int(r), int(c), int(rs), int(cs)) for c, r, cs, rs in
            re.findall(r'<hp:cellAddr colAddr="(\d+)" rowAddr="(\d+)"/><hp:cellSpan colSpan="(\d+)" rowSpan="(\d+)"/>', tbl_xml)]


def _grid_ok(tbl_xml: str) -> None:
    """rowCnt·colCnt 격자를 칸들이 겹치지 않고 빈틈없이 덮는다. 행마다 그 행에서 시작하는 칸만 든다."""
    nr = int(re.search(r'rowCnt="(\d+)"', tbl_xml).group(1))
    nc = int(re.search(r'colCnt="(\d+)"', tbl_xml).group(1))
    seen: set = set()
    trs = re.findall(r"<hp:tr>(.*?)</hp:tr>", tbl_xml, re.S)
    assert len(trs) == nr
    for i, tr in enumerate(trs):
        for r, c, rs, cs in _spans(tr):
            assert r == i
            for a in range(r, r + rs):
                for b in range(c, c + cs):
                    assert (a, b) not in seen and a < nr and b < nc
                    seen.add((a, b))
    assert len(seen) == nr * nc


def test_label_dittos_first_and_second_column():
    rep = hf.label_dittos(EVAL)
    assert rep == {(2, 0), (3, 0), (3, 1)}                  # 1열 경쟁력 셋, 2열은 같은 묶음 안 「교육 성과」 둘
    # 2열은 1열 묶음을 넘지 않는다
    rows = [["구분", "항목", "값"], ["가 영역", "공통", "1"], ["나 영역", "공통", "2"]]
    assert hf.label_dittos(rows) == set()


def test_no_merge_for_numbers_empty_values_or_head():
    assert hf.label_dittos([["연도", "금액"], ["2025", "1,000"], ["2025", "2,000"]]) == set()          # 수는 합치지 않는다
    assert hf.label_dittos([["구분", "비고"], ["", "가"], ["", "나"]]) == set()                         # 빈칸
    assert hf.label_dittos([["구분", "결과"], ["가", "완료"], ["나", "완료"]]) == set()                  # 마지막 열(값 열)
    assert hf.label_dittos([["구분", "구분", "값"], ["가", "나", "1"]]) == set()                         # 머리줄
    # 값 열(수 열)이 첫 열이면 그 뒤 열도 보지 않는다
    assert hf.label_dittos([["순번", "분야", "값"], ["1", "공통", "가"], ["2", "공통", "나"]]) == set()
    # 합계 줄은 묶음에 넣지 않는다
    assert (5, 0) not in hf.label_dittos(EVAL + [["합계", "", "1"]])


def test_table_xml_merges_and_grid_is_consistent():
    x = hf.table_xml(EVAL, "0", "0", 40000, "1", "", 7)
    ET.fromstring(f'<root xmlns:hp="urn:hp">{x}</root>')
    _grid_ok(x)
    sp = {(r, c): (rs, cs) for r, c, rs, cs in _spans(x)}
    assert sp[(1, 0)] == (3, 1) and sp[(2, 1)] == (2, 1)
    assert (2, 0) not in sp and (3, 0) not in sp and (3, 1) not in sp
    assert x.count(">경쟁력<") == 1 and "〃" not in x


def _insert(values, base: bytes | None = None):
    base = base if base is not None else wt.build(wt.GRANT["budget_change"])
    d, msg = eo.table_insert(base, {"at": {"field": "1. 변경 사유"}, "values": values})
    assert eo.check_bytes(d) == []
    return d, int(re.search(r"표(\d+)", msg).group(1))


def _table(d: bytes, no: int) -> str:
    t = eo.list_tables(eo._Doc(d))[no - 1]
    return eo._table_xml(eo._Doc(d), t)


def test_inserted_hwpx_is_wellformed_and_merged():
    d, no = _insert(EVAL)
    z = zipfile.ZipFile(io.BytesIO(d))
    for name in z.namelist():
        if name.endswith(".xml"):
            ET.fromstring(z.read(name))                    # 모든 XML 이 바르다
    x = _table(d, no)
    _grid_ok(x)
    assert x.count(">경쟁력<") == 1


def test_view_numbers_columns_and_marks_covered_rows():
    d, no = _insert(EVAL)
    v = eo.table_view(d, {"table": no})
    assert "세로로 합친 칸이 있어 칸 앞에 열 번호" in v
    assert "2행: 1열 경쟁력[합침 3×1] | 2열 교육 여건 | 3열 10" in v
    assert "3행: 1열 ↑ | 2열 교육 성과[합침 2×1] | 3열 20" in v
    assert "4행: 1열 ↑ | 2열 ↑ | 3열 5" in v


def test_set_cells_in_merged_row_hits_right_column():
    d, no = _insert(EVAL)
    d2, msg = eo.table_edit(d, {"table": no, "op": "set_cells", "start": [4, 3], "values": [["7"]]})
    assert eo.check_bytes(d2) == []
    v = eo.table_view(d2, {"table": no})
    assert "4행: 1열 ↑ | 2열 ↑ | 3열 7" in v and "2행: 1열 경쟁력[합침 3×1]" in v
    _grid_ok(_table(d2, no))
    # 한 행 전체를 1열부터 넣어도(덮인 자리에 같은 묶음 이름) 값 열이 밀리지 않는다
    d3, _ = eo.table_edit(d2, {"table": no, "op": "set_cells", "start": [3, 1], "values": [["경쟁력", "교육 성과", "25"]]})
    v3 = eo.table_view(d3, {"table": no})
    assert "3행: 1열 ↑ | 2열 교육 성과[합침 2×1] | 3열 25" in v3 and "1열 경쟁력[합침 3×1]" in v3
    _grid_ok(_table(d3, no))


def test_set_cells_other_label_on_covered_row_does_not_rename_group():
    d, no = _insert(EVAL)
    d2, msg = eo.table_edit(d, {"table": no, "op": "set_cells", "start": [4, 1], "values": [["품질", "만족도", "5"]]})
    v = eo.table_view(d2, {"table": no})
    assert "1열 경쟁력[합침 3×1]" in v and "품질" not in v      # 묶음 이름을 덮지 않는다
    assert "넣지 않은 값 「품질」" in msg and "split" in msg
    # 알려 준 대로 split 으로 풀면 그 행에 따로 이름을 넣을 수 있다
    d3, _ = eo.table_edit(d2, {"table": no, "op": "split", "cells": [2, 1]})
    d4, _ = eo.table_edit(d3, {"table": no, "op": "set_cells", "start": [4, 1], "values": [["품질"]]})
    v4 = eo.table_view(d4, {"table": no})
    assert "4행: " in v4 and "품질" in v4.split("4행: ")[1].split("\n")[0]
    _grid_ok(_table(d4, no))


def test_existing_form_table_is_not_regrouped_by_insert():
    """양식에 있던 표는 새 표 만들기가 건드리지 않는다 — 넣기 전후로 그 표 XML 이 같다."""
    base = wt.build(wt.GRANT["budget_change"])
    before = [eo._table_xml(eo._Doc(base), t) for t in eo.list_tables(eo._Doc(base))]
    d, no = _insert(EVAL, base)
    after = [eo._table_xml(eo._Doc(d), t) for t in eo.list_tables(eo._Doc(d))]
    assert all(x in after for x in before) and len(after) == len(before) + 1


@pytest.mark.parametrize("rows", [
    [["구분", "사업명", "예산(천원)"], ["기존 재정사업", "가 사업", "1,000"], ["기존 재정사업", "나 사업", "2,000"], ["신규", "다 사업", "300"]],
])
def test_markdown_style_rows_programme_table(rows):
    x = hf.table_xml(rows, "0", "0", 40000, "1", "", 9)
    _grid_ok(x)
    assert x.count(">기존 재정사업<") == 1


def test_markdown_table_via_hwp_write_merges_labels():
    """hwp_write 마크다운 표(절 본문 쓰기)도 같은 길(table_xml)로 합친다 — 합친 뒤 표 보기·set_cells 도 맞다."""
    from zzaimy.app import webhwp_write as ww
    form = wt.build(wt.GRANT["budget_change"])
    md = "\n".join(["| 평가영역 | 평가항목 | 배점 |", "|---|---|---|"] + [f"| {a} | {b} | {c} |" for a, b, c in EVAL[1:]])
    data, _ = ww.write_section(form, "절:1. 변경 사유", ww.parse_body(md))
    assert eo.check_bytes(data) == []
    no = next(t["no"] for t in eo.list_tables(eo._Doc(data)) if t["head"].startswith("평가영역"))
    x = _table(data, no)
    _grid_ok(x)
    assert x.count(">경쟁력<") == 1
    d2, _ = eo.table_edit(data, {"table": no, "op": "set_cells", "start": [3, 3], "values": [["30"]]})
    assert "3행: 1열 ↑ | 2열 교육 성과[합침 2×1] | 3열 30" in eo.table_view(d2, {"table": no})


def test_review_rows_fill_vertically_merged_label():
    """다시 읽기의 표 읽기가 세로 합친 칸 아래 행을 왼쪽으로 밀지 않는다 — 덮인 자리에 묶음 이름, 수 칸이면 빈칸(12-27)."""
    from zzaimy.app import doc_review as dr
    def tc(c, r, t, rs=1):
        return f'<hp:tc><hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="{rs}"/><hp:t>{t}</hp:t></hp:tc>'
    x = ("<hp:tbl><hp:tr>" + tc(0, 0, "구분") + tc(1, 0, "내용") + tc(2, 0, "인원") + "</hp:tr><hp:tr>" + tc(0, 1, "교육", 2) + tc(1, 1, "실습")
         + tc(2, 1, "10") + "</hp:tr><hp:tr>" + tc(1, 2, "이론 강의") + tc(2, 2, "20") + "</hp:tr></hp:tbl>")
    assert dr._rows(x) == [["구분", "내용", "인원"], ["교육", "실습", "10"], ["교육", "이론 강의", "20"]]


def test_review_rows_ignore_forged_row_address():
    """파일의 행 주소를 부풀려도 덮는 범위는 실제 행 차례로 끝난다(커밋 보안 검토)."""
    from zzaimy.app import doc_review as dr
    def tc(c, r, t, rs=1):
        return f'<hp:tc><hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="{rs}"/><hp:t>{t}</hp:t></hp:tc>'
    rows = "".join("<hp:tr>" + tc(1, 0, f"값{i}") + "</hp:tr>" for i in range(5))
    x = "<hp:tbl><hp:tr>" + tc(0, 999999, "묶음", 2) + tc(1, 0, "a") + "</hp:tr>" + rows + "</hp:tbl>"
    got = dr._rows(x)
    assert sum(1 for r in got if "묶음" in r) == 2
