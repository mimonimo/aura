"""작업 방법 지식 화면 — 개발자 계정만(/dev/work-knowledge). 일반 계정은 문서 지식그래프만 본다(12-12 사용자 결정)."""
from __future__ import annotations

from html import escape
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from zzaimy.app import work_knowledge as wk

router = APIRouter()


def _dev(request: Request) -> bool:
    return getattr(request.state, "role", "") == "dev"


def _base(request: Request) -> Path:
    return Path(getattr(request.app.state, "data_dir", "."))


@router.get("/dev/work-knowledge")
def work_knowledge_page(request: Request):
    if not _dev(request):
        return Response(status_code=404)
    g = wk.load(_base(request))
    by = {n["id"]: n for n in g["nodes"]}
    treats: dict[str, list[str]] = {}
    for e in g["edges"]:
        if e.get("rel") == "처방" and e["dst"] in by:
            treats.setdefault(e["src"], []).append(by[e["dst"]]["title"])
    order = {"확정": 0, "후보": 1, "보류": 2}
    rows = []
    for n in sorted(g["nodes"], key=lambda x: (order.get(x.get("status"), 9), x.get("kind", ""), -int(x.get("seen", 1)))):
        btns = "".join(
            f"<form method='post' action='/dev/work-knowledge/{escape(n['id'])}' style='display:inline'>"
            f"<input type='hidden' name='status' value='{s}'><button>{s}</button></form>"
            for s in wk.STATUSES if s != n.get("status"))
        src = ", ".join(sorted({str(x.get("from")) for x in n.get("sources", [])}))
        rows.append(
            f"<tr><td>{escape(n.get('status', ''))}{'<br><span class=t>자동</span>' if n.get('auto') else ''}</td><td>{escape(n.get('kind', ''))}</td>"
            f"<td><b>{escape(n.get('title', ''))}</b><div>{escape(n.get('text', ''))}</div>"
            + (f"<div class='t'>처방: {escape(' / '.join(treats[n['id']]))}</div>" if n["id"] in treats else "")
            + f"</td><td>{escape(', '.join(n.get('keys') or []))}<br><span class='t'>{escape(', '.join(n.get('tools') or []))}</span></td>"
            f"<td>{int(n.get('seen', 1))}</td><td>{escape(src.replace('seed', '처음 넣은 것'))}</td><td>{btns}</td></tr>")
    cnt = {s: sum(1 for n in g["nodes"] if n.get("status") == s) for s in wk.STATUSES}
    html = ("<!doctype html><meta charset='utf-8'><title>작업 방법 지식</title>"
            "<style>body{font-family:Pretendard,'Malgun Gothic',sans-serif;margin:24px;font-size:13px}table{border-collapse:collapse;width:100%}"
            "td,th{border:1px solid #ddd;padding:6px;vertical-align:top}th{background:#f3f5f9}.t{color:#667;font-size:12px;margin-top:4px}"
            "button{font-size:12px;margin:1px}</style>"
            f"<h2>작업 방법 지식</h2><p>확정 {cnt['확정']} · 후보 {cnt['후보']} · 보류 {cnt['보류']}</p>"
            f"<p class='t'>에이전트는 확정만 씁니다. 마무리 검수에서 온 후보는 사용자 2명·대화 {wk.PROMOTE_SEEN}개 이상에서 거듭 나오면 자동 확정(「자동」 표시), 그 전에는 여기서 확정합니다. "
            "<a href='/dev/final-reviews'>마무리 검수 기록</a></p>"
            "<table><tr><th>상태</th><th>갈래</th><th>내용</th><th>적용 낱말·도구</th><th>확인 횟수</th><th>출처</th><th>상태 바꾸기</th></tr>"
            + "".join(rows) + "</table>")
    return Response(html, media_type="text/html")


@router.post("/dev/work-knowledge/{nid}")
def work_knowledge_status(request: Request, nid: str, status: str = Form("")):
    if _dev(request):
        wk.set_status(_base(request), nid, status)
    return RedirectResponse("/dev/work-knowledge", status_code=303)
