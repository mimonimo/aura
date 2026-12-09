"""원본 hwp 의 쪽 첫머리를 기안기 변환 hwpx 에 되살리기(webhwp_breaks, 12-09 캡스톤 결과보고서)."""
import io
import re
import struct
import zipfile

from zzaimy.app import webhwp_breaks as wb


def _rec(tag, lv, data):
    return struct.pack("<I", tag | (lv << 10) | (len(data) << 20)) + data


def _para(text="", brk=0, vpos=0, ctrls=(), cols=None, inner=False):
    lv = 2 if inner else 0
    out = _rec(66, lv, struct.pack("<IIHBB", len(text) + 1, 0, 0, 0, brk) + b"\0" * 10)
    if text:
        out += _rec(67, lv + 1, text.encode("utf-16-le") + b"\r\0")
    seg = struct.pack("<iiiiiiiiI", 0, vpos, 1000, 1000, 850, 600, 0, 40000, 0x60000)
    out += _rec(69, lv + 1, seg)
    for c in ctrls:
        body = c[::-1].encode("latin-1")
        if c == "cold":
            body += struct.pack("<H", (cols or 1) << 2)
        out += _rec(71, lv + 1, body)
    return out


def _section():
    """쪽 1: 제목·표·빈 줄(채움) / 쪽 2: [붙임] 제목(줄 배치로 넘어감)·표 / 쪽 3: 명시 쪽 나누기 / 쪽 4: 표지 표 뒤 「1. 개요」.
    가운데 표 칸 문단(2단계)은 세로 자리가 0 이어도 빼야 한다."""
    return b"".join([
        _para("[서식] 결과보고서", vpos=0, ctrls=("secd", "cold"), cols=1),
        _para("", vpos=1000, ctrls=("tbl ",)),
        _para("칸 글", vpos=0, inner=True),
        _para("", vpos=60000),
        _para("", vpos=62000),
        _para("[붙임 2]", vpos=0),
        _para("지출증빙서류", vpos=1600),
        _para("", vpos=3200, ctrls=("tbl ",)),
        _para("[붙임 3]", brk=0x04, vpos=0),
        _para("", vpos=1600, ctrls=("tbl ",)),
        _para("1. 개요", vpos=0),
        _para("본문 첫 줄이 이어진다.", vpos=2000),
        _para("글이 흘러 쪽을 넘긴 문단이다.", vpos=0),        # 앞 문단이 글 — 걸지 않는다
    ])


def test_records_and_section_paras_read_top_level_only():
    paras = wb.section_paras(_section())
    assert [p.text for p in paras][:3] == ["[서식] 결과보고서", "", ""]
    assert len(paras) == 12                                          # 표 칸 문단(2단계)은 빠진다
    assert paras[0].cols == 1 and "tbl " in paras[1].objs and paras[1].has_obj
    assert paras[7].brk == 0x04
    assert wb.page_starts(paras) == [(4, "배치"), (7, "쪽"), (9, "배치")]


def test_column_break_only_in_multi_column_section():
    one = wb.section_paras(_para("가", ctrls=("secd", "cold"), cols=1) + _para("나", brk=0x08, vpos=500))
    assert wb.page_starts(one) == []
    two = wb.section_paras(_para("가", ctrls=("secd", "cold"), cols=2) + _para("나", brk=0x08, vpos=500)
                           + _para("다", vpos=0))
    assert wb.page_starts(two) == [(1, "단")]                         # 다단에서는 세로 자리 0 이 단 첫머리일 수 있어 배치로 보지 않는다


def _P(inner, pb=0):
    return f'<hp:p id="0" paraPrIDRef="0" styleIDRef="0" pageBreak="{pb}" columnBreak="0" merged="0"><hp:run charPrIDRef="0">{inner}</hp:run></hp:p>'


T = lambda s: f"<hp:t>{s}</hp:t>"
TBL = ('<hp:tbl id="1" rowCnt="1" colCnt="1"><hp:tr><hp:tc><hp:subList>' + _P(T("칸 글"))
       + '</hp:subList></hp:tc></hp:tr></hp:tbl>')
FIELD_BLANK = _P('<hp:ctrl><hp:fieldBegin id="1" type="CLICK_HERE" name="문단:1"></hp:fieldBegin></hp:ctrl><hp:ctrl><hp:fieldEnd beginIDRef="1"/></hp:ctrl><hp:t/>')


def _hwpx(body):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", "<hs:sec>" + body + "</hs:sec>")
    return buf.getvalue()


def _tops(data):
    x = zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode()
    return [(wb._outer(x[a:b])[0], 'pageBreak="1"' in x[a:a + 200]) for a, b in wb.top_paras(x)]


def test_restore_on_fresh_conversion_and_trim_padding():
    """변환 직후 꼴(문단 1:1) — 줄 배치 쪽 첫머리 둘·명시 쪽 하나를 걸고, 채움 빈 줄은 뺀다. 다시 해도 그대로."""
    body = (_P('<hp:secPr id=""/>' + T("[서식] 결과보고서")) + _P(TBL) + _P("<hp:t/>") + _P("<hp:t/>") + _P(T("[붙임 2]"))
            + _P(T("지출증빙서류")) + _P(TBL) + _P(T("[붙임 3]"), pb=1) + _P(TBL) + _P(T("1. 개요")) + _P(T("본문 첫 줄이 이어진다."))
            + _P(T("글이 흘러 쪽을 넘긴 문단이다.")))
    rep = {}
    out, n = wb.restore_from_paras(_hwpx(body), [wb.section_paras(_section())], rep)
    tops = _tops(out)
    assert n == 2 and rep["targets"] == 3 and rep["matched"] == 3 and rep["trimmed"] == 2
    assert [t for t, pb in tops if pb] == ["[붙임 2]", "[붙임 3]", "1. 개요"]
    assert "" not in [t for t, _ in tops[2:4]]                       # 채움 빈 줄 둘이 빠졌다
    assert wb.restore_from_paras(out, [wb.section_paras(_section())])[1] == 0


def test_restore_on_existing_work_copy_moves_to_next_and_skips_existing():
    """이미 쓰던 작업본 — [붙임] 머리는 빠졌고 글은 채워졌다. 빠진 [붙임 2] 의 쪽 첫머리는 다음 문단(지출증빙서류)이,
    [붙임 3] 은 이미 다음 표에 쪽 나누기가 있어 건드리지 않고, 쓸 자리 필드가 든 빈 줄은 남긴다."""
    body = (_P('<hp:secPr id=""/>') + _P(TBL) + FIELD_BLANK + FIELD_BLANK + _P(T("지출증빙서류")) + _P(TBL) + FIELD_BLANK
            + _P(TBL, pb=1) + _P(T("1. 개요")) + _P(T("에이전트가 채운 새 글이다.")) + _P(T("또 다른 새 글이다.")))
    rep = {}
    out, n = wb.restore_from_paras(_hwpx(body), [wb.section_paras(_section())], rep)
    tops = _tops(out)
    assert n == 2
    assert [t for t, pb in tops if pb] == ["지출증빙서류", "", "1. 개요"]
    assert len(tops) == 11 and "trimmed" not in rep
    got = {it["원본"]: it["결과"] for it in rep["items"]}
    assert got == {4: "걸었음", 7: "이미 쪽 첫머리", 9: "걸었음"}


def test_unmatched_is_skipped_and_bad_bytes_pass_through():
    body = _P('<hp:secPr id=""/>' + T("전혀 다른 문서")) + _P(T("다른 글 하나")) + _P(T("다른 글 둘"))
    rep = {}
    data = _hwpx(body)
    out, n = wb.restore_from_paras(data, [wb.section_paras(_section())], rep)
    assert n == 0 and out == data and rep["matched"] == 0
    assert wb.restore_breaks(b"not an ole file", data) == (data, 0)
    assert re.search("pageBreak", wb._set_break('<hp:p id="0"><hp:run/></hp:p>'))
