"""작업 방법 지식 화면 — 개발자 계정만(/dev/work-knowledge). 일반 계정은 문서 지식그래프만 본다(12-12 사용자 결정)."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from zzaimy.app import work_knowledge as wk

router = APIRouter()


def _dev(request: Request) -> bool:
    return getattr(request.state, "role", "") == "dev"


def _base(request: Request) -> Path:
    return Path(getattr(request.app.state, "data_dir", "."))


KIND_COLOR = {"스킬": "#6B3FA0", "방법": "#2F6FD6", "절차": "#1E8A5E", "실수": "#C0392B"}


@router.get("/dev/work-knowledge")
def work_knowledge_page(request: Request):
    """지식그래프 화면과 같은 꼴 — 왼쪽 목록·가운데 그림(실수 → 처방, 지식 — 도구)·오른쪽 상세(12-12 사용자: 표 화면이 별로)."""
    if not _dev(request):
        return Response(status_code=404)
    g = wk.load(_base(request))
    order = {"확정": 0, "후보": 1, "보류": 2}
    nodes = sorted(g["nodes"], key=lambda x: (x.get("kind") != "스킬", order.get(x.get("status"), 9), -int(x.get("seen", 1))))
    graph = {"nodes": [{k: n.get(k) for k in ("id", "kind", "title", "text", "keys", "tools", "status", "seen", "auto", "desc", "steps", "checks", "examples", "stage", "parent")}
                       | {"sources": [{"from": s.get("from"), "at": s.get("at")} for s in n.get("sources", [])]} for n in nodes],
             "edges": [{"src": e["src"], "dst": e["dst"], "rel": e.get("rel")} for e in g["edges"]]}
    cnt = {s: sum(1 for n in g["nodes"] if n.get("status") == s) for s in wk.STATUSES}
    st = request.app.state
    return st.templates.TemplateResponse(request, "work_knowledge.html", st.page_ctx(request, {
        "graph": graph, "counts": cnt, "statuses": list(wk.STATUSES), "kind_color": KIND_COLOR, "promote": wk.PROMOTE_SEEN,
        "second_look": {"on": False, "reviewer": "", **__import__("zzaimy.app.claude_review", fromlist=["load"]).load(st.db)}}))


@router.post("/dev/work-knowledge/{nid}")
def work_knowledge_status(request: Request, nid: str, status: str = Form("")):
    if _dev(request):
        wk.set_status(_base(request), nid, status)
    return RedirectResponse(f"/dev/work-knowledge?id={nid}", status_code=303)
