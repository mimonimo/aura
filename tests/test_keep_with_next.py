"""표 제목·소제목은 「다음 문단과 함께」(12-07 캡스톤: 쪽 끝에 제목만 남고 표는 다음 쪽)."""
import re

from zzaimy.app import webhwp_write as ww

HDR = ('<hh:head xmlns:hh="h" xmlns:hc="c"><hh:refList><hh:paraProperties itemCnt="1">'
       '<hh:paraPr id="3"><hh:align horizontal="JUSTIFY"/><hh:breakSetting breakLatinWord="KEEP_WORD" widowOrphan="0" keepWithNext="0" keepLines="0" pageBreakBefore="0" lineWrap="BREAK"/></hh:paraPr>'
       '</hh:paraProperties></hh:refList></hh:head>')


def _p(t, pid):
    return f'<hp:p id="{pid}" paraPrIDRef="3" styleIDRef="0"><hp:run charPrIDRef="0"><hp:t>{t}</hp:t></hp:run></hp:p>'


TBL = ('<hp:p id="9" paraPrIDRef="3"><hp:run charPrIDRef="0"><hp:tbl id="1" rowCnt="1" colCnt="1"><hp:tr><hp:tc><hp:subList>'
       + _p("2437030", 10) + '</hp:subList></hp:tc></hp:tr></hp:tbl></hp:run></hp:p>')


def test_caption_and_heading_keep_with_next_but_not_cells_or_sentences():
    sec = (_p("4) 참여 구성원", 1) + _p("가) 참여 구성원은 다음과 같음.", 2) + _p("&lt;표 1&gt; 참여 구성원", 3) + TBL
           + _p("나) 마지막 문장임.", 4))
    got, hdr, n = ww.keep_with_next({"Contents/section0.xml": sec}, HDR)
    x = got["Contents/section0.xml"]
    keep_ids = {m.group(1) for m in re.finditer(r'<hh:paraPr\b[^>]*\bid="(\d+)"(?:(?!</hh:paraPr>).)*keepWithNext="1"', hdr, re.S)}
    pp = {m.group(1): m.group(2) for m in re.finditer(r'<hp:p id="(\d+)" paraPrIDRef="(\d+)"', x)}
    assert pp["1"] in keep_ids and pp["3"] in keep_ids               # 소제목·표 제목
    assert pp["2"] not in keep_ids and pp["4"] not in keep_ids       # 문장
    assert pp["10"] not in keep_ids                                   # 표 칸 글
    assert ww.keep_with_next({"Contents/section0.xml": x}, hdr)[2] == 0


def test_trim_blank_after_written_section():
    """12-07 캡스톤: 양식의 제목 아래 빈 줄 2개가 절 필드와 따로 남아 쓴 절 뒤가 두 줄씩 벌어졌다 — 쓴 절 뒤 빈 줄은 하나만."""
    from zzaimy.app.webhwp_write import trim_blank_after_sections
    P = lambda inner: f'<hp:p id="0" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0">{inner}</hp:run></hp:p>'
    fb = lambda i, n: f'<hp:ctrl><hp:fieldBegin id="{i}" type="CLICK_HERE" name="{n}"></hp:fieldBegin></hp:ctrl>'
    fe = lambda i: f'<hp:ctrl><hp:fieldEnd beginIDRef="{i}"/></hp:ctrl>'
    blank = P(fb(9, "문단:9") + fe(9) + "<hp:t/>")
    x = ("<hs:sec>" + P("<hp:t>1) 배경</hp:t>") + P(fb(1, "절:1) 배경") + "<hp:t>본문이다.</hp:t>" + fe(1)) + blank + blank
         + P("<hp:t>2) 선정</hp:t>") + P(fb(2, "절:2) 선정") + fe(2)) + blank + blank + P("<hp:t>3) 설계</hp:t>") + "</hs:sec>")
    y, n = trim_blank_after_sections(x)
    assert n == 1
    assert y.count("문단:9") == 3                                              # 쓴 절 뒤는 1줄, 아직 안 쓴 절 뒤 2줄은 그대로


def test_plain_title_right_before_table_keeps_with_next():
    """12-09 캡스톤: 부호 없는 제목 「지출증빙서류」 이 윗 쪽에, 그 표는 아래 쪽에 — 바로 다음 문단이 표인 짧은 제목도 묶는다."""
    blank = '<hp:p id="7" paraPrIDRef="3" styleIDRef="0"><hp:run charPrIDRef="0"><hp:t/></hp:run></hp:p>'
    sec = (_p("지출증빙서류", 1) + TBL + _p("작성자 :", 2) + blank + TBL + _p("위와 같이 요청하오니 지급하여 주시기 바랍니다", 3) + TBL)
    got, hdr, n = ww.keep_with_next({"Contents/section0.xml": sec}, HDR)
    x = got["Contents/section0.xml"]
    keep_ids = {m.group(1) for m in re.finditer(r'<hh:paraPr\b[^>]*\bid="(\d+)"(?:(?!</hh:paraPr>).)*keepWithNext="1"', hdr, re.S)}
    pp = {m.group(1): m.group(2) for m in re.finditer(r'<hp:p id="(\d+)" paraPrIDRef="(\d+)"', x)}
    assert pp["1"] in keep_ids                                         # 부호 없는 제목 + 바로 뒤 표
    assert pp["2"] not in keep_ids                                     # 「:」 로 끝남 + 빈 줄 사이
    assert pp["3"] not in keep_ids                                     # 문장
    assert pp["10"] not in keep_ids                                    # 표 칸 글
