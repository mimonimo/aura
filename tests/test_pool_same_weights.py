"""부하 나누기는 실제 가중치가 같은 서버끼리만(12-07: 이름만 같은 27B 로 에이전트 걸음이 샘)."""
from zzaimy.generate import llm_pool, model_info


def test_twins_drop_server_with_different_weights(monkeypatch):
    conns = [{"name": "a", "base_url": "http://a/v1", "kind": "vllm", "vision_model": "zw"},
             {"name": "b", "base_url": "http://b/v1", "kind": "vllm", "vision_model": "zw"},
             {"name": "c", "base_url": "http://c/v1", "kind": "vllm", "vision_model": "zw"}]
    roots = {"http://a/v1": "Qwen4-35B-A3B-FP8", "http://b/v1": "Qwen3.8-27B-NVFP4", "http://c/v1": "Qwen4-35B-A3B-FP8"}
    monkeypatch.setattr(model_info, "describe_url", lambda u, m, k="", timeout=4.0: {"name": m, "base": roots[u.rstrip("/")]})
    cfg = {"base_url": "http://a/v1", "model": "zw", "kind": "vllm", "api_key": ""}
    got = llm_pool.twins(cfg, conns, lambda c: "")
    assert [u.rstrip("/") for u in got] == ["http://a/v1", "http://c/v1"]
