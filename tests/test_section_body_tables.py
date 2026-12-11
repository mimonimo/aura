"""같은 절을 다시 쓸 때 앞서 넣은 표·도식이 평문으로 바뀌지 않는다(12-11 v4 10회차 요청 37)."""
from zzaimy.app import webhwp_write as ww
from zzaimy.app.webhwp_agent import _flat_text


def _tc(t):
    return f'<hp:tc><hp:subList><hp:p id="1"><hp:run><hp:t>{t}</hp:t></hp:run></hp:p></hp:subList></hp:tc>'


TBL = ('<hp:tbl id="9"><hp:tr>' + _tc("단계") + _tc("내용") + '</hp:tr><hp:tr>' + _tc("① 점검") + _tc("월 1회 a|b")
       + '</hp:tr></hp:tbl>')


def test_table_becomes_markdown_rows():
    md = ww._pipe_rows(TBL)
    assert md.splitlines() == ["| 단계 | 내용 |", "|---|---|", "| ① 점검 | 월 1회 a｜b |"]


def test_rows_parse_back_as_table():
    items = ww.parse_body("앞 글\n" + ww._pipe_rows(TBL) + "\n뒤 글")
    assert items == [("text", "앞 글"), ("table", [["단계", "내용"], ["① 점검", "월 1회 a|b"]]), ("text", "뒤 글")]   # 칸 안 「|」 는 되돌아온다


def test_record_with_diagram_matches_document_text():
    rec = "가. 체계\n본문.\n```도식\n총장\n↓\n단장\n```\n| a | b |\n|---|---|\n| 1 | 2 |\n끝."
    doc = "가. 체계\n본문.\n| 총장 |\n|---|\n| ↓ |\n| 단장 |\n| a | b |\n|---|---|\n| 1 | 2 |\n끝."
    assert _flat_text(rec) == _flat_text(doc)
    assert _flat_text(rec + "\n사람이 덧붙인 문장.") != _flat_text(doc)


def test_write_section_keeps_working_when_footnote_follows_field_end():
    """칸 끝 뒤에 각주를 단 절도 다시 쓸 수 있다 — 각주가 품은 문단 때문에 칸 문단을 못 찾아 「그런 절 필드가 없다」 가
    열 번 난 것(12-12 v4 11회차 요청 14). 각주는 그대로 남는다."""
    import re
    from tests.test_webhwp_fields import _hwpx, _p
    from tests.test_webhwp_placement import _empty
    from zzaimy.app import webhwp_fields as wf
    data, _ = wf.fieldize(_hwpx(_p("Ⅰ. 사업추진 목표", 10) + _p("2. 특성화 계획", 20) + _empty(21) + _p("Ⅱ. 계획", 30) + _empty(31)))
    name = next(x["name"] for x in ww.fields(data) if x["name"].startswith("절:2."))
    data, _ = ww.write_section(data, name, ww.parse_body("가) 첫 글"), {})
    zin, secs = ww._open(data)
    n_, xml = next((k, v) for k, v in secs.items() if f'name="{name}"' in v)
    note = ('<hp:ctrl><hp:footNote number="1"><hp:subList id=""><hp:p id="999001" paraPrIDRef="0" styleIDRef="0">'
            '<hp:run charPrIDRef="0"><hp:t>근거: 기본계획</hp:t></hp:run></hp:p></hp:subList></hp:footNote></hp:ctrl>')
    xml = re.sub(r"(<hp:fieldEnd\b[^>]*/></hp:ctrl>)", r"\1" + note, xml, count=1)
    data = ww._pack(zin, {n_: xml})
    notes = "".join(ww._open(data)[1].values()).count("<hp:footNote")
    assert notes >= 1
    for k in range(2):
        data, _ = ww.write_section(data, name, ww.parse_body(f"2.3. 로드맵 {k}\n가) 내용"), {})
        _, secs = ww._open(data)
        assert "".join(secs.values()).count("<hp:footNote") == notes                   # 각주는 늘지도 줄지도 않는다
    assert "로드맵 1" in {x["name"]: x["text"] for x in ww.fields(data)}[name]
