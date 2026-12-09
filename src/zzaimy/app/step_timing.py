"""걸음 안 단계별 시간 — 도구 실행(run_s) 하나가 어디서 오래 걸렸는지 걸음 기록에 남긴다(12-08).

v4 시험에서 hwp_write 한 번이 3~5분, delegate_section 이 수십 분 걸렸는데 기록에는 run_s 하나뿐이라 관문·채우기·저장·서브 호출 가운데
어디인지 몰랐다. 에이전트 걸음(doc_agent)이 begin() 으로 그릇을 열고, 도구 안에서 `with stage("관문"):` 처럼 감싼 자리의 시간을
더한다. 그릇이 없으면(시험·다른 호출부) 아무것도 하지 않는다. 서브 호출 스레드는 문맥을 복사해 가므로 같은 그릇에 더한다."""
from __future__ import annotations

import contextvars
import threading
import time
from contextlib import contextmanager

_CUR: contextvars.ContextVar[dict | None] = contextvars.ContextVar("zz_step_timing", default=None)
_LOCK = threading.Lock()
_clock = time.monotonic                     # 시험이 바꿔 끼울 수 있게(전역 time 을 건드리지 않고)


def begin() -> contextvars.Token:
    """이 걸음의 그릇을 연다 — 돌려받은 표는 end() 에 준다."""
    return _CUR.set({})


def end(token: contextvars.Token) -> dict[str, float]:
    """그릇을 닫고 단계별 초(소수 한 자리, 0.1초 미만은 뺀다)."""
    got = _CUR.get() or {}
    _CUR.reset(token)
    return {k: round(v, 1) for k, v in got.items() if v >= 0.1}


def add(name: str, value: float) -> None:
    """감싸지 않고 값만 더한다 — 모델 호출 수·생성 토큰처럼 시간이 아닌 셈(그릇이 없으면 아무것도 하지 않는다)."""
    box = _CUR.get()
    if box is None:
        return
    with _LOCK:
        box[name] = box.get(name, 0.0) + float(value)


@contextmanager
def stage(name: str):
    """감싼 자리의 시간을 그 이름에 더한다(같은 이름이 여러 번이면 합)."""
    box = _CUR.get()
    if box is None:
        yield
        return
    t0 = _clock()
    try:
        yield
    finally:
        dt = _clock() - t0
        with _LOCK:
            box[name] = box.get(name, 0.0) + dt
