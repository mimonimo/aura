"""표 칸 글 정렬 — 긴 글 칸도 왼쪽(양쪽·배분이면 좁은 칸에서 줄이 꺾일 때 「N C S 기 반」처럼 벌어진다, 11-09 결과보고서)."""
import io
import re
import zipfile

from zzaimy.app import webhwp_style as st
from zzaimy.ingest import hwpx_fill as hf


def _doc_with_table(rows):
    from zzaimy.app import webhwp_templates as t
    data = t.build(t.GRANT["budget_change"])
    z = zipfile.ZipFile(io.BytesIO(data))
    sec = z.read("Contents/section0.xml").decode()
    hdr = z.read("Contents/header.xml").decode()
    jpp = re.search(r'<hh:paraPr\b[^>]*\bid="(\d+)"[^>]*>(?:(?!</hh:paraPr>).)*<hh:align horizontal="JUSTIFY"', hdr, re.S).group(1)
    px = hf.table_xml(rows, jpp, "0", 42000, "1", "", 777).replace('<hp:p id="0"', '<hp:p id="424242"', 1)
    sec = sec.replace("</hs:sec>", px + "</hs:sec>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for info in z.infolist():
            body = sec.encode() if info.filename == "Contents/section0.xml" else z.read(info.filename)
            out.writestr(info, body)
    return buf.getvalue()


def _cell_aligns(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    hdr = z.read("Contents/header.xml").decode()
    sec = z.read("Contents/section0.xml").decode()
    align = {m.group(1): m.group(2) for m in re.finditer(
        r'<hh:paraPr\b[^>]*\bid="(\d+)"[^>]*>(?:(?!</hh:paraPr>).)*?<hh:align horizontal="([A-Z_]+)"', hdr, re.S)}
    tbl = sec[sec.index('<hp:p id="424242"'):]
    out = {}
    for tc in re.findall(r"<hp:tc\b.*?</hp:tc>", tbl, re.S):
        text = "".join(re.findall(r"<hp:t>([^<]*)</hp:t>", tc))
        pp = re.search(r'paraPrIDRef="(\d+)"', tc).group(1)
        out[text] = align.get(pp)
    return out


def test_long_text_cells_are_left_not_justified():
    rows = [["프로그램명", "운영 일시", "장소", "주요 내용"],
            ["NCS기반 2급소방안전관리자 특강", "2018. 11. 03.(토) ~ 11. 11.(일)", "[확인 필요]", "소방개론, 소방관계법령 등 NCS 기반 교육"]]
    data = st.apply(_doc_with_table(rows), only_paras={"424242"})
    al = _cell_aligns(data)
    assert al["NCS기반 2급소방안전관리자 특강"] == "LEFT"
    assert al["소방개론, 소방관계법령 등 NCS 기반 교육"] == "LEFT"
    assert al["프로그램명"] == "CENTER"                         # 머리 행은 가운데
    assert not any(v in ("JUSTIFY", "DISTRIBUTE") for v in al.values())


def test_number_into_unit_placeholder_cell_is_refused():
    """글이 「단위」 뿐인 칸에 수를 넣지 않는다 — 머리줄이 표 가운데라 열 머리로는 못 알아봤다(12-27 v4 1227 요청 35: 「단위」→「23.7」, 값이 한 칸씩 밀림)."""
    import pytest
    from zzaimy.app import webhwp_edit_ops as eo
    data = _doc_with_table([["구분", "지표명", "자리", "기준값", "1차년도"], ["핵심", "① 집중도", "단위", "확인 필요", "확인 필요"]])
    n = sec_tables = zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode().count("<hp:tbl ")
    with pytest.raises(eo.EditError, match="단위 칸"):
        eo.table_edit(data, {"table": n, "op": "set_cells", "start": [2, 3], "values": [["23.7"]]})
    out, _ = eo.table_edit(data, {"table": n, "op": "set_cells", "start": [2, 4], "values": [["23.7"]]})
    assert "23.7" in zipfile.ZipFile(io.BytesIO(out)).read("Contents/section0.xml").decode()


def test_bare_number_does_not_overwrite_template_label():
    """양식 이름이 든 칸(「정원 감축 및 학과구조 개편」)을 「①」 만으로 덮지 않는다 — 빈 칸·「확인 필요」 칸엔 넣는다(12-27 v4 1227 요청 40)."""
    import pytest
    from zzaimy.app import webhwp_edit_ops as eo
    data = _doc_with_table([["영역", "과제", "1차년도"], ["정원 감축 및 학과구조 개편", "", "확인 필요"]])
    n = zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode().count("<hp:tbl ")
    with pytest.raises(eo.EditError, match="양식 이름"):
        eo.table_edit(data, {"table": n, "op": "set_cells", "start": [2, 1], "values": [["①"]]})
    out, _ = eo.table_edit(data, {"table": n, "op": "set_cells", "start": [2, 2], "values": [["①"]]})
    assert "①" in zipfile.ZipFile(io.BytesIO(out)).read("Contents/section0.xml").decode()


def test_literal_backslash_n_in_cell_becomes_line_break():
    """모델이 줄바꿈을 글자 「\\n」 으로 보내도 칸에 「\\n」 이 찍히지 않고 칸 줄바꿈이 된다(12-28 v4 1228 요청 25)."""
    from zzaimy.app import webhwp_edit_ops as eo
    data = _doc_with_table([["구분", "내용"], ["정량", ""]])
    n = zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode().count("<hp:tbl ")
    out, _ = eo.table_edit(data, {"table": n, "op": "set_cells", "start": [2, 2],
                                  "values": [["· JA교원 12명 채용\\n· 실습코디네이터 10명 채용"]]})
    sec = zipfile.ZipFile(io.BytesIO(out)).read("Contents/section0.xml").decode()
    assert "\\n" not in sec and "12명 채용" in sec and "코디네이터 10명" in sec
