"""계정별 AI 모델 고르기(12-10 사용자) — 기본은 관리자가 연결한 기본 서버, 관리자가 「사용자가 고를 수 있게」 한 연결이 선택지.

사용자는 고르기만 한다 — 연결의 주소·키·설정은 관리자(도구·모델 연결)만 바꾼다. 고른 연결은 그 계정이 보낸 요청의
문서 작업·대화(용도 「」·「answer」)에만 쓰고, 반입·판독·도우미 같은 다른 용도와 배경 작업은 관리자 설정 그대로다.
고른 연결이 지워졌거나 선택지에서 빠지면 기본 서버로 돌아간다(조용히 — 요청이 멈추지 않게).
"""
from __future__ import annotations

ROLES_FOR_USER = ("", "answer")


def _key(user: str) -> str:
    return f"llm_choice:{user}"


def choices() -> list[dict]:
    """[{id, name, model, external, default}] — 기본 서버가 첫째."""
    from zzaimy.generate import llm_connections as lc
    data = lc._load()
    act = data.get("active") or ""
    out = []
    for c in data.get("connections") or []:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        if c["id"] == act or c.get("user_pick"):
            out.append({"id": c["id"], "name": c.get("name") or c["id"], "model": c.get("model") or "",
                        "external": lc._is_external(c), "default": c["id"] == act})
    out.sort(key=lambda x: not x["default"])
    return out


def get(db, user: str) -> str:
    """고른 연결 id — 기본 서버면 「」."""
    cid = (db.get_setting(_key(user), "") or "").strip() if user else ""
    return cid if cid and any(c["id"] == cid and not c["default"] for c in choices()) else ""


def set_choice(db, user: str, cid: str) -> None:
    cid = (cid or "").strip()
    if cid and not any(c["id"] == cid and not c["default"] for c in choices()):
        cid = ""
    db.set_setting(_key(user), cid)


def override_conn(role: str) -> dict | None:
    """이 호출을 보낸 계정이 고른 연결(용도가 문서 작업·대화일 때만) — 없으면 None(관리자 설정 그대로)."""
    if role not in ROLES_FOR_USER:
        return None
    try:
        from zzaimy.app import claude_bridge
        from zzaimy.generate import llm_connections as lc
        user, db = claude_bridge.USER.get(), claude_bridge._DB["db"]
        if not user or db is None or not claude_bridge.may_choose(user):
            return None
        cid = get(db, user)
        conn = lc.get(cid) if cid else None
        return conn if conn and conn.get("user_pick") else None
    except Exception:
        return None
