"""PDF 글자층을 좌표로 다시 세울 때 숫자 사이에 빈칸이 잘못 끼거나 마침표가 빠지지 않는가.

운영 규정 PDF 에서 「부 칙(201 1 .09.29.)」「(2025. 1 1 . 27.)」 처럼 날짜가 갈라져 규정 판 날짜를 잘못 읽었다(12-28).
원인은 글자 사이 간격을 잉크 상자로 잰 것 — 폭이 좁은 「1」 은 잉크가 가늘어 양옆이 비어 보인다. 시험 PDF 는 그 자리에서 만든다
(실물 문서를 저장소에 두지 않는다). 숫자는 한글 글자 묶음과 따로 나중에 써서 규정 PDF 의 글자 흐름을 흉내 낸다.
"""
import pytest

from zzaimy.app.pipeline import _text_by_position

pdfium = pytest.importorskip("pypdfium2")


def _build(path):
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

    try:
        pdfmetrics.registerFont(UnicodeCIDFont("HYSMyeongJo-Medium"))
    except Exception:
        pytest.skip("한글 CID 글꼴 없음")
    k, n, size = "HYSMyeongJo-Medium", "Helvetica", 11
    c = canvas.Canvas(str(path), pagesize=(595, 842))
    later = []                                    # 숫자는 나중에 쓴다(한글 PDF 변환본의 글자 흐름)
    y = 780
    for head, d1, mid, d2, tail in (("제", "18", "조(휴학) 수업일수 ", "1/3", " 이상"),
                                    ("제", "11", "조(복학) 휴학기간 ", "1", "년")):
        x = 60
        c.setFont(k, size)
        c.drawString(x, y, head); x += pdfmetrics.stringWidth(head, k, size)
        later.append((x, y, d1)); x += pdfmetrics.stringWidth(d1, n, size)
        c.drawString(x, y, mid); x += pdfmetrics.stringWidth(mid, k, size)
        later.append((x, y, d2)); x += pdfmetrics.stringWidth(d2, n, size)
        c.drawString(x, y, tail)
        y -= 22
    for head, date, tail in (("부 칙(", "2011.09.29.", ")"), ("개정(", "2025. 11. 27.", ")"), ("시행 ", "2013.01.17", "")):
        c.setFont(k, size)
        c.drawString(60, y, head)
        x = 60 + pdfmetrics.stringWidth(head, k, size)
        later.append((x, y, date))
        c.drawString(x + pdfmetrics.stringWidth(date, n, size), y, tail)
        y -= 22
    # 표 줄 — 이웃한 칸의 수(72 | 110), 1 이 겹친 수, 소수
    c.setFont(k, size)
    c.drawString(60, y, "합계 인원")
    for x, v in ((200, "72"), (226, "110"), (300, "11.0"), (340, "111"), (380, "1 1")):
        later.append((x, y, v))
    y -= 22
    # 칸 제목이 숫자 줄보다 조금 낮게 놓인 표 — 마침표가 제목 줄로 끌려가 「1.5」 가 「15」 가 되면 안 된다
    c.setFont(k, size)
    c.drawString(60, y - 4, "활용수익금")
    for x, v in ((200, "1.5"), (240, "2.5"), (280, "17.0")):
        later.append((x, y, v))
    c.setFont(n, size)
    for x, yy, t in later:
        c.drawString(x, yy, t)
    c.save()


@pytest.fixture()
def lines(tmp_path):
    path = tmp_path / "digits.pdf"
    _build(path)
    doc = pdfium.PdfDocument(str(path))
    try:
        tp = doc[0].get_textpage()
        return _text_by_position(tp).splitlines()
    finally:
        doc.close()


def test_narrow_one_does_not_split_dates(lines):
    text = "\n".join(lines)
    assert "2011.09.29." in text and "201 1" not in text
    assert "2025. 11. 27." in text            # 날짜 안의 진짜 띄어쓰기는 남는다
    assert "2013.01.17" in text
    assert "제11조(복학)" in text and "제18조(휴학)" in text and "1/3 이상" in text


def test_table_columns_stay_apart(lines):
    row = next(ln for ln in lines if ln.startswith("합계"))
    assert row.split()[2:] == ["72", "110", "11.0", "111", "1", "1"]


def test_decimal_point_stays_with_its_number(lines):
    text = "\n".join(lines)
    assert "1.5" in text and "2.5" in text and "17.0" in text
    assert "15 25" not in text
