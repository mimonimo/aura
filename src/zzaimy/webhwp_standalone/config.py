"""단독 설치본 설정 — <저장 폴더>/webhwp.json 하나. 열쇠 값(LLM api_key)은 화면·응답에 다시 내보내지 않는다."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

FILE = "webhwp.json"
DEFAULTS: dict = {
    "title": "웹 기안기",
    "editor_url": "http://127.0.0.1:8090",      # 한컴 웹기안기 서버(설치 기관이 허가받은 것) — 이 앱이 /webhwpctrl/ 로 프록시한다
    "llm": {"base_url": "", "model": "", "api_key": ""},   # OpenAI 호환 서버(관리자만 정함)
    "claude_bridge": True,                       # 계정별 내 Claude 구독 연결을 허용하는가
    "agent_steps": 12,                           # 에이전트 한 요청의 걸음 한도
}


def path(data_dir: Path) -> Path:
    return Path(data_dir) / FILE


def load(data_dir: Path) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    p = path(data_dir)
    if p.exists():
        try:
            got = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            got = {}
        if isinstance(got, dict):
            for k, v in got.items():
                if k == "llm" and isinstance(v, dict):
                    cfg["llm"].update({kk: str(vv or "") for kk, vv in v.items() if kk in DEFAULTS["llm"]})
                elif k in DEFAULTS:
                    cfg[k] = v
    return cfg


def save(data_dir: Path, cfg: dict) -> None:
    p = path(data_dir)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)                     # 열쇠가 들어 있다 — 이 계정만 읽게
    except OSError:
        pass
    os.replace(tmp, p)


def clean_url(url: str) -> str:
    """http(s) 주소만 — 끝 / 는 뗀다. 아니면 ValueError."""
    u = str(url or "").strip().rstrip("/")
    if not (u.startswith("http://") or u.startswith("https://")) or any(c in u for c in " \n\r\t\"'<>"):
        raise ValueError("http:// 또는 https:// 로 시작하는 주소를 적어 주세요")
    return u


def apply(cfg: dict) -> None:
    """기안기 서버 주소를 이 프로세스에 반영한다 — app/webhwp.base_url 은 ZZAIMY_WEBHWP_URL 을 읽는다. 연결 확인 기억도 비운다."""
    from zzaimy.app import webhwp
    if cfg.get("editor_url"):
        os.environ["ZZAIMY_WEBHWP_URL"] = str(cfg["editor_url"])
    webhwp._STATUS.update(at=0.0, value=None)


def public(cfg: dict) -> dict:
    """화면에 보일 설정 — 열쇠는 있는지만."""
    out = copy.deepcopy(cfg)
    out["llm"] = {**cfg.get("llm", {}), "api_key": "", "has_key": bool((cfg.get("llm") or {}).get("api_key"))}
    return out
