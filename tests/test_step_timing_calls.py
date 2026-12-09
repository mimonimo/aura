"""걸음 기록의 모델 호출 셈(step_timing.add) — 그릇이 있을 때만 더한다(12-09)."""
from zzaimy.app import step_timing as st


def test_add_sums_into_open_box():
    tok = st.begin()
    st.add("모델 · 호출 수", 1)
    st.add("모델 · 호출 수", 1)
    st.add("모델 · 생성 토큰", 1500)
    got = st.end(tok)
    assert got["모델 · 호출 수"] == 2
    assert got["모델 · 생성 토큰"] == 1500


def test_add_without_box_is_noop():
    st.add("모델 · 호출 수", 1)          # 그릇 없음 — 아무 일도 없어야 한다
