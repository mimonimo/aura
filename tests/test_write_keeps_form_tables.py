"""절 쓰기·덧붙이기는 그 절에 이미 있는 서식 표(합친 칸·칸 필드가 든, 이미 채운 표)의 자리와 번호를 바꾸지 않는다.

12-28 특성화 회차 1229 요청 16: 「1. 정원 감축 및 학과구조 개편 계획」 에 「| 구분 | 내용 |」 표를 hwp_write(append)로 넣자
새 표가 절 제목 바로 아래, 서식 표(정원 감축 총괄표, 표31) 앞에 들어갔다. 서식 표는 그대로였지만 번호가 표32 로 밀려
「표31 — 4행×2열 구분 | 내용」 이 보였고, 모델은 서식 표가 덮였다고 여겨 제가 넣은 새 표를 add_cols·rebuild·merge 로
총괄표 꼴로 다시 짜며 짜임을 망쳤다(같은 2열 표도 한 번 더 넣음).
"""
from __future__ import annotations

from tests.test_webhwp_fields import _hwpx, _p
from tests.test_webhwp_placement import _empty
from zzaimy.app import webhwp_edit_ops as eo
from zzaimy.app import webhwp_fields as wf
from zzaimy.app import webhwp_write as ww


def _tc(t: str, r: int, c: int, pid: int, cs: int = 1) -> str:
    return (f'<hp:tc><hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="{cs}" rowSpan="1"/>'
            f'<hp:subList>{_p(t, pid)}</hp:subList></hp:tc>')


def _form_table(base: int) -> str:
    """첫 행이 네 칸을 합친 제목 칸, 「전년 대비 감축 인원」 칸 필드가 붙는 이미 채운 양식 표."""
    rows = ["<hp:tr>" + _tc("2026학년도 정원 현황", 0, 0, base + 1, cs=4) + "</hp:tr>"]
    for i, r in enumerate([["입학정원", "정원내 모집인원", "미충원 인원", "모수"], ["2,161명", "2,161명", "0명", "2,161명"],
                           ["전년 대비 감축 인원", "", "70명", "0명"]], 1):
        rows.append("<hp:tr>" + "".join(_tc(t, i, j, base + i * 10 + j) for j, t in enumerate(r)) + "</hp:tr>")
    return (f'<hp:p id="{base}" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0">'
            f'<hp:tbl id="{base + 900}" rowCnt="4" colCnt="4">' + "".join(rows) + "</hp:tbl></hp:run></hp:p>")


MD = "<표> 특성화 계획과 연계한 정원 감축 계획\n\n| 구분 | 내용 |\n|---|---|\n| 정합성 | 가 |\n| 타당성 | 나 |"


def _doc() -> tuple[bytes, str]:
    sec = (_p("Ⅱ. 사업추진 계획", 10) + _p("1. 정원 감축 및 학과구조 개편 계획", 20) + _empty(21) + _form_table(100)
           + _p("※ 감축 인원은 정원내 기준", 22) + _p("2. 다음 절", 30) + _empty(31))
    data, _ = wf.fieldize(_hwpx(sec))
    name = next(x["name"] for x in ww.fields(data) if x["name"].startswith("절:1."))
    return data, name


def _tables(data: bytes) -> list[tuple[str, int, int]]:
    return [(t["head"], t["rows"], t["cols"]) for t in eo.list_tables(eo._Doc(data))]


def _form_xml(data: bytes) -> str:
    doc = eo._Doc(data)
    t = next(x for x in eo.list_tables(doc) if x["head"].startswith("2026학년도"))
    return doc.secs[t["sec"]][t["s"]:t["e"]]


def test_new_table_goes_after_form_table_and_keeps_its_number():
    data, name = _doc()
    before = _form_xml(data)
    assert _tables(data) == [("2026학년도 정원 현황", 4, 4)]
    out, put = ww.write_section(data, name, ww.parse_body("정원 감축 계획을 아래와 같이 세운다.\n\n" + MD), {})
    assert _tables(out)[0] == ("2026학년도 정원 현황", 4, 4)        # 서식 표는 여전히 이 절의 첫 표(번호 그대로)
    assert _tables(out)[1] == ("구분 | 내용", 3, 2)                 # 새 표는 새 표로, 서식 표 뒤에
    assert _form_xml(out) == before                                  # 서식 표 글·짜임은 한 글자도 안 바뀐다
    body = ww.section_body(out, name, put)
    assert "2026학년도" not in body and "감축 인원은 정원내" not in body   # 절 글로 읽을 때 서식 표·양식 글은 들지 않는다
    assert body.index("<표") < body.index("| 구분 | 내용 |")          # 표 제목은 제 표 바로 위에 붙어 간다
    assert body.startswith("정원 감축 계획을")


def test_append_twice_keeps_one_form_table_unchanged():
    """덧붙이기(지금 절 글 + 새 글을 통째로 다시 쓰기)를 거듭해도 서식 표가 마크다운 표로 되살아나 겹치거나 바뀌지 않는다."""
    data, name = _doc()
    before = _form_xml(data)
    out, put = ww.write_section(data, name, ww.parse_body(MD), {})
    prev = ww.section_body(out, name, put)
    md2 = "| 연도 | 감축 |\n|---|---|\n| 2028 | 70명 |"
    out2, put2 = ww.write_section(out, name, ww.parse_body(prev + "\n\n" + md2), {name: put})
    heads = [h for h, _r, _c in _tables(out2)]
    assert heads == ["2026학년도 정원 현황", "구분 | 내용", "연도 | 감축"]
    assert _form_xml(out2) == before


def test_same_head_slot_needs_equal_columns_and_empty_school_form():
    """서식 표 자리 채우기(같은 머리의 빈 틀을 본문 표로 바꾸기)는 열 수가 같고, 학교 서식이면 값 칸이 빈 표만 — 이미 채운 표는 둔다."""
    from tests.test_webhwp_fields import _table
    sec = (_p("1. 정원 감축 계획", 11)
           + _table([["구분", "2027학년도", "2028학년도"], ["입학정원", "2,140명", "2,070명"]], 100)
           + _p("2. 다음 절", 21))
    data, _ = wf.fieldize(_hwpx(sec))
    name = next(x["name"] for x in ww.fields(data) if x["name"].startswith("절:1."))
    out, _ = ww.write_section(data, name, ww.parse_body("| 구분 | 2027학년도 | 2028학년도 |\n|---|---|---|\n| 감축 | 0명 | 70명 |"), {})
    x = "".join(ww._open(out)[1].values())
    assert "2,140명" in x and "70명" in x                              # 채운 서식 표는 남고 새 표는 따로
    out2, _ = ww.write_section(data, name, ww.parse_body("| 구분 | 연도 |\n|---|---|\n| 감축 | 70명 |"), {})
    assert "2,140명" in "".join(ww._open(out2)[1].values())              # 열 수가 다른 표는 자리 채우기가 아니다


def test_agent_append_keeps_form_table_number(tmp_path, monkeypatch):
    """hwp_write append — 절에 채운 서식 표가 있으면 새 표는 그 뒤에 들고, 서식 표 번호·칸은 그대로, 결과 글에 새 표 번호를 알린다."""
    from pathlib import Path

    from tests.test_delegate import _work
    from zzaimy.app import webhwp
    from zzaimy.app import webhwp_agent as wa
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=131)
    monkeypatch.setattr(wa.HwpTools, "_watched", lambda self, fid: False)
    et = eo.EditTools(hw)
    sec = secs[1].removeprefix("절:")
    r = et.run("hwp_table_insert", {"at": {"field": sec, "where": "end"},
                                    "values": [["정원 현황", "입학정원", "모집인원"], ["2026학년도", "2,161명", "2,161명"]]})
    assert "만들었다" in r, r

    def tables():
        return [(t["no"], t["head"]) for t in eo.list_tables(eo._Doc(Path(webhwp.get(db, hw.fid())["path"]).read_bytes()))]
    before = tables()
    form_no = next(no for no, h in before if h.startswith("정원 현황"))
    out = hw.write({"field": secs[1], "append": True,
                    "text": "<표> 특성화 계획과 연계\n\n| 구분 | 내용 |\n|---|---|\n| 정합성 | 특성화 분야 비중을 넓힘 |\n| 타당성 | 감축 기준을 넘김 |"})
    assert out.startswith("「"), out
    after = tables()
    # 서식 표 앞에는 새 표가 들지 않는다(그 절의 작성방법 상자는 쓰면서 떼어지므로 그만큼만 당겨진다)
    form_now = [no for no, h in after if h.startswith("정원 현황")]
    assert len(form_now) == 1
    ahead = [h for no, h in after if no < form_now[0]]
    assert ahead == [h for no, h in before if no < form_no and h in ahead]
    new_no = next(no for no, h in after if h.startswith("구분 | 내용"))
    assert new_no == form_now[0] + 1 and f"표{new_no}(구분 | 내용)" in out
    assert "정원 현황" not in hw.current_body(secs[1])                      # 덧붙이기가 서식 표를 절 글로 읽지 않는다
