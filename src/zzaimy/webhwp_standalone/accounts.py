"""단독 설치본 계정 — <저장 폴더>/accounts.json(AURA 계정 표와 같은 꼴: pw_hash·salt·role·dept·name·active).

역할은 둘이다. dev = 관리자(모든 부서 폴더, 설정), staff = 사용자(자기 부서 폴더·공통·내 폴더). 비밀번호는 해시만 둔다(app/passwords).
세션은 무작위 값의 해시를 설정 표(wh_session:<해시>)에 두어 앱을 다시 띄워도 이어진다.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime
from pathlib import Path

from zzaimy.app import passwords

FILE = "accounts.json"
ROLES = {"dev": "관리자", "staff": "사용자"}
SESSION_DAYS = 14
_UID = re.compile(r"^[A-Za-z0-9_.\-]{2,40}$")


def path(data_dir: Path) -> Path:
    return Path(data_dir) / FILE


def load(data_dir: Path) -> dict:
    p = path(data_dir)
    if not p.exists():
        return {}
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def save(data_dir: Path, accounts: dict) -> None:
    p = path(data_dir)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(accounts, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def temp_password() -> str:
    return secrets.token_urlsafe(9)


def make(uid: str, pw: str, role: str = "staff", dept: str = "", name: str = "") -> dict:
    if not _UID.match(uid or ""):
        raise ValueError("아이디는 영문·숫자·._- 2~40자로 적어 주세요")
    if role not in ROLES:
        raise ValueError("역할은 관리자·사용자 가운데 하나입니다")
    why = passwords.problem(pw)
    if why:
        raise ValueError(why)
    h, salt = passwords.hash_pw(pw)
    return {"pw_hash": h, "salt": salt, "role": role, "dept": (dept or "").strip()[:40], "name": (name or "").strip()[:40],
            "active": True, "created_at": datetime.now().isoformat(timespec="seconds")}


def set_password(a: dict, pw: str) -> None:
    why = passwords.problem(pw)
    if why:
        raise ValueError(why)
    a["pw_hash"], a["salt"] = passwords.hash_pw(pw)


def check(accounts: dict, uid: str, pw: str) -> bool:
    a = accounts.get(uid or "")
    if not a or not a.get("active", True) or not a.get("pw_hash") or not a.get("salt"):
        passwords.hash_pw(pw or "x")             # 없는 계정도 같은 시간이 걸리게
        return False
    try:
        h, _ = passwords.hash_pw(pw or "", bytes.fromhex(a["salt"]))
    except ValueError:
        return False
    return hmac.compare_digest(h, str(a["pw_hash"]))


def ensure_admin(data_dir: Path, accounts: dict) -> str:
    """관리자가 하나도 없으면 admin 계정을 만들고 임시 비밀번호를 돌려준다(시작할 때 한 번 보인다). 있으면 빈 글."""
    if any((a or {}).get("role") == "dev" and (a or {}).get("active", True) for a in accounts.values()):
        return ""
    pw = temp_password()
    accounts["admin"] = make("admin", pw, "dev", name="관리자")
    save(data_dir, accounts)
    return pw


# ── 세션 ──
def _skey(tok: str) -> str:
    return "wh_session:" + hashlib.sha256(tok.encode("utf-8")).hexdigest()


def new_session(db, uid: str) -> str:
    tok = secrets.token_urlsafe(32)
    db.set_setting(_skey(tok), json.dumps({"user": uid, "until": time.time() + SESSION_DAYS * 86400}))
    return tok


def session_user(db, tok: str) -> str:
    if not tok or len(tok) > 200:
        return ""
    try:
        v = json.loads(db.get_setting(_skey(tok), "") or "{}")
    except ValueError:
        return ""
    if not v or float(v.get("until") or 0) < time.time():
        return ""
    return str(v.get("user") or "")


def end_session(db, tok: str) -> None:
    if tok:
        db.set_setting(_skey(tok), "{}")
