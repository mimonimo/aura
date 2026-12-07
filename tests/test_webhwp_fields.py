"""한글 양식 필드 박기 — 절 제목(표 칸 안 포함)·라벨 칸·목록표(예시 행)에 이름 붙은 누름틀을 넣고, 다시 박지 않는다."""
from __future__ import annotations

import io
import re
import zipfile

from zzaimy.app import webhwp_fields as wf


def _hwpx(section: str) -> bytes:
    from hwpx import HwpxDocument
    base = HwpxDocument.new().to_bytes()
    zin = zipfile.ZipFile(io.BytesIO(base))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for info in zin.infolist():
            body = zin.read(info.filename)
            if info.filename == "Contents/section0.xml":
                x = body.decode()
                body = re.sub(r"(<hs:sec\b[^>]*>)", r"\1" + section, x, count=1).encode()
            z.writestr(info, body)
    return buf.getvalue()


def _p(text: str, pid: int) -> str:
    return f'<hp:p id="{pid}" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0"><hp:t>{text}</hp:t></hp:run></hp:p>'


def _cell(text: str, pid: int) -> str:
    inner = _p(text, pid) if text else f'<hp:p id="{pid}" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0"/></hp:p>'
    return f'<hp:tc><hp:subList>{inner}</hp:subList></hp:tc>'


def _table(rows: list[list[str]], base: int) -> str:
    trs = "".join("<hp:tr>" + "".join(_cell(c, base + i * 10 + j) for j, c in enumerate(r)) + "</hp:tr>" for i, r in enumerate(rows))
    return f'<hp:p id="{base}" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0"><hp:tbl id="{base + 1}">{trs}</hp:tbl></hp:run></hp:p>'


def _names(data: bytes) -> list[str]:
    x = zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode()
    return re.findall(r'<hp:fieldBegin\b[^>]*name="([^"]*)"', x)


def test_fields_for_headings_labels_and_list_tables():
    sec = (_p("1. 사업 개요", 11)
           + _table([["기관명", "", "대표자", ""], ["2. 추진 계획", "", "", ""]], 100)
           + _table([["소속", "직위", "이름"], ["ㅇㅇ대학교", "총장", "ㅇㅇㅇ"]], 300))
    data, fields = wf.fieldize(_hwpx(sec))
    names = _names(data)
    assert "절:1. 사업 개요" in names and "절:2. 추진 계획" in names          # 표 칸 안의 절 제목도
    assert "칸:기관명" in names and "칸:대표자" in names
    assert {"표2:소속", "표2:직위", "표2:이름"} <= set(names)                  # 예시 행을 필드로 감쌈
    x = zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode()
    i = x.find('name="표2:이름"')
    assert "ㅇㅇㅇ" in x[i:i + 900]                                           # 예시 글자는 필드 안에 남는다(쓰면 바뀜)
    assert len(fields) == len(names)
    again, f2 = wf.fieldize(data)                                              # 이미 박은 양식은 그대로
    assert again == data and all(f["kind"] == "기존" for f in f2)


def test_common_templates_get_fields():
    from zzaimy.app import webhwp_templates as wt
    from zzaimy.ingest.gdocs_templates import SPECS
    names = _names(wt.build(SPECS["minutes"]))          # 만들 때 이미 필드를 박는다
    assert any(n.startswith("절:") for n in names) and len(names) >= 5


def test_zip_bomb_is_refused():
    import pytest
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", "<a>" + "0" * (20 * 1024 * 1024) + "</a>")   # 20MB 가 수십 KB 로 — 압축률 수백 배
    with pytest.raises(ValueError):
        wf.fieldize(buf.getvalue())
    with pytest.raises(ValueError):
        wf.fieldize(b"not a zip")


def test_guide_boxes_toc_and_notes_are_not_slots():
    sec = (_p("1. 사업 개요 3", 11)                                            # 목차 줄(끝에 쪽 번호)
           + _p("2) 지표값 산정 시 소수점 첫째자리까지 기재", 12)                 # 안내 문장
           + _table([["【작성방법】"], ["1. 추진 배경을 쓴다"]], 100)              # 작성 안내 상자
           + _p("1. 추진 배경", 13) + _p("", 14)                                # 진짜 제목 + 빈 자리
           + _p("2. 추진 내용", 15) + _p("이 사업은 지역과 대학이 함께 인재를 기르는 사업으로 다음 사항을 빠짐없이 작성하여 제출하여야 합니다.", 16)
           + _table([["98.0%", ""], ["ㅇㅇ학부(과)", ""], ["사업계획서 목차", ""], ["담당자", ""]], 300))
    names = _names(wf.fieldize(_hwpx(sec))[0])
    assert "절:1. 추진 배경" in names
    assert not any(n.startswith(("절:1. 사업 개요", "절:2) 지표값", "절:1. 추진 배경을")) for n in names)
    assert "절:2. 추진 내용" not in names                                       # 뒤에 긴 안내 글 — 쓸 자리가 아니다
    assert "칸:담당자" in names
    assert not any(n in names for n in ("칸:98.0%", "칸:ㅇㅇ학부(과)", "칸:사업계획서 목차"))


def test_body_slot_goes_below_guide_box():
    sec = _p("1. 추진 배경", 11) + _table([["【작성방법】 배경을 쓴다"]], 100) + _p("2. 추진 내용", 15) + _p("", 16)
    data, _ = wf.fieldize(_hwpx(sec))
    x = zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode()
    assert x.find("【작성방법】") < x.find('name="절:1. 추진 배경"') < x.find("2. 추진 내용")


def test_heading_followed_by_plain_line_keeps_slot():
    # 기안문 「2. 추진 내용」 뒤 「붙임 … 끝.」 — 작성 지시가 아닌 긴 줄이 와도 쓸 자리다
    sec = _p("2. 추진 내용", 11) + _p("붙임  1. 사업 계획서 1부.  끝.", 12) + _p("", 13)
    assert "절:2. 추진 내용" in _names(wf.fieldize(_hwpx(sec))[0])


def test_lineseg_kept_outside_edited_paragraphs():
    seg = '<hp:linesegarray><hp:lineseg textpos="0" vertpos="0" vertsize="1000" textheight="1000" baseline="850" spacing="600" horzpos="0" horzsize="42520" flags="393216"/></hp:linesegarray>'
    keep = f'<hp:p id="20" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0"><hp:t>그대로 둘 문단</hp:t></hp:run>{seg}</hp:p>'
    sec = _p("1. 추진 배경", 11) + _p("", 12) + keep
    data, _ = wf.fieldize(_hwpx(sec))
    x = zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode()
    i = x.find("그대로 둘 문단")
    assert "<hp:linesegarray>" in x[i:i + 600]                    # 글을 바꾸지 않은 문단의 배치는 남긴다


def _tc(r, c, cs, body):
    return (f'<hp:tc name=""><hp:subList id="">{body}</hp:subList><hp:cellAddr colAddr="{c}" rowAddr="{r}"/>'
            f'<hp:cellSpan colSpan="{cs}" rowSpan="1"/></hp:tc>')


def _pp(t=""):
    return f'<hp:p id="1"><hp:run charPrIDRef="0"><hp:t>{t}</hp:t></hp:run></hp:p>' if t else '<hp:p id="1"><hp:run charPrIDRef="0"/></hp:p>'


def test_repair_section_fields_moves_to_empty_row_and_drops_list_items():
    # 12-05 51차 E(RISE 결과보고서 양식): 「1. 수행내용」 제목 칸 아래 빈 행이 본문 자리인데 제목 칸에 써서 아래 행이 비었고,
    # 「붙임 | 1. 실적보고서 | 2. CQI보고서」 목록 칸을 빈 절로 보고 아무 글이나 써 넣었다
    from zzaimy.app import webhwp_fields as wf
    ids = wf._Ids([""])
    slot = lambda n: '<hp:p id="2"><hp:run charPrIDRef="0">' + wf.field_xml(n, "본문 입력", ids) + "</hp:run></hp:p>"
    t1 = ('<hp:tbl id="5" rowCnt="3" colCnt="2"><hp:tr>' + _tc(0, 0, 1, _pp("결과물명")) + _tc(0, 1, 1, _pp()) + "</hp:tr><hp:tr>"
          + _tc(1, 0, 2, _pp("1. 수행내용") + slot("절:1. 수행내용")) + "</hp:tr><hp:tr>" + _tc(2, 0, 2, _pp()) + "</hp:tr></hp:tbl>")
    t2 = ('<hp:tbl id="6" rowCnt="1" colCnt="5"><hp:tr>' + _tc(0, 0, 1, _pp("붙임"))
          + _tc(0, 1, 2, _pp("1. 실적보고서") + slot("절:1. 실적보고서")) + _tc(0, 3, 2, _pp("2. CQI보고서") + slot("절:2. CQI보고서"))
          + "</hp:tr></hp:tbl>")
    xml = f'<hs:sec><hp:p id="0"><hp:run charPrIDRef="0">{t1}</hp:run></hp:p><hp:p id="0"><hp:run charPrIDRef="0">{t2}</hp:run></hp:p></hs:sec>'
    out, gone = wf.repair_section_fields(xml, ids)
    assert sorted(gone) == ["절:1. 실적보고서", "절:2. CQI보고서"] and 'name="절:2. CQI보고서"' not in out
    i = out.find('name="절:1. 수행내용"')
    assert i > out.find('rowAddr="1"') and out.find('<hp:cellAddr colAddr="0" rowAddr="2"/>', i) > i
    assert out.count("<hp:fieldBegin") == 1 and out.count("<hp:tc ") == 7
    # 다시 돌려도 바뀌지 않는다(이미 옮긴 필드는 제목 칸에 없다)
    assert wf.repair_section_fields(out, ids)[0] == out


def test_bullet_only_cell_becomes_field():
    # 12-05 51·53차 E: 「목 적 | ❏❏」 칸이 빈 칸 목록에 안 나와 채우지 않고 끝났다 — 라벨 옆 글머리표만 든 칸을 「칸:목 적」 으로
    from zzaimy.app import webhwp_fields as wf
    ids = wf._Ids([""])
    t = ('<hp:tbl id="5" rowCnt="2" colCnt="2"><hp:tr>' + _tc(0, 0, 1, _pp("목 적")) + _tc(0, 1, 1, _pp("❏") + _pp("❏")) + "</hp:tr><hp:tr>"
         + _tc(1, 0, 1, _pp("운영기간")) + _tc(1, 1, 1, _pp("2026. 3.")) + "</hp:tr></hp:tbl>")
    out, names = wf.bullet_slots(f'<hs:sec><hp:p id="0"><hp:run charPrIDRef="0">{t}</hp:run></hp:p></hs:sec>', ids, {"칸:목 적"})
    assert names == ["칸:목 적#2"] and out.count("<hp:fieldBegin") == 1 and out.count(">❏") == 1 and "❏ </hp:t>" in out
    assert "2026. 3." in out


def test_pua_placeholder_cell_becomes_field():
    # 12-05 53차 E: 「단위과제명 | 󰊱-1」 의 글자만 바꿔 「스마트 출석-1」 이 되었다 — 자리표시 글자뿐인 칸은 통째로 쓸 칸으로
    from zzaimy.app import webhwp_fields as wf
    ids = wf._Ids([""])
    t = ('<hp:tbl id="5" rowCnt="1" colCnt="2"><hp:tr>' + _tc(0, 0, 1, _pp("단위과제명")) + _tc(0, 1, 1, _pp("\U000f02b1-1")) + "</hp:tr></hp:tbl>")
    out, names = wf.bullet_slots(f'<hs:sec><hp:p id="0"><hp:run charPrIDRef="0">{t}</hp:run></hp:p></hs:sec>', ids, set())
    assert names == ["칸:단위과제명"] and "\U000f02b1" not in out and "-1" not in wf._text(out)


def test_heading_with_note_line_still_gets_section_field():
    # 12-07 결과보고서: 제목 바로 아래 「※ …작성」 안내 줄이 있으면 그 번호 줄을 서식 안내로 보고 절 필드를 빠뜨렸다
    sec = (_p("1) 첫 제목", 11) + _p("", 12)
           + _p("2) 둘째 제목", 13) + _p("※ 검토한 방법과 결과를 표와 함께 구체적으로 작성", 14) + _p("", 15)
           + _p("3) 셋째 제목", 16) + _p("", 17))
    names = _names(wf.fieldize(_hwpx(sec))[0])
    assert {"절:1) 첫 제목", "절:2) 둘째 제목", "절:3) 셋째 제목"} <= set(names)
    # 번호 줄 뒤 긴 작성 지시 글(※ 없이)은 예전처럼 서식 안내의 번호 줄 — 절이 아니다
    sec2 = _p("1) 제출 서류", 21) + _p("사업계획서는 정해진 서식에 맞추어 작성하여야 하며 기한 안에 제출한다", 22) + _p("", 23)
    assert "절:1) 제출 서류" not in _names(wf.fieldize(_hwpx(sec2))[0])


def _drop_section_field(data: bytes, name: str) -> bytes:
    """절 필드 문단을 뺀 작업본(필드를 빠뜨린 채 만든 작업본 꼴)."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    x = zin.read("Contents/section0.xml").decode()
    y = re.sub(r'<hp:p\b[^>]*>(?:(?!<hp:p\b).)*?name="%s"(?:(?!<hp:p\b).)*?</hp:p>' % re.escape(name), "", x, count=1, flags=re.S)
    assert y != x
    return wf._rezip(zin, {"Contents/section0.xml": y})


def test_add_heading_slot_makes_missing_section_field_after_heading():
    from zzaimy.app import webhwp_write as ww
    sec = (_p("1) 첫 제목", 11) + _p("", 12) + _p("2) 둘째 제목", 13) + _p("", 14) + _p("3) 셋째 제목", 15) + _p("", 16))
    data = _drop_section_field(wf.fieldize(_hwpx(sec))[0], "절:2) 둘째 제목")
    assert "절:2) 둘째 제목" not in _names(data)
    got = wf.add_heading_slot(data, "2)  둘째 제목")                     # 띄어쓰기가 달라도
    assert got
    d2, name, dup = got
    assert name == "절:2) 둘째 제목" and dup == []
    x = zipfile.ZipFile(io.BytesIO(d2)).read("Contents/section0.xml").decode()
    paras = wf._LEAF_P.findall(x)
    at = next(i for i, p in enumerate(paras) if wf._text(p) == "2) 둘째 제목")
    assert 'name="절:2) 둘째 제목"' in paras[at + 1]                      # 제목 바로 뒤
    head = lambda p: re.search(r'paraPrIDRef="(\d+)"', p).group(1)
    other = next(p for p in paras if 'name="절:1) 첫 제목"' in p)
    assert head(paras[at + 1]) == head(paras[at]) == head(other)          # 다른 절 필드와 같은 문단 모양
    assert wf.add_heading_slot(d2, "2) 둘째 제목") is None                 # 이미 있으면 그대로
    assert wf.add_heading_slot(d2, "9) 없는 제목") is None
    d3, put = ww.write_section(d2, name, ww.parse_body("둘째 절 본문."), {})
    assert {f["name"]: f["text"] for f in ww.fields(d3)}[name] == "둘째 절 본문."


def test_add_heading_slot_leaves_subheading_written_in_earlier_section():
    # 앞 절 글에 같은 소제목을 달아 쓴 꼴(12-07) — 그 글 안의 제목은 쓸 자리가 아니다. 양식 제목 뒤에 만들고, 앞 절은 알리기만
    from zzaimy.app import webhwp_write as ww
    sec = (_p("1) 첫 제목", 11) + _p("", 12) + _p("2) 둘째 제목", 13) + _p("", 14))
    data = _drop_section_field(wf.fieldize(_hwpx(sec))[0], "절:2) 둘째 제목")
    data, _ = ww.write_section(data, "절:1) 첫 제목", ww.parse_body("첫 절 본문.\n\n2) 둘째 제목\n\n잘못 붙인 둘째 절 글."), {})
    d2, name, dup = wf.add_heading_slot(data, "2) 둘째 제목")
    assert dup == ["절:1) 첫 제목"]
    vals = {f["name"]: f["text"] for f in ww.fields(d2)}
    assert "잘못 붙인 둘째 절 글." in vals["절:1) 첫 제목"]                  # 앞 절 글은 그대로
    x = zipfile.ZipFile(io.BytesIO(d2)).read("Contents/section0.xml").decode()
    paras = wf._LEAF_P.findall(x)
    at = [i for i, p in enumerate(paras) if wf._text(p) == "2) 둘째 제목"]
    assert len(at) == 2 and 'name="절:2) 둘째 제목"' in paras[at[1] + 1] and 'name="절:2)' not in paras[at[0] + 1]


def test_replacing_heading_text_renames_its_section_field():
    """12-07 v4: 제목의 「OOO」 를 바꿨는데 절 필드 이름은 옛 이름이라 에이전트가 못 바꾼 줄 알고 되풀이했다."""
    from zzaimy.app import webhwp_edit_ops as eo
    data, _ = wf.fieldize(_hwpx(_p("Ⅲ. 성과", 1) + _p("2.2.1. 지표-1 : OOO", 2) + _p("", 3) + _p("2.2.2. 지표-2 : OOO", 4) + _p("", 5)))
    assert "절:2.2.1. 지표-1 : OOO" in _names(data)
    out, msg = eo.replace_text(data, {"find": "지표-1 : OOO", "replace": "지표-1 : 취업률"})
    names = _names(out)
    assert "절:2.2.1. 지표-1 : 취업률" in names and "절:2.2.1. 지표-1 : OOO" not in names
    assert "절:2.2.2. 지표-2 : OOO" in names and "절 이름도 함께" in msg
