"""울타리 정보 자리에 갈래 낱말을 쓴 도식(「```위계:」)도 그림 블록으로 (v4 1230 Ⅲ 1.1)."""
from zzaimy.app import webhwp_agent as wa
from zzaimy.app import doc_review as dr


def test_kind_word_fence_becomes_diagram_block():
    lines = ["다. 사업 조직도", "```위계:", "- 총장", "- 사업단", "  - 지원팀", "```", "라. 운영 규정"]
    out = wa._fence_diagrams(lines)
    assert "```도식" in out and "```위계:" not in out
    assert out[out.index("```도식") + 1].startswith("위계:")


def test_plain_code_fence_untouched():
    lines = ["```python", "x: 1", "```"]
    assert wa._fence_diagrams(lines)[0] == "```python"


def test_leftover_fence_line_is_flagged():
    assert dr.raw_spec_lines(["본문", "```위계:", "- 총장"]) == ["```위계:"]
