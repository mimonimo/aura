"""단독 설치본 묶음 — 시작 모듈에서 import 를 따라 닿는 우리 코드만 zip 으로 묶는다(요청 때마다 다시 센다).

넣지 않는 것: data/·.env*·비밀 파일, 그리고 한컴 웹기안기(webhwpctrl) 파일. 한컴 웹기안기는 설치하는 기관이 사용 허가를 받아
따로 설치하고 그 서버 주소를 설정에 적는다.
"""
from __future__ import annotations

import ast
import io
import re
import zipfile
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]          # src/zzaimy
REPO = PKG.parents[1]
START = ["webhwp_standalone.__init__", "webhwp_standalone.__main__", "webhwp_standalone.app", "webhwp_standalone.mcp",
         "webhwp_standalone.agent", "webhwp_standalone.accounts", "webhwp_standalone.config",
         "app.webhwp_routes", "app.webhwp_coedit_routes", "app.webhwp_live_routes", "app.webhwp_export_routes",
         "app.claude_bridge_routes", "app.webhwp_mcp"]
# 단독 화면이 쓰는 정적 파일·화면 틀(우리 것)
STATIC = ["hwp-box.css", "hwp-box.js", "aura-finder.css", "aura-finder.js", "aura-session.js", "aura-time.js", "editor-cache.js",
          "webhwp-wrapper.js", "webhwp-collab.css", "webhwp-collab.js", "webhwp-agent-runner.js", "paper-toc.js", "aura_claude_bridge.py"]
APP_TEMPLATES = ["hwp.html", "hwp_edit.html"]
EXTRA = ["pyproject.toml"]
_DENY = re.compile(r"(^|/)(data|\.env[^/]*|.*secret.*|.*\.key|.*\.pem)(/|$)|webhwpctrl", re.I)

INSTALL = """웹 기안기 단독 설치본

이 묶음에는 우리 코드만 들어 있다. 편집 엔진인 한컴 웹기안기(webhwpctrl, 한컴 필터·편집기 서버)는 들어 있지 않다.
한컴 웹기안기 사용 허가는 설치하는 기관이 따로 확인하고, 허가받은 서버를 설치한 뒤 그 주소를 아래 --editor-url 이나 설정 화면에 적는다.

설치(Python 3.12 이상)
  python3 -m venv .venv && . .venv/bin/activate
  pip install -e '.[app]' defusedxml httpx

실행
  python -m zzaimy.webhwp_standalone --data /srv/webhwp-data --editor-url http://127.0.0.1:8090 --host 0.0.0.0 --port 7870
  (PYTHONPATH=src 로 설치 없이 띄워도 된다)
  처음 실행하면 관리자 계정 admin 과 임시 비밀번호를 한 번 알린다. 로그인한 뒤 설정에서 비밀번호를 바꾼다.

설정 화면(/settings)
  기안기 서버 주소, 저장 폴더(보기만, --data 로 정함), 계정, LLM 연결(OpenAI 호환 서버 주소·모델·열쇠),
  MCP 연결 열쇠, 내 Claude 구독 연결(계정마다)

MCP
  claude mcp add --transport http webhwp https://<주소>/mcp --header "Authorization: Bearer <설정에서 만든 열쇠>"

외부에 열 때는 앞에 HTTPS 역방향 프록시(nginx 등)를 둔다.
"""


def _imports(path: Path, mod: str) -> set[str]:
    """한 파일이 부르는 zzaimy 모듈(함수 안 import 포함) — 패키지 기준 이름(app.webhwp)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    pkg = mod.rsplit(".", 1)[0] if "." in mod else ""
    out: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            if n.level:
                parts = pkg.split(".") if pkg else []
                base = ".".join(parts[:len(parts) - (n.level - 1)] + ([n.module] if n.module else []))
            elif n.module and n.module.startswith("zzaimy"):
                base = n.module[len("zzaimy"):].lstrip(".")
            else:
                continue
            for a in n.names:
                cand = f"{base}.{a.name}" if base else a.name
                out.add(cand if _file(cand) else base)
        elif isinstance(n, ast.Import):
            out |= {a.name[len("zzaimy."):] for a in n.names if a.name.startswith("zzaimy.")}
        elif isinstance(n, ast.Call) and getattr(n.func, "id", "") == "__import__" and n.args and isinstance(n.args[0], ast.Constant):
            v = str(n.args[0].value)
            if v.startswith("zzaimy."):
                out.add(v[len("zzaimy."):])
    return {m for m in out if m}


def _file(mod: str) -> Path | None:
    p = PKG / (mod.replace(".", "/") + ".py")
    if p.exists():
        return p
    p = PKG / mod.replace(".", "/") / "__init__.py"
    return p if p.exists() else None


_CACHE: dict = {}


def _stamp() -> float:
    """코드가 바뀌었는지 — src/zzaimy 의 .py 가장 최근 수정 시각(배포마다 달라진다)."""
    return max((p.stat().st_mtime for p in PKG.rglob("*.py")), default=0.0)


def modules() -> list[str]:
    """묶음에 드는 모듈 이름(zzaimy 아래, 차례대로). 코드가 바뀌지 않았으면 앞서 센 것을 쓴다."""
    key = _stamp()
    if _CACHE.get("key") == key:
        return list(_CACHE["mods"])
    mods = _walk()
    _CACHE.update(key=key, mods=mods)
    return list(mods)


def _walk() -> list[str]:
    seen: set[str] = set()
    todo = list(START)
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        p = _file(m)
        if p is None:
            continue
        seen.add(m)
        todo += [x for x in _imports(p, m) if x not in seen]
    return sorted(seen)


def files() -> list[tuple[Path, str]]:
    """(실제 파일, 묶음 안 경로) — 금지 규칙에 걸리는 것은 빼고."""
    out: dict[str, Path] = {}
    pkgs = {""}
    for m in modules():
        p = _file(m)
        out["src/zzaimy/" + str(p.relative_to(PKG))] = p
        parts = m.split(".")[:-1] if p.name != "__init__.py" else m.split(".")[:-1]
        for i in range(len(parts) + 1):
            pkgs.add("/".join(parts[:i]))
    for d in pkgs:                                    # 패키지 표시 파일과 그 폴더의 데이터 파일(.ttl 등)
        dd = PKG / d
        for x in dd.glob("*"):
            if x.is_file() and (x.name == "__init__.py" or x.suffix in (".ttl", ".json", ".yaml", ".yml")):
                out["src/zzaimy/" + str(x.relative_to(PKG))] = x
    for t in (PKG / "webhwp_standalone" / "templates").glob("*.html"):
        out["src/zzaimy/" + str(t.relative_to(PKG))] = t
    for t in APP_TEMPLATES:
        out[f"src/zzaimy/app/templates/{t}"] = PKG / "app" / "templates" / t
    for s in STATIC:
        out[f"src/zzaimy/app/static/{s}"] = PKG / "app" / "static" / s
    for e in EXTRA:
        out[e] = REPO / e
    return [(p, a) for a, p in sorted(out.items()) if p.exists() and not _DENY.search(a)]


def build() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p, arc in files():
            z.write(p, "webhwp-standalone/" + arc)
        z.writestr("webhwp-standalone/INSTALL.txt", INSTALL)
        z.writestr("webhwp-standalone/MODULES.txt", "\n".join(modules()) + "\n")
    return buf.getvalue()


def summary() -> dict:
    """배포 탭에 보일 요약 — 모듈 수·파일 수·크기, 묶음(webhwp_standalone)과 기안기 모듈, 그 밖의 AURA 모듈."""
    mods = modules()
    fl = files()
    own = [m for m in mods if m.startswith("webhwp_standalone.")]
    editor = [m for m in mods if m.startswith("app.webhwp") or m in ("app.diagram", "app.level_ladder", "app.table_sums", "app.table_styles",
                                                                      "app.doc_agent", "app.claude_bridge", "app.claude_bridge_routes", "app.mcp_server")]
    rest = [m for m in mods if m not in own and m not in editor]
    return {"modules": len(mods), "files": len(fl), "bytes": sum(p.stat().st_size for p, _ in fl),
            "own": own, "editor": editor, "rest": rest, "static": STATIC, "templates": APP_TEMPLATES}
