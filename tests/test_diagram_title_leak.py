"""도식 글이 본문에 남지 않게(12-28 v4 1229 요청 31·37): 울타리 앞 「- 제목: …」 줄은 도식 안으로,
들여쓴 조직 항목을 단 「위계: …」 한 줄도 도식으로. 개조식 「단계: …」 + 평평한 목록은 글 그대로."""
from zzaimy.app.webhwp_agent import tidy_lines


def test_title_line_before_fence_moves_inside():
    t = tidy_lines("1) 대상은 4개임\n\n- 제목: 대상별 체계\n```도식\n열: 구성원\n- 교수회 | 보고\n```\n2) 다음")
    assert "- 제목:" not in t
    assert "```도식\n제목: 대상별 체계\n열: 구성원" in t


def test_tree_with_one_kind_line_is_fenced():
    t = tidy_lines("9) 위계 구조는 다음과 같음\n위계: 전담조직 체계\n- 총장\n  - 혁신위원회\n  - 산학협력단\n10) 다음")
    assert "```도식\n위계: 전담조직 체계\n- 총장" in t and t.rstrip().endswith("10) 다음")


def test_flat_step_list_stays_text():
    src = "1) 단계는 다음과 같음\n단계: 추진 순서\n- 계획\n- 실행\n- 점검"
    assert "```" not in tidy_lines(src)
