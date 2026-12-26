from zzaimy.app.responder import strip_plan_preamble as f


def test_memo_before_rule_line_is_dropped():
    """답 앞 메모 + 「---」 를 뗀다(12-27 규정 QA 전수조사: 「…확인 wanting.」 메모가 답에 섞임)."""
    memo = "신규 연구원과 기존 학생의 안전교육 시간을 확인 wanting.\n\n규정 제10조: 신규 8시간 이상, 변경 2시간 이상.\n\n---\n\n"
    body = "**결론부터:** 신규 연구원은 **8시간 이상**, 내용이 바뀐 기존 학생은 **2시간 이상**입니다.\n\n1. 근거는 규정 제10조 제1항입니다."
    assert f(memo + body) == body
    assert f("---\n\n" + body) == body


def test_answer_with_trailing_reference_rule_is_kept():
    """답 뒤 참고를 가로줄로 나눈 글, 앞이 꾸민 답인 글은 그대로."""
    t = "**결론:** 자가운전보조비는 매월 25일에 지급합니다. 근거는 지급 규정 제3조입니다.\n\n---\n\n참고: 제3조"
    assert f(t) == t
    assert f("가로줄 없는 답입니다.") == "가로줄 없는 답입니다."
