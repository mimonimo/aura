from zzaimy.app.pipeline import _displaced_runs, page_text


class _TP:
    """글자층 흉내 — 흐름 순서(stream)와 글자 상자(x, 줄). 숫자·괄호를 줄 끝 묶음으로 나중에 쓰는 PDF 를 흉내 낸다."""

    def __init__(self, lines, stream_order):
        self.chars = []                                   # (글자, 왼, 아래, 오른, 위)
        for li, text in enumerate(lines):
            y = 800 - li * 20
            x = 50.0
            for ch in text:
                if ch == " ":
                    x += 4
                    continue
                self.chars.append((ch, x, y, x + 10, y + 10))
                x += 10.5
        self.order = stream_order(self.chars)

    def count_chars(self):
        return len(self.order)

    def get_text_range(self, i=None, n=None):
        if i is None:
            out, last_y = [], None
            for c in self.order:
                if last_y is not None and c[2] != last_y:
                    out.append("\n")
                out.append(c[0])
                last_y = c[2]
            return " ".join("".join(out).split(" "))
        return self.order[i][0]

    def get_charbox(self, i):
        return self.order[i][1:]


def _digits_last(chars):
    by_line = {}
    for c in chars:
        by_line.setdefault(c[2], []).append(c)
    out = []
    for y in sorted(by_line, reverse=True):
        cs = by_line[y]
        main = [c for c in cs if not (c[0].isdigit() or c[0] in "()/①,")]
        tail = [c for c in cs if c not in main]
        out += main + [(" ", 0, y, 0, y)] + [x for t in tail for x in (t, (" ", 0, y, 0, y))]
    return out


def test_displaced_digit_runs_are_rebuilt_by_position():
    """숫자·괄호가 줄 끝으로 밀린 쪽은 좌표로 다시 세운다(12-27 규정 QA: 「제 조 휴학 … 18 ( ) , 1/3 ①」)."""
    lines = ["제18조(휴학) ① 수업일수 1/3 이상", "제19조(복학) ① 휴학기간 1년", "제20조(자퇴) ① 자퇴원 제출", "제21조(제적) ① 등록 미필"]
    tp = _TP(lines, _digits_last)
    raw = tp.get_text_range()
    assert _displaced_runs(raw) >= 3
    out = page_text(tp)
    assert "제18조(휴학) ① 수업일수 1/3 이상" in out and "제21조(제적)" in out


def test_normal_page_keeps_stream_order():
    tp = _TP(["가나다 라마", "바사 아자차"], lambda cs: cs)
    assert page_text(tp) == tp.get_text_range()
