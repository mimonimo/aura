"""개발 현황과 모델 학습 화면의 공통 계획. 실행 상태는 실시간 조회 — 학습셋은 export.bundle.trainsets(DGX 목록),
학습 진행은 train_monitor(DGX 학습 기록기, 1분마다). 화면의 「지금」은 손으로 적지 않는다."""
UPDATED = "2026-12-07"
TRACKS = (
    {"key": "embed", "name": "ZZAIMY-Embed", "base": "KURE-v1",
     "role": "규정·사업 문서 근거 검색용 임베딩", "method": "대조학습",
     "status": "v2 운영 채택 · 사업 문서 조각 전부 색인(pgvector)",
     "next": "실사용 질문으로 만든 평가 세트로 다시 측정"},
    {"key": "rerank", "name": "ZZAIMY-Rerank", "base": "bge-reranker-v2-m3",
     "role": "검색 후보 재정렬", "method": "목록 단위 순위 학습",
     "status": "v1 운영 채택",
     "next": "현재 문서 기준 재측정·근거 하한 검증"},
    {"key": "answer", "name": "ZZAIMY-Writer", "base": "Qwen4-35B-A3B (FP8 · MoE · MTP)",
     "role": "답·문서 작성 에이전트(토르 02). 검토·서류 종류 판정·이미지 판독은 토르 03 의 Qwen3.8-27B",
     "method": "bf16 LoRA SFT (원본 정밀도 유지, 4비트는 메모리 부족 때 예비)",
     "status": "운영: 오픈 Qwen4-35B-A3B 그대로(12-07 27B 에서 교체, 문맥 172,032). 검색(RAG)·지식그래프(GraphRAG)를 근거로 답한다. "
               "27B 용 SFT v1 은 비교 뒤 채택하지 않음(ADR-0069). 학습셋 틀이 답에 섞여 문서 작업 에이전트가 동작하지 않았다",
     "next": "DGX 의 Qwen4 원본(BF16)으로 v2 학습셋(플랫폼이 실제로 보내는 요청 꼴) 학습 → 같은 비교로 교체 판단"},
    {"key": "extract", "name": "ZZAIMY-Extract", "base": "Qwen4-35B-A3B",
     "role": "Writer 공용 베이스 · 구조화 추출(사업 정보·성과지표)", "method": "형식 강제 + 검수본 SFT",
     "status": "Writer 와 같은 모델로 운영(구조화 출력) · 전용 학습 전",
     "next": "성과지표 정답셋 확보·평가. 4B 는 처리량 문제가 확인될 때만 검토"},
)


# 학습본 운영 판단 — 학습셋·승인 기록 이름의 앞부분 → 결정. 데이터·학습 「학습·평가」 표의 상태 칸이 읽는다.
# 판단은 비교 수치와 ADR 로 정한 사실만 적는다(새 판단은 ADR 을 쓰고 여기에 한 줄).
DECISIONS = {
    "writer-v1": {"label": "학습 완료 · 운영 미채택", "adr": "ADR-0069", "href": "/dev/quality#model-compare", "level": "processing"},
}


def _compare_done() -> bool:
    """운영 모델과의 비교 실행 결과가 하나라도 있는가(모델 비교 화면이 읽는 자리 — data/eval/model_compare, ZZAIMY_MODEL_COMPARE_DIR)."""
    import os
    from pathlib import Path
    env = os.environ.get("ZZAIMY_MODEL_COMPARE_DIR", "").strip()
    base = Path(env) if env else Path(__file__).resolve().parents[3] / "data" / "eval" / "model_compare"
    try:
        return any(d.is_dir() for d in base.iterdir())
    except OSError:
        return False


def live_training(runs: list[dict] | None = None) -> dict:
    """DGX 학습 기록기의 가장 최근 기록 — {text, at, running}. 기록이 없으면 빈 dict.
    학습 상태 화면(/dev/train/run)과 같은 판정(train_monitor)이라 두 화면이 다른 말을 하지 않는다."""
    import time as _t
    from zzaimy.app import train_monitor as tm
    try:
        rs = runs if runs is not None else tm.runs()
        cur = tm.load(rs[0]["name"]) if rs else None
    except OSError:
        return {}
    if not cur:
        return {}
    st, loss = cur["status"], cur["loss"]
    prog = st.get("progress") or {}
    at = _t.strftime("%m-%d %H:%M", _t.localtime(cur["mtime"]))
    stale = st.get("running") and _t.time() - cur["mtime"] > 10 * 60
    if st.get("running") and not stale:
        head = f"SFT 학습 중 · {prog.get('step', '?')}/{prog.get('total', '?')}단계"
        if prog.get("remain"):
            head += f" · 남은 시간 약 {prog['remain']}"
    elif st.get("finished_ok"):
        # 비교 결과(모델 비교 화면의 결과 파일)가 이미 있으면 「비교 차례」 가 아니다 — 끝난 일을 할 일처럼 보이지 않게
        head = "SFT 학습 마침 · " + ("비교 끝, 운영 미채택(품질·성능 › 모델 비교)" if _compare_done() else "학습 전후 비교 차례")
    elif stale:
        head = f"SFT 기록이 {int((_t.time() - cur['mtime']) // 60)}분째 멈춤. 학습 상태 확인 필요"
    else:
        head = f"SFT 멈춤 · {prog.get('step', '?')}/{prog.get('total', '?')}단계(중간 저장에서 이어 돌릴 수 있음)"
    if len(loss) >= 2:
        head += f" · 손실 {loss[0]['loss']:.3f} → {loss[-1]['loss']:.3f}"
    return {"text": head, "at": at, "running": bool(st.get("running")) and not stale}


def learning_now(sets: list[dict] | None = None) -> dict[str, str]:
    """학습·평가 순서의 「지금」 — DGX 학습 폴더 목록(export.bundle.trainsets, 최근 준비 폴더만)에서 읽는다. 손으로 적지 않는다."""
    if sets is None:
        from zzaimy.export.bundle import trainsets
        sets = trainsets()
    rel = next((t for t in sets if t.get("kind") == "release"), None)
    st = next((t for t in sets if t.get("kind") == "staging"), None)
    base = next((t for t in sets if t.get("kind") == "baseline"), None)
    if not sets:
        return {"data": "DGX 학습 폴더 목록을 아직 받지 못함", "eval": "—", "train": "—"}
    data = (f"{st['name']} · {st['status_label']} · {st['summary']}" if st else "학습셋 없음")
    if rel and rel.get("hold_reason"):
        data += f" · 보류: {rel['hold_reason'][:80]}"
    ev = f"학습 전 측정 {base['summary']} ({base['status_label']})" if base else "학습 전 측정 없음"
    train = (rel or {}).get("training_label") or "학습 시작 전"
    if rel:
        train = f"{rel['status_label']} · {train}"
    live = live_training()
    if live:                                     # 학습 진행은 학습 기록기(1분)가 정답 — 학습셋 목록의 상태보다 앞선다
        train = f"{live['text']} ({live['at']} 기록)"
    return {"data": data, "eval": ev, "train": train, "live": live.get("text", ""), "live_at": live.get("at", "")}
