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
