"""지침 문서를 주어로 그 요구를 풀어 쓴 줄 — 사이에 명사구가 낀 꼴도 막는다(12-28 v4 1229 요청 19)."""
from zzaimy.app.webhwp_agent import _EVAL_TALK


def test_guideline_subject_with_noun_phrase_between():
    bad = ['기본계획 선정 지표(안) 평가 영역 2.1「정원감축 및 학과구조 개편 계획의 적절성」은 세부 내용으로 "구성원 의견수렴"을 명시하고 있음.',
           '또한 기본계획 특성화 방향은 "구성원 의견 수렴을 거쳐 설정"을 요구하고 있음']
    ok = ['기본계획에 따라 본교는 정원 감축 계획을 제시함', '기본계획 3% 기준을 넘는 감축률을 달성함',
          '기본계획 추진전략 1과 대응함. 본교는 이를 명시함', '기본계획 및 대학 발전계획에 근거하여 본교는 목표를 명시함']
    assert all(_EVAL_TALK.search(t) for t in bad)
    assert not any(_EVAL_TALK.search(t) for t in ok)
