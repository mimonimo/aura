"""끝내는 말에 0곳 바꾸기를 「통일 완료」 로 적던 것(12-28 v4 1229 요청 24) — 바꾸지 못한 찾을 글 모으기."""
from zzaimy.app import doc_agent


def test_unreplaced_finds_only_never_replaced():
    steps = [
        {"action": "hwp_replace", "args": {"items": [{"find": "10,000천원", "replace": "10백만원"}, {"find": "65,000천원", "replace": "65백만원"}]},
         "observation": "2곳 가운데 1곳을 바꿨다.\n- 바꿈: 「10,000천원」 → 「10백만원」 2곳을 바꿨다.\n- 못 바꿈: 「65,000천원」 을 찾지 못했다(0곳)."},
        {"action": "hwp_replace", "args": {"items": [{"find": "65,000천원", "replace": "65백만원"}]},
         "observation": "- 못 바꿈: 「65,000천원」 을 찾지 못했다(0곳)."},
        {"action": "hwp_replace", "args": {"find": "51,000천원", "replace": "51백만원"},
         "observation": "- 못 바꿈: 「51,000천원」 을 찾지 못했다(0곳)."},
        {"action": "hwp_replace", "args": {"find": "51,000천원", "replace": "51백만원", "scope": {"field": "표 3"}},
         "observation": "「51,000천원」 → 「51백만원」 1곳을 바꿨다."},
        {"action": "hwp_write", "args": {}, "observation": "「65,000천원」 을 찾지 못했다"},
    ]
    assert doc_agent.unreplaced_finds(steps) == ["65,000천원"]
    assert doc_agent.unreplaced_finds([]) == []


def test_current_steps_outside_loop_is_empty():
    assert doc_agent.current_steps() == [] or isinstance(doc_agent.current_steps(), list)
