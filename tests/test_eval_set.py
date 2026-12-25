"""문서 작성 시험 묶음(scripts 225·226, zzaimy.eval.eval_set) — 가짜 문서·가짜 서버로만(운영에 시험 금지)."""
from __future__ import annotations

import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

from zzaimy.eval import eval_set as es

ROOT = Path(__file__).resolve().parents[1]


def _hwpx(paras: list) -> bytes:
    """문단 글 또는 표(행 목록)로 된 아주 작은 hwpx."""
    body = []
    for p in paras:
        if isinstance(p, list):
            rows = "".join("<hp:tr>" + "".join(f"<hp:tc><hp:subList><hp:p><hp:run><hp:t>{c}</hp:t></hp:run></hp:p></hp:subList></hp:tc>" for c in r)
                           + "</hp:tr>" for r in p)
            body.append(f"<hp:p><hp:run><hp:tbl>{rows}</hp:tbl></hp:run></hp:p>")
        else:
            body.append(f"<hp:p><hp:run><hp:t>{p}</hp:t></hp:run></hp:p>")
    xml = '<?xml version="1.0"?><hs:sec xmlns:hs="s" xmlns:hp="p">' + "".join(body) + "</hs:sec>"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", xml)
    return buf.getvalue()


ANSWER = ["2026년 사업계획서",
          "1. 대학 현황",
          "본교 입학정원은 1,250명이며 전임교원은 213명임.",
          "2. 정원 감축 계획",
          "2030학년도까지 입학정원의 3.5%를 감축함.",
          [["구분", "2026", "2027"], ["감축 인원", "20명", "24명"]],
          "3. 재정 집행 계획",
          "총 사업비 28,000백만 원을 5년간 집행함."]
RESULT = ["2026년 사업계획서",
          "1. 대학 현황",
          "본교 입학정원은 [확인 필요]명이며 전임교원은 213명임.",
          "2. 정원 감축 계획",
          "2030학년도까지 입학정원의 3%를 감축하며 미충원 99명을 반영함.",
          [["구분", "2026", "2027"], ["감축 인원", "20명", "확인 필요"]],
          "Ⅲ. 재정 집행 계획",
          "확인 필요"]


def test_blocks_sections_and_score(tmp_path):
    a, r = tmp_path / "answer.hwpx", tmp_path / "result.hwpx"
    a.write_bytes(_hwpx(ANSWER))
    r.write_bytes(_hwpx(RESULT))
    ev = tmp_path / "ev.txt"
    ev.write_text("미충원 인원은 99명, 필수 감축 3%", encoding="utf-8")
    blocks = es.read_blocks(r)
    assert [b.kind for b in blocks].count("table") == 1
    assert [s.title for s in es.sections(blocks)][1:] == ["1. 대학 현황", "2. 정원 감축 계획", "Ⅲ. 재정 집행 계획"]
    res = es.score(a, r, [ev])
    s = res["summary"]
    assert s["answer_sections"] == 3 and s["matched"] == 3          # 「3.」 과 「Ⅲ.」 도 제목 열쇠로 맞는다
    rows = {x["title"]: x for x in res["sections"]}
    assert rows["1. 대학 현황"]["num_hit"] == 1 and rows["1. 대학 현황"]["num_total"] == 2   # 213명만 맞음
    assert rows["1. 대학 현황"]["pending"] == 1
    assert not rows["3. 재정 집행 계획"]["filled"]                   # 「확인 필요」 뿐인 절은 채우지 않은 절
    assert rows["2. 정원 감축 계획"]["num_only_n"] == 0              # 99명·3%는 근거에 있어 지어낸 수치가 아니다
    assert (rows["2. 정원 감축 계획"]["table_full"], rows["2. 정원 감축 계획"]["table_cells"]) == (2, 3)
    md = es.report_md(res, "시험")
    assert "## 절별" in md and "| 1. 대학 현황 |" in md


def test_made_up_number_is_counted(tmp_path):
    a, r = tmp_path / "a.hwpx", tmp_path / "r.hwpx"
    a.write_bytes(_hwpx(["1. 대학 현황", "입학정원 1,250명"]))
    r.write_bytes(_hwpx(["1. 대학 현황", "입학정원 1,250명, 재학생 4,321명"]))
    x = es.score(a, r)["sections"][0]
    assert x["num_hit"] == 1 and x["num_only"] == ["4321명"]


def test_prompts_file_and_template(tmp_path):
    d = tmp_path / "set"
    import shutil
    shutil.copytree(ROOT / "scripts" / "eval_set_template", d)
    ps = es.EvalSet(d).prompts()
    assert len(ps) == 2 and all(p["effort"] == "fast" for p in ps)
    (d / "prompts.txt").write_text("# 메모\n\n[꼼꼼] 목차부터\n본문 써 줘\n", encoding="utf-8")
    assert es.EvalSet(d).prompts() == [{"text": "목차부터", "effort": "deep"}, {"text": "본문 써 줘", "effort": "fast"}]
    with pytest.raises(FileNotFoundError):
        es.EvalSet(d).blank


def _load(name):
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), ROOT / "scripts" / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_run_script_against_fake_server(tmp_path, monkeypatch):
    """225 가 로그인 → 프로젝트 만들기(양식+근거 올림) → 요청 차례로 → 작업본 받기 → 비교까지 한 흐름으로 도는지(가짜 서버)."""
    import httpx
    d = tmp_path / "set"
    (d / "evidence").mkdir(parents=True)
    (d / "blank.hwpx").write_bytes(_hwpx(["1. 대학 현황"]))
    (d / "evidence" / "공고.txt").write_text("공고", encoding="utf-8")
    (d / "answer.hwpx").write_bytes(_hwpx(ANSWER))
    (d / "prompts.txt").write_text("목차부터 잡아 줘\n[꼼꼼] 본문 써 줘\n", encoding="utf-8")
    seen = {"sent": [], "files": 0, "status": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.path
        if p == "/login":
            assert b"pw=secret" in req.content
            return httpx.Response(303, headers={"location": "/", "set-cookie": "zz_session=x; Path=/"})
        if p == "/projects/bundle":
            seen["files"] = req.content.count(b'name="file"')
            return httpx.Response(303, headers={"location": "/project/77?bundle=1+1"})
        if p == "/project/77":
            return httpx.Response(200, text="<p>문서 2건</p>")
        if p == "/chat/send":
            body = req.content.decode("utf-8", "replace")
            seen["sent"].append(body)
            return httpx.Response(303, headers={"location": "/chat/501"})
        if p == "/chat/501/status":
            seen["status"] += 1
            return httpx.Response(200, json={"waiting": seen["status"] % 2 == 1, "progress": {"step": 3}})
        if p == "/chat/501/messages":
            return httpx.Response(200, json={"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "다 썼습니다"}]})
        if p == "/api/chat/501/hwp":
            return httpx.Response(200, json={"file": {"id": 9}, "files": [{"id": 9, "name": "작업본"}]})
        if p == "/hwp/9/file":
            return httpx.Response(200, content=_hwpx(RESULT))
        return httpx.Response(404)

    mod = _load("225_eval_set_run.py")
    real = httpx.Client

    def fake_client(*a, **kw):
        kw.pop("verify", None)
        return real(*a, transport=httpx.MockTransport(handler), **kw)
    monkeypatch.setattr(httpx, "Client", fake_client)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    monkeypatch.setenv("AURA_EVAL_PW", "secret")
    assert mod.main([str(d), "--base", "https://fake", "--user", "aura_test1", "--compare"]) == 0
    assert seen["files"] == 2
    assert "project_id=77" in seen["sent"][0] and "session_id=501" in seen["sent"][1] and "effort=deep" in seen["sent"][1]
    run_dir = next((d / "runs").iterdir())
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert run["session_id"] == 501 and len(run["turns"]) == 2 and run["result_file"] == 9
    assert "secret" not in (run_dir / "run.json").read_text(encoding="utf-8")
    assert (run_dir / "result.hwpx").exists() and (run_dir / "report.md").exists()


def test_run_refuses_without_password(tmp_path, monkeypatch):
    mod = _load("225_eval_set_run.py")
    monkeypatch.delenv("AURA_EVAL_PW", raising=False)
    d = tmp_path / "s"
    d.mkdir()
    (d / "prompts.txt").write_text("a\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        mod.main([str(d), "--user", "aura_test1"])
    assert mod.main([str(tmp_path / "new"), "--init"]) == 0 and (tmp_path / "new" / "prompts.txt").exists()


def test_prompts_folder_multiline(tmp_path):
    from zzaimy.eval.eval_set import EvalSet
    d = tmp_path / "set" / "prompts"
    d.mkdir(parents=True)
    (d / "002_표.md").write_text("[꼼꼼]\n표를 써 줘\n| 가 | 나 |\n|---|---|\n| 1 | 2 |\n", encoding="utf-8")
    (d / "001_목차.txt").write_text("목차부터 잡아 줘", encoding="utf-8")
    ps = EvalSet(tmp_path / "set").prompts()
    assert [p["name"] for p in ps] == ["001_목차", "002_표"]
    assert ps[1]["effort"] == "deep" and ps[1]["text"].startswith("표를 써 줘\n| 가 | 나 |") and ps[0]["effort"] == "fast"


# ── 양식·서식 점검(12-06) ──
def _hwpx_spans(rows: list[list[tuple[str, int, int]]]) -> bytes:
    """(글, 열 합침, 행 합침) 칸으로 된 표 하나짜리 hwpx — 실제 한글처럼 cellSpan 을 subList 뒤에 둔다."""
    trs = "".join("<hp:tr>" + "".join(
        f'<hp:tc><hp:subList><hp:p><hp:run><hp:t>{t}</hp:t></hp:run></hp:p></hp:subList>'
        f'<hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/></hp:tc>' for t, cs, rs in r) + "</hp:tr>" for r in rows)
    xml = f'<?xml version="1.0"?><hs:sec xmlns:hs="s" xmlns:hp="p"><hp:p><hp:run><hp:tbl>{trs}</hp:tbl></hp:run></hp:p></hs:sec>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Contents/section0.xml", xml)
    return buf.getvalue()


def _fmt(paras):
    return es.format_check(es.hwpx_blocks(_hwpx(paras)))


def test_format_guide_leftovers():
    f = _fmt(["1. 사업 개요", "【작성방법】 사업 목적을 기재하시오", "자율성과지표 : OOO", "ex) 신입생 충원율",
              "담당자 이○○ 교수",                       # 성 뒤 가림은 자리표시가 아니다
              "□ 사업 목적은 지역 산업 인력 양성임", [["구분", "내용"], ["목표", "○○○ 작성 바람"]]])
    assert f["guide_left"] == 4
    assert any("작성방법" in x["text"] for x in f["examples"]["guide_left"])


def test_format_titles_and_numbering():
    f = _fmt(["Ⅰ. 사업 목표", "1. 현황", "1.1 여건", "1.2 분석", "2.1.2 계획", "1.2.2 계획",
              "2. 추진", "2.1 목표", "2.1 목표", "2.1 목표(이어서)", "Ⅱ. 성과", "1. 지표"])
    assert f["dup_titles"] == 1                    # 「2.1 목표」 가 (이어서) 포함 세 번
    assert f["cont_titles"] == 1
    jumps = [x["text"] for x in f["examples"]["num_jumps"]]
    assert "1.2 다음 2.1.2" in jumps and "2.1.2 다음 1.2.2" in jumps and "2.1 다음 2.1" in jumps
    assert not any(j.endswith("다음 1") for j in jumps)          # Ⅱ. 뒤 1. 로 새로 시작하는 것은 정상
    assert es._next_ok((2, 1, 2), (2, 2, 1)) and es._next_ok((2, 1), (2, 1, 1)) and not es._next_ok((2, 1), (2, 3))


def test_format_empty_and_broken_tables():
    f = _fmt([[["구분", "2026", "2027"], ["인원", "", ""], ["예산", "확인 필요", "-"]],      # 값 칸 모두 빔
              [["구분", "2026", "2027"], ["인원", "20명", ""], ["예산", "", ""]],           # 3/4 빔
              [["구분", "내용"], ["목표", "충원율 향상"]],
              [["한 칸 글 상자 안에 긴 본문이 들어 있다. " * 3]]])                       # 한 칸 표는 뺀다
    assert (f["tables"], f["empty_tables"], f["half_empty_tables"], f["broken_tables"]) == (3, 1, 2, 0)
    ok = es.hwpx_blocks(_hwpx_spans([[("머리", 2, 1), ("값", 1, 1)], [("가", 1, 2), ("나", 1, 1), ("다", 1, 1)], [("라", 1, 1), ("마", 1, 1)]]))
    bad = es.hwpx_blocks(_hwpx_spans([[("머리", 1, 1), ("값", 1, 1), ("셋", 1, 1)], [("가", 1, 1), ("나", 1, 1)]]))
    assert ok[0].spans[0] == [(2, 1), (1, 1)]
    assert es.format_check(ok)["broken_tables"] == 0          # 합침을 셈하면 행마다 3열
    assert es.format_check(bad)["broken_tables"] == 1


def test_format_repeats_bullets_pages():
    s = "산업체 공동 교육과정을 운영하여 취업률을 높인다."
    f = _fmt(["1. 추진 계획", s, s, s, "□ 목표 설정", "○ 세부 과제", "1) 첫째 과제", "가. 둘째 과제", "확인 필요",
              "2. 성과", "□ 지표", "- 충원율"])
    assert f["repeat_sentences"] == 1 and f["dup_sentences"] == 1 and f["pending"] == 1
    assert f["mixed_bullets"] == 1 and f["examples"]["mixed_bullets"][0]["section"] == "1. 추진 계획"
    assert f["chars"] > 0 and f["pages"] == round(f["chars"] / es.CHARS_PER_PAGE, 1)


def test_format_compare_in_score_and_text_answer(tmp_path):
    a, r = tmp_path / "answer.txt", tmp_path / "result.hwpx"
    a.write_text("1. 현황\n【작성방법】 현황을 쓴다\n<table>\n<tr><th colspan=\"2\">구분</th></tr>\n<tr><td>인원</td><td>20명</td></tr>\n</table>\n"
                 "| 구분 | 값 |\n| --- | --- |\n| 예산 | 3억 원 |\n", encoding="utf-8")
    r.write_bytes(_hwpx(["1. 현황", "【작성방법】 현황을 쓴다", "자율성과지표 : OOO", [["구분", "값"], ["예산", ""]]]))
    tb = es.format_blocks(a)
    assert [b.kind for b in tb].count("table") == 2 and tb[2].spans[0] == [(2, 1)]
    res = es.score(a, r)
    f = res["summary"]["format"]
    assert "num_hit" in res["summary"] and "recall3" in res["summary"]          # 기존 키는 그대로
    assert f["result"]["guide_left"] == 2 and f["answer"]["guide_left"] == 1 and f["guide_left_extra"] == 1
    assert f["result"]["empty_tables"] == 1 and f["answer"]["empty_tables"] == 0
    assert f["pages_ratio"] is not None
    md = es.report_md(res)
    assert "### 양식·서식" in md and "| 값 칸이 모두 빈 표 | 1 | 0 |" in md and "안내 잔재 · 1. 현황" in md


def test_result_split_only_by_heading_kinds_the_answer_uses():
    """정답에 없는 머리 갈래(본문 「가.」 소제목)로 결과 절을 쪼개지 않는다 — 「3.1.1.」 본문이 「가.」 절로 떨어져 0자로 읽혔다(12-25 v4 1224b)."""
    from zzaimy.eval import eval_set as es
    blocks = es.text_blocks("3.1.1. 추진배경 및 목표\n가. 추진배경 및 필요성\n본교는 학생 역량 데이터를 표준화해 진로 설계에 쓴다. 참여 학생 1,200명.\n3.1.2 프로그램별 추진계획\n본문")
    secs = es.sections(blocks, {"num"})
    assert [s.title for s in secs if s.key] == ["3.1.1. 추진배경 및 목표", "3.1.2 프로그램별 추진계획"]
    assert es.body_chars(secs[0] if secs[0].key else secs[1]) > 30
    assert len([s for s in es.sections(blocks) if s.key]) == 3              # 갈래를 주지 않으면 예전 그대로
