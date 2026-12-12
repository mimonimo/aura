#!/usr/bin/env python3
"""AURA 내 Claude 구독 연결 프로그램 — 내 PC 에서 띄워 두면 내 AURA 요청을 이 PC 의 Claude Code(구독 로그인)로 처리한다.

    python3 aura_claude_bridge.py --server https://aura.ync.ac.kr --login     # 처음 한 번 — 브라우저에서 승인
    python3 aura_claude_bridge.py --server https://aura.ync.ac.kr             # 그 뒤로는 저장한 키로

- Claude Code(`claude`)가 설치되어 있고 로그인되어 있어야 한다(`claude` 를 한 번 실행해 로그인).
- 이 프로그램이 AURA 에 먼저 접속해 내 일감만 가져온다 — AURA 서버가 이 PC 로 접속하지 않는다.
- 끄면(Ctrl+C) AURA 는 교내 모델로 처리한다. 표준 라이브러리만 쓴다(설치할 것 없음).
- 키는 --login(브라우저 승인 → ~/.aura/claude_token 에 저장, 나만 읽기) 또는 --token·환경 변수 AURA_CLAUDE_TOKEN 으로 준다.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

CLAUDE_TIMEOUT = 900


def _ctx(cafile: str):
    """교내 서버가 자체 서명 인증서면 그 인증서 파일(--cafile)을 믿는다 — 확인을 끄지 않는다."""
    return ssl.create_default_context(cafile=cafile) if cafile else None


def _call(server: str, path: str, token: str, cafile: str, body: dict | None = None, timeout: float = 40):
    req = urllib.request.Request(server.rstrip("/") + path, method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode("utf-8") if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout, context=_ctx(cafile)) as r:
        if r.status == 204:
            return None
        return json.loads(r.read() or b"null")


def _prompt(messages: list[dict]) -> tuple[str, str]:
    """대화 → (시스템 지시, 이어 쓸 글). 시스템 줄은 시스템 지시로, 나머지는 차례대로 이름표를 붙여 한 글로."""
    system = "\n\n".join(m["content"] for m in messages if m.get("role") == "system")
    turns = [m for m in messages if m.get("role") != "system"]
    if len(turns) == 1:
        return system, turns[0]["content"]
    name = {"user": "사용자", "assistant": "AURA(이전 답)"}
    body = "\n\n".join(f"[{name.get(m.get('role'), m.get('role'))}]\n{m['content']}" for m in turns)
    return system, body + "\n\n위 대화에 이어 AURA 의 다음 답만 쓴다(이름표 없이)."


def _run_claude(job: dict, model: str) -> dict:
    system, text = _prompt(job.get("messages") or [])
    cmd = ["claude", "-p", "--output-format", "json", "--tools", "", "--no-session-persistence", "--strict-mcp-config"]
    if model and model.replace("-", "").replace(".", "").isalnum():   # 별칭·모델 이름만(인자 끼워 넣기 막기)
        cmd += ["--model", model]
    sysfile = None
    try:
        if system:
            sysfile = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
            sysfile.write(system)
            sysfile.close()
            cmd += ["--system-prompt-file", sysfile.name]
        p = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=CLAUDE_TIMEOUT)
        out = json.loads(p.stdout or "{}")
        if p.returncode != 0 or out.get("is_error"):
            return {"ok": False, "error": (out.get("result") or p.stderr or "claude 실패")[:400]}
        u = out.get("usage") or {}
        return {"ok": True, "content": out.get("result") or "",
                "usage": {"input_tokens": int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0),
                          "output_tokens": int(u.get("output_tokens") or 0)},
                "model": model or "default"}
    except (subprocess.TimeoutExpired, ValueError, OSError) as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    finally:
        if sysfile is not None:
            try:
                os.unlink(sysfile.name)
            except OSError:
                pass


TOKEN_FILE = os.path.join(os.path.expanduser("~"), ".aura", "claude_token")


def _saved_token() -> str:
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _login(server: str, cafile: str) -> str:
    """짝 번호를 받아 브라우저 승인 화면을 열고, 승인되면 키를 받아 저장한다(화면에서 키를 옮겨 적지 않는다)."""
    req = urllib.request.Request(server.rstrip("/") + "/api/claude-bridge/pair/start", method="POST", data=b"{}",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20, context=_ctx(cafile)) as r:
        p = json.loads(r.read())
    url = server.rstrip("/") + p["path"]
    print(f"브라우저에서 AURA 에 로그인한 채로 이 주소를 열고 연결 번호를 넣어 승인하세요(10분 안):\n  {url}\n연결 번호: {p['code']}", flush=True)
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass
    t0 = time.time()
    while time.time() - t0 < int(p.get("ttl") or 600):
        time.sleep(2)
        q = urllib.request.Request(server.rstrip("/") + "/api/claude-bridge/pair/poll?pair=" + p["pair"])
        try:
            with urllib.request.urlopen(q, timeout=20, context=_ctx(cafile)) as r:
                if r.status == 204:
                    continue
                tok = json.loads(r.read()).get("token") or ""
        except urllib.error.HTTPError as e:
            if e.code == 404:
                break
            continue
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
        if tok:
            os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
            fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(tok)
            print("연결했습니다 — 키를 저장했습니다.", flush=True)
            return tok
    print("승인되지 않았습니다(10분 지남). 다시 --login 하세요.", file=sys.stderr)
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="AURA 내 Claude 구독 연결")
    ap.add_argument("--server", required=True, help="AURA 주소(예: https://aura.ync.ac.kr)")
    ap.add_argument("--token", default=os.environ.get("AURA_CLAUDE_TOKEN", ""), help="설정 화면에서 발급한 연결 키")
    ap.add_argument("--model", default="", help="Claude Code 모델(비우면 Claude Code 기본)")
    ap.add_argument("--cafile", default="", help="교내 서버의 자체 서명 인증서 파일(브라우저에서 내려받은 .crt/.pem)")
    ap.add_argument("--login", action="store_true", help="브라우저 승인으로 연결 키를 받아 저장한다")
    a = ap.parse_args()
    if a.login:
        a.token = _login(a.server, a.cafile)
        if not a.token:
            return 1
    a.token = a.token or _saved_token()
    if not a.token:
        print("연결 키가 없습니다 — --login 으로 연결하세요", file=sys.stderr)
        return 2
    if not shutil.which("claude"):
        print("claude 명령을 찾지 못했습니다 — Claude Code 를 설치하고 로그인하세요", file=sys.stderr)
        return 2
    print("AURA 와 연결합니다. 끄려면 Ctrl+C", flush=True)
    backoff = 2
    while True:
        try:
            job = _call(a.server, "/api/claude-bridge/next?wait=25", a.token, a.cafile)
            backoff = 2
            if not job:
                continue
            t0 = time.time()
            res = _run_claude(job, job.get("model") or a.model)    # 설정 창에서 고른 모델이 먼저
            res["id"] = job["id"]
            _call(a.server, "/api/claude-bridge/result", a.token, a.cafile, body=res, timeout=60)
            print(f"{time.strftime('%H:%M:%S')} {job.get('label') or '요청'} · {'완료' if res.get('ok') else '실패'} · {time.time() - t0:.0f}초", flush=True)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                print("연결 키가 맞지 않습니다. --login 으로 다시 연결하세요", file=sys.stderr)
                return 1
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
        except KeyboardInterrupt:
            print("끝냅니다.")
            return 0


if __name__ == "__main__":
    sys.exit(main())
