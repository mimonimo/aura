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
    assert items == [("text", "앞 글"), ("table", [["단계", "내용"], ["① 점검", "월 1회 a｜b"]]), ("text", "뒤 글")]


def test_record_with_diagram_matches_document_text():
    rec = "가. 체계\n본문.\n```도식\n총장\n↓\n단장\n```\n| a | b |\n|---|---|\n| 1 | 2 |\n끝."
    doc = "가. 체계\n본문.\n| 총장 |\n|---|\n| ↓ |\n| 단장 |\n| a | b |\n|---|---|\n| 1 | 2 |\n끝."
    assert _flat_text(rec) == _flat_text(doc)
    assert _flat_text(rec + "\n사람이 덧붙인 문장.") != _flat_text(doc)
