"""수치 관문 속도 회귀(12-08) — 작업본 글(form_text)은 문서 전체가 한 줄이고 「 | 」 로 이은 표 칸이 섞여 있어 표 줄로 읽힌다.
숫자마다 그 줄 전체의 낱말을 다시 뽑던 것이 문서 크기의 제곱으로 늘어, 큰 사업계획서에서 hwp_write 한 번의 관문이 4~5분이었다.
줄 단위 낱말은 줄마다 한 번만 셈하고, 같은 근거 글이 두 번 오면 한 번만 본다. 판정은 예전과 같아야 한다."""
import time

from zzaimy.verify import numbers as nb
from zzaimy.verify.numbers import mask_unsupported


def _one_line_doc(rows: int) -> str:
    # 표 칸·문장이 섞인 한 줄 — 작업본 글(form_text) 꼴
    parts = []
    for i in range(rows):
        parts.append(f"과정{i % 97}운영 | 참여 학생 {i % 9 + 2}명 | 교과목 {i % 7 + 2}개 | 예산 {1000 + i}천원 | 추진 단계 {i % 4 + 2}회")
    return " ".join(parts)


def test_one_line_document_gate_is_linear():
    doc = _one_line_doc(1500)                               # 숫자 약 7,500개 · 약 12만 자
    draft = "1) 참여 학생 5명이 교과목 3개를 이수함\n2) 추진 단계 4회 점검\n3) 지역 연계 7명"
    t = time.monotonic()
    out = mask_unsupported(draft, [doc, doc], context=True)
    took = time.monotonic() - t
    assert took < 10, f"관문 {took:.1f}초 — 줄 낱말을 숫자마다 다시 뽑고 있다"
    assert out[1] == [] or all(isinstance(x, str) for x in out[1])


def test_line_memo_gives_same_words_as_without():
    text = "구분 | 2026 | 비고\n참여 학생 | 12명 | 진로 상담 2회\n교과목: 운영 3개, 개발 2개 과정에서"
    for m in nb._NUM_UNIT.finditer(text):
        unit = nb._counter_at(text, m.end())
        memo: dict = {}
        a = nb._near_words(text, m.start(), m.end(), unit)
        b = nb._near_words(text, m.start(), m.end(), unit, memo=memo)
        c = nb._near_words(text, m.start(), m.end(), unit, memo=memo)   # 두 번째는 줄 기억에서
        assert a == b == c


def test_duplicate_evidence_same_verdict():
    ev = "봉사 동아리 4명 운영 | 진로 캠프 2회"
    for draft in ("봉사 동아리 4명", "참여 인원 4명", "진로 캠프 2회 운영", "진로 캠프 3회"):
        assert mask_unsupported(draft, [ev], context=True) == mask_unsupported(draft, [ev, ev], context=True)
