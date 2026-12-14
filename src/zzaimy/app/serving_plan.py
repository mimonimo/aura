"""계획서 모델 4종이 지금 어디서 어떤 상태로 돌고 있는가 — 계획 대비 실제.

왜 따로 두는가: 모델은 세 곳에 걸쳐 있다. 서빙 서비스(임베딩·리랭커), 생성 서버의 모델 목록
(문서 작업·추출·이미지 판독), 그리고 장비에 놓인 가중치(학습본). 화면마다 다른 곳을 보면
가중치는 있는데 서빙하지 않는 식의 어긋남을 놓치기 쉬워 한 곳에서 모아 본다.

계획(docs/model-plan.md): ①Embed KURE-v1 ②Rerank bge-reranker-v2-m3
③Writer Qwen4-35B-A3B(12-07 27B 에서 교체) ④Extract Writer 공용. 반입 검토·판독은 토르 03 의 Qwen3.8-27B.
학습은 DGX, 서빙은 토르가 맡는다.
"""
from __future__ import annotations

import os
from zzaimy.app.model_tracks import TRACKS

_BASES = {t["key"]: t["base"] for t in TRACKS}

PLAN = [
    {"key": "embed", "name": "①ZZAIMY-Embed", "base": "KURE-v1",
     "role": "문장 임베딩(조밀 검색)", "kind": "service", "env": "ZZAIMY_EMBED_URL"},
    {"key": "rerank", "name": "②ZZAIMY-Rerank", "base": "bge-reranker-v2-m3",
     "role": "후보 재정렬", "kind": "service", "env": "ZZAIMY_RERANK_URL"},
    {"key": "answer", "name": "③ZZAIMY-Writer", "base": _BASES["answer"],
     "role": "문서 작업(채팅·검토·초안)", "kind": "chat"},
    {"key": "extract", "name": "④ZZAIMY-Extract", "base": _BASES["extract"],
     "role": "실적 카드 추출", "kind": "planned",
     "note": "Writer 공용 계획 · 전용 추출 학습본과 평가는 준비 전"},
    {"key": "review", "name": "반입 검토", "base": "Qwen3.8-27B (토르 03)",
     "role": "문서를 들일 때 요약·판정. 이전 Writer 모델이 토르 03 에서 맡음", "kind": "chat"},
    {"key": "vision", "name": "문서 이미지 판독", "base": "Qwen3.8-27B (토르 03, 멀티모달)",
     "role": "스캔·그림에서 글자 읽기(토르 03)", "kind": "chat"},
]


def status(live_models=None) -> list[dict]:
    """계획 한 줄마다 (지금 쓰는 모델, 장비, 상태, 계획과 맞는지)를 채워 돌려준다.

    live_models(cid) 는 연결이 지금 내어 주는 모델 목록을 주는 함수다(화면에서 넘긴다).
    """
    from zzaimy.app import search_serving
    from zzaimy.generate import llm_connections as lc

    serving = {p["key"]: p for p in search_serving.status()}
    roles = {r["role"]: r for r in lc.roles_public()}
    conns = {c["id"]: c for c in lc.list_public()}
    active = next((c for c in conns.values() if c.get("active")), None)
    out = []
    for item in PLAN:
        row = dict(item, model="", where="", ok=False, detail="", matches_plan=False)
        if item["kind"] == "planned":
            row.update(model="", where="", ok=False, detail=item.get("note", ""))
            out.append(row)
            continue
        if item["kind"] == "service":
            part = serving.get(item["key"], {})
            row.update(model=part.get("model", ""), where=part.get("where", ""),
                       ok=bool(part.get("ok")), detail=part.get("detail", ""),
                       fallback_same=part.get("fallback_same", True))
        else:
            r = roles.get(item["key"])
            conn = conns.get(r["id"]) if r and r.get("id") else active
            if conn is not None:
                model = (r.get("model") if r and r.get("id") else "") or conn.get("model") or ""
                names = [m["id"] for m in (live_models(conn["id"]) or {}).get("models", [])] \
                    if live_models else []
                try:                                        # 실제로 올린 가중치 이름(vLLM root) — 서빙 이름(zzaimy-writer)으로는 계획과 맞는지 알 수 없다
                    from zzaimy.generate import model_info as _mi
                    full_ = lc.get(conn["id"]) or {}
                    row["weights"] = (_mi.describe_url(full_.get("base_url", ""), model or "", full_.get("api_key", ""), timeout=2.0) or {}).get("base", "")
                except Exception:
                    row["weights"] = ""
                if row["weights"]:                          # 계획 칸도 지금 연결된 모델로(옛 모델 이름이 남지 않게, 12-14)
                    row["base"] = _mi.short_name(row["weights"]) + (f" ({conn['name']})" if conn.get("name") else "")
                row.update(model=model or "서버 기본", where=conn["name"],
                           ok=bool(names) or bool(conn.get("check_ok")),
                           detail="" if not names or not model or model in names
                                  else "이 서버에 그 모델이 지금 없습니다")
            else:
                row["detail"] = "지정된 서버가 없습니다"
        # 학습본은 이름에 판 번호가 붙는다(zzaimy-embed-v2, zzaimy-rerank-v1). 번호 없는 zzaimy-* 는
        # 베이스에 붙인 서빙 이름이다. 표에 따로 밝히지 않으면 학습본으로 오해하기 쉽다.
        import re as _re

        got_model = row.get("model") or ""
        if got_model.startswith("zzaimy-"):
            row["trained"] = bool(_re.search(r"-v\d+$", got_model))
            row["train_state"] = "학습본" if row["trained"] else "학습 전 베이스"
        base = item["base"].lower().replace("-", "").replace(".", "")
        # 계획과 맞는지는 실제 가중치 이름으로(있으면) — 서빙 이름에 「zzaimy」 가 들면 무조건 맞음으로 치던 것은 모델을 바꿔도 맞다고 보였다(12-07)
        got = (row.get("weights") or row["model"] or "").lower().replace("-", "").replace(".", "").replace(":", "")
        row["matches_plan"] = bool(got) and (base[:8] in got or got[:8] in base
                                             or (not row.get("weights") and "zzaimy" in got))
        out.append(row)
    return out


def training_box() -> str:
    """학습을 맡는 장비 — 계획상 DGX."""
    return os.environ.get("ZZAIMY_TRAIN_HOST", "교내 DGX")
