"""본문 없는 소제목 검사(webhwp_write.empty_heads)와 쓰기 관문(check_body·empty_head_note), 평가 말 줄 빼기(strip_eval_talk)가
소제목만 남기지 않는지 — 12-28 특성화 회차 1229 요청 17 꼴. 시험 글은 그 꼴만 본떠 직접 만든 글이다."""
from zzaimy.app import webhwp_agent as wa
from zzaimy.app import webhwp_write as ww

# 1) 아래 글이 빠지고 바로 형제 2) 가 이어진 글 — 2)·3) 아래에는 본문이 있다
HOLE = """가. 추진배경 및 필요성
1) 사업 기본 조건 및 요구사항
2) 대학 현황 및 구조적 한계
본교는 학과 30개를 운영하나 학과 개편이 사안별로 이루어져 기준이 일관되지 않았음.
3) 전환 동력 및 근거 규정
정원조정 규정에 전략산업 부합성 지표를 더해 표준 절차를 세움."""


def test_flags_head_without_body_among_siblings_with_body():
    assert ww.empty_heads(HOLE) == ["1) 사업 기본 조건 및 요구사항"]


def test_gate_sends_back_with_line():
    why = wa.check_body(HOLE, None, 100000)
    assert why and "본문 없는 소제목" in why and "1) 사업 기본 조건" in why
    assert "빼고" in why and "본문을 쓰거나" in why


def test_gate_passes_when_body_written():
    ok = HOLE.replace("1) 사업 기본 조건 및 요구사항\n", "1) 사업 기본 조건 및 요구사항\n정원 감축 계획을 사업 신청 전에 확정해야 함.\n")
    assert ww.empty_heads(ok) == []
    assert wa.check_body(ok, None, 100000) is None


def test_list_of_short_items_is_fine():
    # 형제가 모두 본문 없는 짧은 목록은 정상
    assert ww.empty_heads("가. 추진 방향\n1) 목적\n2) 대상\n3) 방법\n나. 추진 일정\n일정은 표로 정리함.") == []


def test_minority_with_body_is_fine():
    # 형제 가운데 본문 있는 것이 절반 넘지 않으면 보지 않는다
    assert ww.empty_heads("1) 목적\n2) 대상\n3) 방법\n방법은 설명회로 알림.") == []


def test_table_diagram_and_children_count_as_body():
    text = """1) 추진 체계
| 조직 | 역할 |
|---|---|
| 기획처 | 총괄 |
2) 추진 흐름
```mermaid
flowchart LR
  A --> B
```
3) 세부 과제
가) 학과 개편 기준을 세움.
나) 설명회를 엶.
4) 기대 효과
학과별 자원이 특성화 분야로 모임."""
    assert ww.empty_heads(text) == []


def test_upper_heading_line_after_item_is_body():
    # 「3. 현황」 바로 뒤 「3-1. …」 은 그 아래 제목이다
    text = "1. 여건\n여건을 분석함.\n2. 목표\n목표를 세움.\n3. 현황\n3-1. 참여학과 현황\n학과는 6개임."
    assert ww.empty_heads(text) == []


def test_sentence_item_and_inline_value_are_not_heads():
    text = """1) 사업 목적: 지역 산업 인력 양성
2) 대학 현황
본교는 학과 30개를 운영함.
3) 학과 개편을 마쳤음.
4) 추진 근거
정원조정 규정에 따름."""
    assert ww.empty_heads(text) == []


def test_last_item_at_end_counts():
    text = "1) 현황\n학과 30개를 운영함.\n2) 과제\n개편 기준을 세움.\n3) 기대 효과"
    assert ww.empty_heads(text) == ["3) 기대 효과"]


def test_strip_eval_talk_keeps_line_that_would_orphan_head():
    talk = "사업 기본계획은 정원 감축 계획을 미리 세우도록 요구함."
    text = HOLE.replace("1) 사업 기본 조건 및 요구사항\n", "1) 사업 기본 조건 및 요구사항\n" + talk + "\n")
    got = wa.strip_eval_talk(text)
    assert talk in got                                     # 빼면 소제목만 남으므로 두고, 관문이 막아 모델이 고친다
    why = wa.check_body(got, None, 100000)
    assert why and "평가자에게 하는 말" in why


def test_strip_eval_talk_still_drops_when_head_keeps_body():
    talk = "사업 기본계획은 정원 감축 계획을 미리 세우도록 요구함."
    text = HOLE.replace("1) 사업 기본 조건 및 요구사항\n",
                        "1) 사업 기본 조건 및 요구사항\n" + talk + "\n정원 감축 계획을 신청 전에 확정함.\n")
    got = wa.strip_eval_talk(text)
    assert talk not in got and "정원 감축 계획을 신청 전에 확정함." in got


def test_same_mark_reused_one_level_down_is_not_flagged():
    # 「① 1단계 목표」 아래 「① 정량 목표」 — 같은 부호를 아래 단계에 다시 쓴 것은 아래 항목으로 본다(차례 검사가 따로 본다)
    text = """① 1단계 목표
① 정량 목표: 직무모듈 12개 편성
- 이수 학생 150명
② 추진 일정
- 1차년도 설계, 2차년도 운영
③ 추진 체계
- 학사운영처가 총괄함"""
    assert ww.empty_heads(text) == []
