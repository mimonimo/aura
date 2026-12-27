from zzaimy.app.main import _plan_label


def test_plan_count_kept_outside_title_brackets():
    """도식 계획 후보에서 셈은 《》 밖, 자료 제목은 자르지 않고 하나씩 《》 에 — 모델이 셈 섞인 잘린 글을 문서 이름으로 넘겨
    읽지 못했다(12-28 v4 1228 요청 30)."""
    t = "계획 7개 중 4개 · 메모 Ⅰ 1.3. 특성화 분야 및 특성화 학과 선정의 타당성, 자료 Ⅰ 1.3. 특성화 분야"
    out = _plan_label(t)
    assert out.startswith("계획 7개 중 4개 《")
    assert "《메모 Ⅰ 1.3. 특성화 분야 및 특성화 학과 선정의 타당성》" in out and "《자료 Ⅰ 1.3. 특성화 분야》" in out
    assert _plan_label("메모 Ⅱ 2.1. 과제1") == "《메모 Ⅱ 2.1. 과제1》"
