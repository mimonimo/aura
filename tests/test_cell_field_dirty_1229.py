"""표 칸 누름틀에 값을 넣으면 채운 상태(dirty="1")로 — 12-29 v4 1230 요청 34.
set_cells 가 값을 누름틀 안에 넣고도 dirty="0" 으로 둬 편집기가 안내문을 값 앞에 띄워 칸이 「안내문+값」 꼴이 됐다.
누름틀 없는 칸·이미 채운 누름틀은 예전과 같다."""
from __future__ import annotations

import io
import re
import zipfile

from zzaimy.app import webhwp_edit_ops as eo
from zzaimy.app import webhwp_fields as wf
from zzaimy.app import webhwp_write as ww

GUIDE = "가상 지표의 목표값을 이루기 위한 방법을 작성"


def _field(bid: int, name: str, dirty: str, inner: str) -> str:
    return (f'<hp:ctrl><hp:fieldBegin id="{bid}" type="CLICK_HERE" name="{name}" editable="1" dirty="{dirty}" zorder="-1" fieldid="{bid + 1}">'
            f'<hp:parameters cnt="2" name=""><hp:integerParam name="Prop">9</hp:integerParam>'
            f'<hp:stringParam name="Direction">{GUIDE}</hp:stringParam></hp:parameters></hp:fieldBegin></hp:ctrl>'
            f'{inner}<hp:ctrl><hp:fieldEnd beginIDRef="{bid}" fieldid="{bid + 1}"/></hp:ctrl>')


def _p(inner: str, pid: int) -> str:
    return (f'<hp:p id="{pid}" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
            f'<hp:run charPrIDRef="0">{inner}</hp:run></hp:p>')


def _tc(r: int, c: int, inner: str, pid: int) -> str:
    return (f'<hp:tc name="" header="0" hasMargin="0" protect="0" editable="0" dirty="0" borderFillIDRef="1">'
            f'<hp:subList id="">{_p(inner, pid)}</hp:subList><hp:cellAddr colAddr="{c}" rowAddr="{r}"/>'
            f'<hp:cellSpan colSpan="1" rowSpan="1"/><hp:cellSz width="10000" height="1000"/></hp:tc>')


def _hwpx(section: str) -> bytes:
    from hwpx import HwpxDocument
    base = HwpxDocument.new().to_bytes()
    zin = zipfile.ZipFile(io.BytesIO(base))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for info in zin.infolist():
            body = zin.read(info.filename)
            if info.filename == "Contents/section0.xml":
                body = re.sub(r"(<hs:sec\b[^>]*>)", r"\1" + section, body.decode(), count=1).encode()
            z.writestr(info, body)
    return buf.getvalue()


# 1행: 라벨 | 안 채운 누름틀(빈 글) / 2행: 라벨 | 안내문을 글로 품은 안 채운 누름틀 / 3행: 라벨 | 이미 채운 누름틀 / 4행: 라벨 | 누름틀 없는 칸
ROWS = [
    ("달성 전략", _field(500, "칸:달성 전략", "0", "<hp:t></hp:t>")),
    ("기대효과", _field(510, "칸:기대효과", "0", f"<hp:t>{GUIDE}</hp:t>")),
    ("산출식", _field(520, "칸:산출식", "1", "<hp:t>이전 값</hp:t>")),
    ("비고", "<hp:t>옛 글</hp:t>"),
]
TRS = "".join(f"<hp:tr>{_tc(i, 0, f'<hp:t>{lab}</hp:t>', 100 + i * 10)}{_tc(i, 1, val, 101 + i * 10)}</hp:tr>"
              for i, (lab, val) in enumerate(ROWS))
DOC = _p(f'<hp:tbl id="900" rowCnt="4" colCnt="2">{TRS}</hp:tbl>', 1)


def _sec(data: bytes) -> str:
    return zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode()


def _begin(x: str, name: str) -> str:
    return re.search(rf'<hp:fieldBegin\b[^>]*name="{re.escape(name)}"[^>]*>', x).group(0)


def test_mark_filled_only_unfilled_click_here_with_value():
    b0 = '<hp:fieldBegin id="1" type="CLICK_HERE" name="칸:가" editable="1" dirty="0" zorder="-1" fieldid="2">'
    assert 'dirty="1"' in wf.mark_filled(b0, "값")
    assert wf.mark_filled(b0, "  ") == b0 and wf.mark_filled(b0, None) == b0       # 빈 값은 그대로(안내문이 다시 보이게)
    memo = b0.replace("CLICK_HERE", "MEMO")
    assert wf.mark_filled(memo, "값") == memo
    b1 = b0.replace('dirty="0"', 'dirty="1"')
    assert wf.mark_filled(b1, "값") == b1


def test_set_cells_into_unfilled_field_marks_filled_and_reads_as_value():
    data = _hwpx(DOC)
    out, _msg = eo.table_edit(data, {"table": 1, "op": "set_cells", "start": [1, 2], "values": [["① 1차년도: 가\n② 2차년도: 나"]],
                                     "overwrite": True})
    x = _sec(out)
    assert 'dirty="1"' in _begin(x, "칸:달성 전략")
    vals = ww.field_values(out)
    assert vals["칸:달성 전략"].replace("\n", "") == "① 1차년도: 가② 2차년도: 나"
    assert GUIDE not in vals["칸:달성 전략"]
    # 값은 누름틀 끝 앞에 — 누름틀 뒤에 붙지 않았다
    cell = x[x.find('name="칸:달성 전략"'):]
    assert cell.find("② 2차년도: 나") < cell.find('<hp:fieldEnd beginIDRef="500"')


def test_set_cells_replaces_guide_text_inside_field():
    out, _ = eo.table_edit(_hwpx(DOC), {"table": 1, "op": "set_cells", "start": [2, 2], "values": [["새 기대효과"]], "overwrite": True})
    x = _sec(out)
    assert 'dirty="1"' in _begin(x, "칸:기대효과")
    assert ww.field_values(out)["칸:기대효과"] == "새 기대효과"
    assert f"<hp:t>{GUIDE}" not in x


def test_filled_field_and_plain_cell_unchanged_behavior():
    data = _hwpx(DOC)
    out, _ = eo.table_edit(data, {"table": 1, "op": "set_cells", "start": [3, 2], "values": [["고친 산출식"], ["새 비고"]], "overwrite": True})
    x = _sec(out)
    assert _begin(x, "칸:산출식") == _begin(_sec(data), "칸:산출식")           # 이미 채운 누름틀 — 여는 조각 그대로
    assert ww.field_values(out)["칸:산출식"] == "고친 산출식"
    assert "새 비고" in x and "옛 글" not in x
    # 손대지 않은 칸의 누름틀은 dirty="0" 그대로
    assert 'dirty="0"' in _begin(x, "칸:달성 전략") and 'dirty="0"' in _begin(x, "칸:기대효과")


def test_set_cells_empty_value_keeps_unfilled():
    out, _ = eo.table_edit(_hwpx(DOC), {"table": 1, "op": "set_cells", "start": [1, 2], "values": [[""]], "overwrite": True})
    assert 'dirty="0"' in _begin(_sec(out), "칸:달성 전략")


def test_set_fields_marks_filled_too():
    out, done = ww.set_fields(_hwpx(DOC), {"칸:달성 전략": "필드로 넣은 값", "칸:기대효과": ""})
    x = _sec(out)
    assert "칸:달성 전략" in done and 'dirty="1"' in _begin(x, "칸:달성 전략")
    assert 'dirty="0"' in _begin(x, "칸:기대효과")
