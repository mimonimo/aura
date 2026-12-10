"""내 Claude 연결 끝까지 — 실제 서버(스레드)·연결 프로그램(따로 실행)·가짜 claude 명령으로 일감을 주고받는다(12-10)."""
import json
import os
import re
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.test_webhwp import _login, _setup
from zzaimy.app import claude_bridge as cb, llm_budget

BRIDGE = Path(__file__).resolve().parents[1] / "src/zzaimy/app/static/aura_claude_bridge.py"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def server(tmp_path, monkeypatch):
    import uvicorn
    app = _setup(tmp_path, monkeypatch)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield app, port
    srv.should_exit = True
    th.join(timeout=5)


def test_bridge_program_round_trip(server, tmp_path, monkeypatch):
    app, port = server
    kim = TestClient(app)
    assert _login(kim, "kim", "pass-12345678")
    kim.post("/settings/claude/token", follow_redirects=False)
    tok = re.search(r"aura-cb-[A-Za-z0-9_\-]+", kim.get("/settings").text).group(0)
    kim.post("/settings/claude/scope", data={"pick": "claude:all", "model": "sonnet"}, follow_redirects=False)
    # 가짜 claude — 받은 글·시스템 지시·모델을 그대로 돌려 준다(실제 Claude Code 와 같은 json 꼴)
    fake_dir = tmp_path / "bin"
    fake_dir.mkdir()
    fake = fake_dir / "claude"
    fake.write_text("#!" + sys.executable + "\n"
                    "import sys, json\n"
                    "a = sys.argv[1:]\n"
                    "sysp = open(a[a.index('--system-prompt-file') + 1], encoding='utf-8').read() if '--system-prompt-file' in a else ''\n"
                    "model = a[a.index('--model') + 1] if '--model' in a else ''\n"
                    "text = sys.stdin.read()\n"
                    "print(json.dumps({'result': f'[{model}] {sysp} / {text}', 'is_error': False, 'usage': {'input_tokens': 7, 'output_tokens': 3}}))\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{fake_dir}{os.pathsep}{os.environ.get('PATH', '')}", "AURA_CLAUDE_TOKEN": tok}
    proc = subprocess.Popen([sys.executable, str(BRIDGE), "--server", f"http://127.0.0.1:{port}"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(100):                                  # 연결 프로그램이 첫 일감 묻기를 하면 살아 있음
            if cb.alive("kim"):
                break
            time.sleep(0.1)
        assert cb.alive("kim"), proc.stdout.read() if proc.poll() is not None else "not alive"
        with cb.acting_as("kim"), llm_budget.label("에이전트 · 1단계"):
            resp = cb.route({"messages": [{"role": "system", "content": "지시문"}, {"role": "user", "content": "써 줘"}]})
        assert resp is not None
        text = resp.choices[0].message.content
        assert text == "[sonnet] 지시문 / 써 줘", text
        assert resp.usage.completion_tokens == 3
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_bridge_program_rejects_bad_token(server, tmp_path):
    _, port = server
    env = {**os.environ, "AURA_CLAUDE_TOKEN": "aura-cb-wrong", "PATH": str(tmp_path)}
    (tmp_path / "claude").write_text("#!/bin/sh\necho '{}'\n")
    (tmp_path / "claude").chmod(0o755)
    p = subprocess.run([sys.executable, str(BRIDGE), "--server", f"http://127.0.0.1:{port}"], env=env,
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 1 and "열쇠가 맞지 않습니다" in p.stderr


def test_behind_proxy_mode_sees_https(tmp_path, monkeypatch):
    """nginx 뒤 모드(ZZAIMY_BEHIND_PROXY=1 이면 main 이 쓰는 설정) — 전달 헤더로 원래 주소(https·호스트)를 안다."""
    import uvicorn
    import httpx
    app = _setup(tmp_path, monkeypatch)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error",
                                        proxy_headers=True, forwarded_allow_ips="127.0.0.1"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    try:
        c = httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"X-Forwarded-Proto": "https", "Host": "aura.test"})
        r = c.post("/login", data={"username": "kim", "pw": "pass-12345678"})
        assert r.status_code in (303, 302)
        c.post("/settings/mcp/token")
        page = c.get("/settings").text
        assert "https://aura.test/mcp" in page                     # 설정 화면이 알려 주는 MCP 주소가 바깥 주소(https)
    finally:
        srv.should_exit = True
        th.join(timeout=5)


def test_main_refuses_plaintext_on_public_bind(monkeypatch):
    """보안 검토: 프록시 뒤 평문 모드는 루프백 주소에서만."""
    from zzaimy.app import main as m
    monkeypatch.setenv("ZZAIMY_BEHIND_PROXY", "1")
    monkeypatch.setenv("ZZAIMY_HOST", "0.0.0.0")
    monkeypatch.setenv("ZZAIMY_PASSWORD", "x" * 12)
    monkeypatch.setenv("ZZAIMY_TLS_CERT", "/nonexistent/c.pem")
    monkeypatch.setenv("ZZAIMY_TLS_KEY", "/nonexistent/k.pem")
    monkeypatch.setattr(m, "create_app", lambda **k: object())
    import uvicorn
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("평문으로 열면 안 된다")))
    with pytest.raises(SystemExit):
        m.main()
