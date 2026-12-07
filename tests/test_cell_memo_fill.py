"""메모(주석) 든 칸 채우기(12-07 캡스톤 표지) — 메모 속 누름틀을 칸 누름틀로 알고 잘라 XML 이 깨지던 것."""
import re
import xml.dom.minidom as md

from zzaimy.app import webhwp_edit_ops as eo

MEMO = ('<hp:ctrl><hp:fieldBegin id="111" type="MEMO" name="" editable="1" dirty="0" zorder="1" fieldid="9"><hp:parameters cnt="1" name="">'
        '<hp:stringParam name="ID">memo1</hp:stringParam></hp:parameters><hp:subList id=""><hp:p id="0" paraPrIDRef="0" styleIDRef="13">'
        '<hp:run charPrIDRef="3"><hp:ctrl><hp:fieldBegin id="222" type="CLICK_HERE" name="문단:28" editable="1" fieldid="8"><hp:parameters cnt="1" name="">'
        '<hp:stringParam name="Direction"></hp:stringParam></hp:parameters></hp:fieldBegin></hp:ctrl><hp:t>메모 글</hp:t>'
        '<hp:ctrl><hp:fieldEnd beginIDRef="222" fieldid="8"/></hp:ctrl></hp:run></hp:p></hp:subList></hp:fieldBegin></hp:ctrl>'
        '<hp:ctrl><hp:fieldEnd beginIDRef="111" fieldid="9"/></hp:ctrl>')


def _cell(r, c, inner):
    return (f'<hp:tc name="" header="0" borderFillIDRef="1"><hp:subList id="" vertAlign="CENTER"><hp:p id="1" paraPrIDRef="16" styleIDRef="0">'
            f'<hp:run charPrIDRef="35">{inner}<hp:t/></hp:run></hp:p></hp:subList><hp:cellAddr colAddr="{c}" rowAddr="{r}"/>'
            f'<hp:cellSpan colSpan="1" rowSpan="1"/><hp:cellSz width="1000" height="100"/><hp:cellMargin left="0" right="0" top="0" bottom="0"/></hp:tc>')


def test_set_text_keeps_memo_and_xml_wellformed():
    xml = ('<hp:tbl id="1" rowCnt="1" colCnt="2"><hp:tr>' + _cell(0, 0, "<hp:t>과 제 명</hp:t>") + _cell(0, 1, MEMO) + '</hp:tr></hp:tbl>')
    tb = eo._Table(xml)

    class _Ids:
        def new(self):
            return 5
    tb.set_text(0, 1, "교내 행정 업무 자동화", _Ids())
    out = tb.xml() if callable(getattr(tb, "xml", None)) else "".join(c["xml"] for c in tb.cells)
    cell = next(c["xml"] for c in tb.cells if c["c"] == 1)
    md.parseString('<r xmlns:hp="x">' + cell + "</r>")
    assert "교내 행정 업무 자동화" in cell and 'type="MEMO"' in cell and "메모 글" in cell
    assert "\x00" not in cell
