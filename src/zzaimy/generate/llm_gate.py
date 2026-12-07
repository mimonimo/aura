"""모델 호출 동시 개수 문 — 여러 담당자가 한꺼번에 요청해 서빙 장비(토르 2대)에 수십 건이 몰리면 호출마다 느려져
제한 시간(ZZAIMY_LLM_TIMEOUT)을 넘겨 실패가 번진다. 동시에 나가는 호출 수를 ZZAIMY_LLM_SLOTS(기본 16)로 두고,
넘는 호출은 차례를 기다린다. 기다리는 수(waiting)는 화면이 「모델 대기 중 · 앞에 N건」으로 보인다(11-10)."""
from __future__ import annotations

import contextlib
import contextvars
import os
import threading

_SLOTS = max(1, int(os.environ.get("ZZAIMY_LLM_SLOTS", "16") or 16))
_sem = threading.BoundedSemaphore(_SLOTS)
_lock = threading.Lock()
_state = {"waiting": 0, "running": 0}


def waiting() -> int:
    return _state["waiting"]


def running() -> int:
    return _state["running"]


@contextlib.contextmanager
def slot():
    """호출 하나가 문을 지나는 동안 — 빈자리가 없으면 기다린다(기다리는 수를 센다)."""
    with _lock:
        _state["waiting"] += 1
    try:
        _sem.acquire()
    finally:
        with _lock:
            _state["waiting"] -= 1
    with _lock:
        _state["running"] += 1
    try:
        yield
    finally:
        with _lock:
            _state["running"] -= 1
        _sem.release()


# 우선순위 — 담당자가 기다리는 대화·문서 작성(0)이 뒤에서 도는 반입 검토·정체 읽기·자동 분류(10)보다 먼저 서버에서 처리되게.
# 12-07: 판독·검토도 토르 02(Qwen4) 한 대로 모으자 자료 84개 반입 검토가 GPU 읽기를 차지해 에이전트 첫 걸음이 5분 기다렸다.
# 서버가 우선순위 스케줄(vLLM --scheduling-policy priority)일 때만 보낸다 — ZZAIMY_LLM_PRIORITY=1(그 밖에는 보내지 않는다)
_prio: contextvars.ContextVar[int] = contextvars.ContextVar("llm_priority", default=0)


def priority() -> int:
    return _prio.get()


@contextlib.contextmanager
def background(level: int = 10):
    """이 안의 모델 호출은 뒤로 미뤄도 되는 일(반입 검토 등) — 큰 수일수록 늦게."""
    tok = _prio.set(int(level))
    try:
        yield
    finally:
        _prio.reset(tok)


def priority_on() -> bool:
    return os.environ.get("ZZAIMY_LLM_PRIORITY", "0") == "1"
