"""글 자리 — 절을 쓰면 그 절 자리에만 들어가고, 목차·표지·작성방법 상자·장 제목 상자·다른 절은 그대로인지(12-11).
점검 도구 scripts/242_placement_check.py 의 맞대기(compare)도 함께 시험한다."""
from __future__ import annotations

import importlib.util
import io
import re
import zipfile
from pathlib import Path

from tests.test_webhwp_fields import _hwpx, _p, _table
from zzaimy.app import webhwp_fields as wf
from zzaimy.app import webhwp_write as ww

_spec = importlib.util.spec_from_file_location("placement_check", Path(__file__).resolve().parents[1] / "scripts" / "242_placement_check.py")
pc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pc)


def _rect(title: str, pid: int, field: str = "") -> str:
    """장 제목 사각형(글상자) 하나를 든 바깥 문단 — 실물 서식(특성화 사업계획서)의 「Ⅱ. 사업추진 계획」 상자 꼴."""
    inner = _p(title, pid + 1) + field
    return (f'<hp:p id="{pid}" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0">'
            f'<hp:rect id="{pid + 2}"><hp:drawText lastWidth="42204" name="" editable="0"><hp:subList id="">{inner}</hp:subList>'
            f'</hp:drawText><hp:shapeComment>사각형입니다.</hp:shapeComment></hp:rect><hp:t/></hp:run></hp:p>')


def _empty(pid: int) -> str:
    return f'<hp:p id="{pid}" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0"/></hp:p>'


def _form() -> str:
    return (_p("2026년 시험 사업계획서", 11)
            + _table([["사업계획서 목차"], ["Ⅰ. 사업추진 목표 3"], ["1. 대내 여건 분석 4"], ["Ⅱ. 사업추진 계획 9"]], 100)
            + _rect("Ⅰ. 사업추진 목표", 200)
            + _empty(210)
            + _p("1. 대내 여건 분석", 220)
            + _table([["【작성방법】 1) 대내 여건을 분석하여 기술"]], 300)
            + _p("2. 특성화 계획", 230)
            + _rect("Ⅱ. 사업추진 계획", 400)
            + _p("【사업추진 계획 총괄표】", 410)
            + _table([["영역", "과제", "프로그램"], ["", "", ""]], 500))


def _sec(data: bytes) -> str:
    return zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode()


def _in_shape(data: bytes) -> list[str]:
    x = _sec(data)
    return [m.group(2) for m in ww._BEGIN.finditer(x) if wf._inside(m.start(), wf.shape_spans(x))]


def test_fieldize_keeps_section_fields_out_of_title_boxes():
    data, fields = wf.fieldize(_hwpx(_form()))
    names = [f["name"] for f in fields if f["kind"] == "절"]
    assert "절:Ⅱ. 사업추진 계획" in names                     # 총괄표가 오는 장 제목은 쓸 자리
    assert "절:Ⅰ. 사업추진 목표" not in names                 # 상자 뒤 빈 줄 다음이 하위 절 「1.」 — 장 제목은 쓸 자리가 아니다
    assert not any("목차" in n or n.endswith(" 3") or n.endswith(" 4") for n in names)   # 목차 줄은 절이 아니다
    assert _in_shape(data) == []
    x = _sec(data)
    # 「Ⅱ.」 필드는 상자를 품은 문단 바로 뒤(총괄표 제목 앞)
    assert x.index("사각형입니다.", x.index("Ⅱ. 사업추진 계획")) < x.index('name="절:Ⅱ. 사업추진 계획"') < x.index("【사업추진 계획 총괄표】")


def test_write_section_lifts_field_out_of_title_box():
    x0 = _sec(_hwpx(_form()))
    data = _old_raw()                                      # fieldize 를 다시 거치지 않은 옛 작업본 그대로 — 쓰기가 옮겨 쓴다
    assert _in_shape(data) == ["절:Ⅱ. 사업추진 계획"]
    out, put = ww.write_section(data, "절:Ⅱ. 사업추진 계획", [("text", "총괄표는 아래와 같다."), ("table", [["영역", "과제"], ["정원", "개편"]])])
    assert _in_shape(out) == []
    x = _sec(out)
    for a, b in wf.shape_spans(x):
        assert "<hp:tbl" not in x[a:b] and "총괄표는" not in x[a:b]       # 상자 안에는 제목만
    assert x.index("사각형입니다.", x.index("Ⅱ. 사업추진 계획")) < x.index("총괄표는 아래와 같다.")
    assert "사업계획서 목차" in x and x0.count("Ⅰ. 사업추진 목표 3") == x.count("Ⅰ. 사업추진 목표 3")


def _old_raw() -> bytes:
    ids = wf._Ids([])
    fld = ('<hp:p id="999" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0">'
           + wf.field_xml("절:Ⅱ. 사업추진 계획", "본문 입력", ids) + "</hp:run></hp:p>")
    return _hwpx(_form().replace(_rect("Ⅱ. 사업추진 계획", 400), _rect("Ⅱ. 사업추진 계획", 400, fld)))


def test_lift_moves_earlier_results_too():
    """옛 작업본에서 이미 상자 안에 써 버린 글·표도 필드와 함께 상자 밖으로."""
    data = _old_raw()
    ids = wf._Ids([_sec(data)])
    # 옛 쓰기가 남긴 꼴 — 상자 안 필드 문단 뒤에 표
    tbl = _table([["가", "나"], ["1", "2"]], 900)
    x_old = _sec(data).replace("</hp:run></hp:p></hp:subList>", "</hp:run></hp:p>" + tbl + "</hp:subList>", 1)
    assert x_old.count("<hp:tbl") == _sec(data).count("<hp:tbl") + 1
    x2, moved = wf.lift_shape_fields(x_old, ids)
    assert moved == ["절:Ⅱ. 사업추진 계획"]
    for a, b in wf.shape_spans(x2):
        assert "<hp:tbl" not in x2[a:b] and "fieldBegin" not in x2[a:b]
    assert x2.count("<hp:tbl") == x_old.count("<hp:tbl")
    assert x2.count("<hp:p ") == x_old.count("<hp:p ")


def test_fieldize_repairs_old_work_doc():
    data, _ = wf.fieldize(_old_raw())
    assert _in_shape(data) == []
    assert "절:Ⅱ. 사업추진 계획" in [f["name"] for f in ww.fields(data)]


def test_each_section_write_stays_in_place():
    """모든 절에 표 하나와 글을 써 봐도 목차·표지·작성방법 상자·다른 절이 그대로(점검 도구로 맞대기)."""
    data, _ = wf.fieldize(_hwpx(_form()))
    names = [f["name"] for f in ww.fields(data) if f["kind"] == "절"]
    assert names
    for nm in names:
        out, _ = ww.write_section(data, nm, [("text", "시험 글"), ("table", [["구분", "값"], ["가", "1"]]), ("text", "표 뒤 글")])
        r = pc.compare(data, out, "")
        assert r["changed"] == [nm], (nm, r)
        assert r["outside"] == [], (nm, r["outside"])
        assert r["verdict"] == "정확"


def test_compare_flags_toc_and_other_sections():
    data, _ = wf.fieldize(_hwpx(_form()))
    x = _sec(data)
    toc = x.replace("Ⅱ. 사업추진 계획 9", "Ⅱ. 사업추진 계획 9 본문이 잘못 들어감")
    bad = _hwpx_from(data, toc)
    r = pc.compare(data, bad, "2. 특성화 계획 써 줘")
    assert r["verdict"] == "목차·표지 침범"
    # 다른 절에 쓴 것 — 가리킨 밖 필드
    out, _ = ww.write_section(data, "절:2. 특성화 계획", [("text", "글")])
    r2 = pc.compare(data, out, "1. 대내 여건 분석 써 줘")
    assert r2["stray"] == ["절:2. 특성화 계획"] and r2["verdict"] == "범위 밖 수정"
    r3 = pc.compare(data, out, "2. 특성화 계획 써 줘")
    assert r3["verdict"] == "정확"
    # 목차 쪽 번호만 바뀐 것은 목차 새로 고침이다
    pages = _hwpx_from(data, x.replace("Ⅱ. 사업추진 계획 9", "Ⅱ. 사업추진 계획 12"))
    assert pc.compare(data, pages, "")["verdict"] == "변화 없음"


def _hwpx_from(data: bytes, section_xml: str) -> bytes:
    zin = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for info in zin.infolist():
            z.writestr(info, section_xml.encode() if info.filename == "Contents/section0.xml" else zin.read(info.filename))
    return buf.getvalue()


def test_ref_targets_by_chapter():
    data, _ = wf.fieldize(_hwpx(_form()))
    # 「Ⅰ 1.2」 — Ⅰ장에 1.2 필드가 없으면 그 위 「1.」 절의 아래 항목
    got = ww.ref_targets(data, "Ⅰ장 1.2 대내 강점 보강")
    assert got and got[0]["name"] == "절:1. 대내 여건 분석" and got[0]["how"] == "아래 항목"
    assert re.match(r"Ⅰ", got[0]["chapter"])


def test_plain_toc_lines_are_not_sections():
    """쪽 번호 없이 문단으로 쓴 목차 — 목차 줄에 절 필드를 박지 않고 진짜 제목에 박는다(이름에 「#2」 가 붙지 않게)."""
    sec = (_p("목 차", 10) + _p("1. 사업 개요", 11) + _p("2. 추진 계획", 12) + _empty(13)
           + _p("1. 사업 개요", 20) + _empty(21) + _p("2. 추진 계획", 30) + _empty(31))
    data, fields = wf.fieldize(_hwpx(sec))
    names = [f["name"] for f in fields if f["kind"] == "절"]
    assert names == ["절:1. 사업 개요", "절:2. 추진 계획"]
    x = _sec(data)
    toc_end = x.index('id="12"')
    assert x.index('name="절:1. 사업 개요"') > toc_end
    out, _ = ww.write_section(data, "절:1. 사업 개요", [("text", "개요 본문")])
    xo = _sec(out)
    assert xo.index("개요 본문") > xo.index('id="20"')
    assert pc.compare(data, out, "1. 사업 개요 써 줘")["verdict"] == "정확"


def test_add_heading_slot_skips_toc_and_title_box():
    sec = (_p("차례", 10) + _p("1. 사업 개요", 11) + _p("2. 추진 계획", 12) + _empty(13)
           + _rect("Ⅰ. 사업 계획", 40) + _p("1. 사업 개요", 50) + _p("본문 설명 글입니다. 이 절은 길게 쓴다.", 51))
    base = _hwpx(sec)
    got = wf.add_heading_slot(base, "1. 사업 개요")
    assert got is not None
    x = _sec(got[0])
    assert x.index('name="절:1. 사업 개요"') > x.index('id="50"')     # 목차 줄이 아니라 본문 제목 뒤
    got2 = wf.add_heading_slot(base, "Ⅰ. 사업 계획")
    assert got2 is not None and _in_shape(got2[0]) == []


def test_page_tail_strip_is_linear():
    """목차 쪽 번호 떼기 — 숫자 없는 아주 긴 점선·빈칸 줄도 곧 끝난다(중첩 반복 정규식 없이)."""
    import time
    t0 = time.perf_counter()
    assert wf._strip_page_tail(" . " * 50_000) == " . " * 50_000
    assert time.perf_counter() - t0 < 0.5
    assert wf._strip_page_tail("1. 사업 개요 ........ 3") == "1. 사업 개요"
    assert wf._strip_page_tail("Ⅱ. 사업추진 계획 12") == "Ⅱ. 사업추진 계획"
    assert wf._strip_page_tail("2026") == "2026" and wf._strip_page_tail("제2") == "제2"
