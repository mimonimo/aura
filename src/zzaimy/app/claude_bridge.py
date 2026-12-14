"""내 Claude 구독 연결 — 계정마다 자기 PC 의 Claude Code(구독 로그인)로 자기 요청을 처리한다(12-10 사용자 요청).

각 교직원이 자기 PC 에서 연결 프로그램(scripts/aura_claude_bridge.py)을 띄우면, 프로그램이 플랫폼에 먼저 접속해 그 계정의 일감만
가져가 그 PC 에 로그인된 Claude Code(`claude -p`)로 답을 만들어 돌려준다. 운영 서버가 개인 PC 로 접속하지 않는다(방화벽·VPN 무관).

- 열쇠: 설정 화면에서 계정마다 만든다. 화면에 한 번만 보이고 서버에는 해시만 둔다(settings 「claude_bridge:{계정}」).
- 범위: 메인(에이전트 걸음·답변) / 서브(절 맡기기 작성자) / 둘 다. 요청을 보낸 사람(질문의 by)이 연결을 켰고 연결이 살아 있을 때만.
  배경 작업(반입·학습)은 보낸 사람이 없어 보내지 않는다 — 남의 구독을 쓰지 않는다.
- 끊기면: 일감을 기다리다 시간이 지나거나 연결이 오류를 돌려주면 지금처럼 교내 모델로 처리한다(답이 멈추지 않게).
- 앱은 한 프로세스(python -m zzaimy.app.main)라 줄·결과는 메모리에 둔다.
"""
from __future__ import annotations

import contextvars
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from types import SimpleNamespace

SCOPES = ("off", "sub", "main", "all")
SCOPE_LABEL = {"off": "기본 서버", "sub": "내 Claude · 절 쓰기", "main": "내 Claude · 대화와 작업 진행", "all": "내 Claude · 전부"}
MODELS = {"": "Claude Code 기본", "opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku"}   # claude --model 별칭
ALIVE_S = 75                    # 마지막 일감 묻기 뒤 이만큼 안에 다시 물었으면 살아 있다(연결 프로그램은 25초 길게 묻기)
WAIT_S = float(900)             # 한 호출 답 기다리는 최대 초 — 넘으면 교내 모델로
PICKUP_S = 20.0                 # 일감을 아무도 가져가지 않으면 이만큼 뒤 교내 모델로(연결이 막 끊긴 때)
MAX_RESULT = 2 * 1024 * 1024    # 돌려받는 글 상한
MAX_QUEUE = 16                  # 계정마다 쌓이는 일감 상한

USER: contextvars.ContextVar[str] = contextvars.ContextVar("claude_bridge_user", default="")

_lock = threading.Lock()
_seen: dict[str, float] = {}                    # 계정 → 마지막 일감 묻기(monotonic)
_queues: dict[str, deque] = {}                  # 계정 → 기다리는 일감
_cond = threading.Condition(_lock)
_jobs: dict[str, dict] = {}                     # 일감 번호 → {user, event, result, taken}


def _key(user: str) -> str:
    return f"claude_bridge:{user}"


def load(db, user: str) -> dict:
    try:
        v = json.loads(db.get_setting(_key(user), "") or "{}")
    except ValueError:
        v = {}
    v = v if isinstance(v, dict) else {}
    if v.get("scope") not in SCOPES:
        v["scope"] = "off"
    return v


def _save(db, user: str, v: dict) -> None:
    db.set_setting(_key(user), json.dumps(v, ensure_ascii=False))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token(db, user: str) -> str:
    """열쇠를 새로 만든다(옛 열쇠는 무효). 돌려준 글은 화면에 한 번만 보인다."""
    tok = "aura-cb-" + secrets.token_urlsafe(32)
    v = load(db, user)
    v.update({"token": _hash(tok), "created": time.strftime("%Y-%m-%d %H:%M")})
    if v.get("scope") == "off":
        v["scope"] = "sub"
    _save(db, user, v)
    return tok


def revoke(db, user: str) -> None:
    v = load(db, user)
    v.pop("token", None)
    v["scope"] = "off"
    _save(db, user, v)
    with _lock:
        _seen.pop(user, None)


def set_scope(db, user: str, scope: str, model: str | None = None) -> None:
    v = load(db, user)
    v["scope"] = scope if scope in SCOPES else "off"
    if model is not None:
        v["model"] = model if model in MODELS else ""
    _save(db, user, v)


def user_of_token(db, token: str, users) -> str | None:
    """열쇠의 계정 — 맞는 계정이 없으면 None. 해시끼리 시간 일정한 비교."""
    if not token or not token.startswith("aura-cb-") or len(token) > 200:
        return None
    h = _hash(token)
    for u in users:
        t = load(db, u).get("token")
        if t and hmac.compare_digest(str(t), h):
            return u
    return None


def alive(user: str) -> bool:
    with _lock:
        t = _seen.get(user)
    return t is not None and time.monotonic() - t < ALIVE_S


def status(db, user: str) -> dict:
    v = load(db, user)
    try:                                          # 기본 서버 — 관리자가 연결해 둔 기본 연결의 모델 이름
        from zzaimy.generate import model_config
        cur = model_config.current()
        default = str(cur.get("model") or cur.get("name") or "") if cur.get("configured") else ""
    except Exception:
        default = ""
    return {"has_token": bool(v.get("token")), "created": v.get("created", ""), "scope": v["scope"],
            "scope_label": SCOPE_LABEL[v["scope"]], "alive": alive(user), "scopes": SCOPE_LABEL,
            "model": v.get("model", "") if v.get("model", "") in MODELS else "", "models": MODELS, "default_model": default}


@contextmanager
def acting_as(user: str):
    """이 블록의 모델 호출은 user 가 보낸 요청이다(답 만들기 한 번)."""
    tok = USER.set(user or "")
    try:
        yield
    finally:
        USER.reset(tok)


def _wants(scope: str, label: str) -> bool:
    sub = str(label or "").startswith("서브")
    return scope == "all" or (scope == "sub" and sub) or (scope == "main" and not sub)


_DB = {"db": None, "role_of": None}


def install(db, role_of=None) -> None:
    """앱이 시작할 때 db 와 계정 역할 찾기를 알려 둔다 — 모델 호출 감싸개(generate/client._create)는 db 를 모른다."""
    _DB["db"] = db
    _DB["role_of"] = role_of


def may_choose(user: str) -> bool:
    """이 계정이 모델을 고를 수 있는가 — 학생 계정은 아니다(보안 검토 12-10: 저장된 값이 있어도 쓰지 않는다)."""
    f = _DB.get("role_of")
    try:
        return bool(user) and (f is None or f(user) != "student")
    except Exception:
        return False


_used: dict[str, dict[str, int]] = {}


def take_used(user: str) -> dict:
    """이 사람 요청에서 내 Claude 가 처리한 호출 수(갈래 이름별)를 꺼내고 비운다 — 기록에 「누가 썼나」를 남기려고(12-14 사용자
    「시연 작업한 거는 클로드가 적어준 거임?」: 기록에는 교내 모델 이름만 있어 알 수 없었다)."""
    with _lock:
        return _used.pop(user or "", {}) or {}


def route(kw: dict):
    """이 호출을 보낸 사람의 Claude 연결로 보낼 수 있으면 보내고 응답(OpenAI 응답 꼴)을, 아니면 None(교내 모델로)."""
    user = USER.get()
    db = _DB["db"]
    if not user or db is None or not may_choose(user) or not alive(user):
        return None
    try:
        from zzaimy.app import llm_budget as _lb
        label = str(_lb._LABEL.get() or "")
    except Exception:
        label = ""
    if not _wants(load(db, user)["scope"], label):
        return None
    res = _send(user, kw, label, load(db, user).get("model", ""))
    if res is not None:
        with _lock:
            u = _used.setdefault(user, {})
            k = re.sub(r"\s*\d.*$", "", label or "") or "기타"
            u[k] = u.get(k, 0) + 1
    return res


def _send(user: str, kw: dict, label: str, model: str, pickup: float | None = None, wait: float | None = None):
    """user 의 연결 프로그램 줄에 일감을 넣고 답(OpenAI 응답 꼴)을 기다린다 — 못 받으면 None."""
    msgs = []
    for m in kw.get("messages") or []:
        c = m.get("content") if isinstance(m, dict) else None
        if isinstance(c, list):                                   # 여러 조각 꼴 — 글 조각만
            c = "\n".join(str(p.get("text") or "") for p in c if isinstance(p, dict))
        msgs.append({"role": str((m or {}).get("role") or "user"), "content": str(c or "")})
    if kw.get("response_format"):
        msgs.append({"role": "user", "content": "답은 JSON 하나로만 쓴다(설명·코드 울타리 없이). 형식: "
                     + json.dumps(kw["response_format"], ensure_ascii=False)[:4000]})
    jid = uuid.uuid4().hex
    job = {"user": user, "event": threading.Event(), "result": None, "taken": False}
    with _cond:
        q = _queues.setdefault(user, deque())
        if len(q) >= MAX_QUEUE:
            return None
        _jobs[jid] = job
        q.append({"id": jid, "messages": msgs, "label": label, "model": model})
        _cond.notify_all()
    try:
        t0 = time.monotonic()
        while not job["event"].wait(1.0):
            waited = time.monotonic() - t0
            if (not job["taken"] and waited > (pickup or PICKUP_S)) or waited > (wait or WAIT_S):
                return None
        res = job["result"] or {}
        if not res.get("ok") or not str(res.get("content") or "").strip():
            return None
        return _response(str(res["content"]), res.get("usage") or {}, bool(kw.get("stream")), res.get("model") or "")
    finally:
        with _cond:
            _jobs.pop(jid, None)
            q = _queues.get(user)
            if q:
                for x in list(q):
                    if x["id"] == jid:
                        q.remove(x)


def call_as(user: str, messages: list[dict], label: str, wait: float = 600.0) -> str | None:
    """보낸 사람과 상관없이 user 의 연결로 한 번 묻는다(검토 담당 — claude_review). 연결이 없거나 답이 없으면 None."""
    db = _DB["db"]
    if not user or db is None or not alive(user):
        return None
    resp = _send(user, {"messages": messages}, label, load(db, user).get("model", ""), wait=wait)
    try:
        return str(resp.choices[0].message.content or "") if resp is not None else None
    except Exception:
        return None


def _response(text: str, usage: dict, stream: bool, model: str):
    u = SimpleNamespace(prompt_tokens=_count(usage.get("input_tokens")), completion_tokens=_count(usage.get("output_tokens")))
    u.total_tokens = u.prompt_tokens + u.completion_tokens
    if stream:                                                    # 조각 응답을 바란 호출 — 한 조각으로 준다
        return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text, reasoning_content=None),
                                                             finish_reason="stop")])])
    msg = SimpleNamespace(content=text, tool_calls=None, reasoning=None, reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")], usage=u,
                           model=f"claude-subscription:{model}" if model else "claude-subscription")


def next_job(user: str, wait: float = 25.0) -> dict | None:
    """연결 프로그램의 일감 묻기 — 있으면 하나, 없으면 wait 초까지 기다렸다 None. 묻는 것 자체가 살아 있다는 표시."""
    end = time.monotonic() + max(0.0, min(wait, 30.0))
    with _cond:
        while True:
            _seen[user] = time.monotonic()
            q = _queues.get(user)
            while q:
                item = q.popleft()
                job = _jobs.get(item["id"])
                if job is not None:
                    job["taken"] = True
                    return item
            left = end - time.monotonic()
            if left <= 0:
                return None
            _cond.wait(min(left, 5.0))


MAX_TOKENS_REPORTED = 2_000_000


def _count(x) -> int:
    """연결 프로그램이 알린 토큰 수 — 믿지 않는 값이라 정수로 바꾸고 0~상한으로 묶는다(보안 검토 12-10). 못 읽으면 0."""
    try:
        return max(0, min(int(x), MAX_TOKENS_REPORTED))
    except (TypeError, ValueError, OverflowError):
        return 0


def put_result(user: str, jid: str, result: dict) -> bool:
    """연결 프로그램이 돌려준 답 — 그 계정의 일감일 때만 받는다."""
    with _lock:
        job = _jobs.get(str(jid or ""))
        if job is None or job["user"] != user:
            return False
        content = result.get("content") if isinstance(result.get("content"), str) else ""
        if len(content.encode("utf-8")) > MAX_RESULT:
            result = {"ok": False, "error": "too large"}
        u_ = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        job["result"] = {"ok": bool(result.get("ok")), "content": content,
                         "usage": {"input_tokens": _count(u_.get("input_tokens")), "output_tokens": _count(u_.get("output_tokens"))},
                         "model": str(result.get("model") or "")[:80]}
        job["event"].set()
        return True
