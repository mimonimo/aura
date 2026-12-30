"""절 맡기기(서브 에이전트, ADR-0065 4번) — 지시서 필수 항목, 확인 필요 반환, 관문 거절, off 설정, 라벨 묶음, 근거 압축 폴백."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from tests.test_webhwp import _setup
from zzaimy.app import delegate, llm_budget, webhwp
from zzaimy.app import webhwp_agent as wa
from zzaimy.app import webhwp_templates as wt
from zzaimy.app import webhwp_write as ww


class FakeClient:
    """openai 꼴 가짜 연결 — 보낸 메시지를 남기고 정해 둔 답을 돌려준다(서버 없음 → 문맥 한도는 기본값)."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.sent: list[list[dict]] = []
        self.model = "fake"
        self._extra = {}
        outer = self

        class _Completions:
            def create(self, model, messages, max_tokens, **kw):
                outer.sent.append(messages)
                text = outer.answers.pop(0) if outer.answers else "[본문]\n1) 없음"
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])

        class _Models:
            def list(self):
                raise RuntimeError("서버 없음")

        self.client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()), models=_Models(), base_url="")


def _work(tmp_path, monkeypatch, sid=91):
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, sid, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    out = hw.forms({"query": "사업계획서"})
    tid = None
    for line in out.splitlines():                         # 절 필드가 둘 이상인 양식
        if not line.split() or not line.split()[0].startswith("tpl:"):
            continue
        t = webhwp.get(db, int(line.split()[0][4:]))
        if sum(1 for x in ww.fields(Path(t["path"]).read_bytes()) if x["kind"] == "절") >= 2:
            tid = line.split()[0]
            break
    if tid is None:
        for r in db.list_files(kind="webhwp", limit=8000):
            if webhwp.locked(db, r["id"]) and sum(1 for x in ww.fields(Path(r["path"]).read_bytes()) if x["kind"] == "절") >= 2:
                tid = f"tpl:{r['id']}"
                break
    assert tid, "절이 둘 이상인 공통 양식이 있어야 한다"
    hw.start({"form": tid, "title": "시험 계획서"})
    secs = [x["name"] for x in hw._fields() if x["kind"] == "절"]
    return app, db, hw, secs


def test_brief_fills_required_items_and_returns_unknowns(tmp_path, monkeypatch):
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    app, db, hw, secs = _work(tmp_path, monkeypatch)
    sid = hw.sid
    db.create_chat_session("시험", owner="kim")
    db.add_chat(sid, "user", "AI 교육 사업계획서 써 줘. 대상은 1학년 320명이야.")
    db.set_setting(f"chat_summary:{sid}", json.dumps({"text": "지금 목표:\n- 2027 AI 교육 사업계획서 작성\n확정된 것:\n- 대상 1학년 320명\n진행 상황:\n- 작업본 만듦", "upto": 1}))
    assert hw.write({"field": secs[0], "text": "1) 사업 개요는 AI 기초 교육 확산임"}).startswith("「")
    client = FakeClient(["[본문]\n1) 1학년 320명 대상 AI 기초 교육 운영함\n2) 교과·비교과 연계함\n[확인 필요]\n- 예산 총액: 자료에 없음\n"])
    hw.client, hw.evidence, hw.delegating = client, (lambda: ["대상 1학년 320명"]), True
    dlg = delegate.Delegator(client, db, sid, hw, "AI 교육 사업계획서 써 줘", search=lambda q: [{"title": "공고", "text": "사업 목적은 AI 교육 확산임."}],
                             quality=False)
    out = dlg.run({"section": secs[1], "gist": "추진 방향", "form": "번호 문단", "length": "500자"})
    user = client.sent[0][1]["content"]
    # 코드가 채운 필수 항목 — 메모 목표·확정, 문서 개요, 앞 절 요지, 담당자 원문 인용
    assert "2027 AI 교육 사업계획서 작성" in user and "대상 1학년 320명" in user
    assert "[문서 개요]" in user and secs[0][2:] in user and "(이번 절)" in user
    assert "AI 기초 교육 확산" in user                              # 앞 절 요지(쓴 절의 gist)
    assert "「AI 교육 사업계획서 써 줘" in user                       # 담당자 원문 인용
    assert "맡겨 썼다" in out and "예산 총액" in out and "320" in out  # 짧은 보고 — 쓴 값·확인 필요
    vals = {x["name"]: x["text"] for x in ww.fields(Path(webhwp.get(db, hw.fid())["path"]).read_bytes())}
    assert vals[secs[1]].startswith("1) 1학년 320명")
    log = delegate.load_log(db, sid)
    assert log[-1]["unknown"] == ["예산 총액: 자료에 없음"] and log[-1]["compress"]["method"] == "fallback"


def test_gate_rejects_invented_numbers_and_redo_limit(tmp_path, monkeypatch):
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=92)
    client = FakeClient(["[본문]\n1) 참여 학생 4,500명 목표임\n[확인 필요]\n- 없음"] * 3)
    hw.client, hw.evidence, hw.delegating = client, (lambda: ["자료"]), True
    dlg = delegate.Delegator(client, db, hw.sid, hw, "써 줘", quality=False)
    out = dlg.run({"section": secs[0], "gist": "목표"})
    # 12-11: 서브 글은 메인이 고칠 수 없어 막힌 수치만 「확인 필요」 로 넣는다 — 근거 없는 수치는 문서에 들어가지 않는다
    assert "근거에 없는 수치 4,500 는 「확인 필요」 로 바꿔 넣었다" in out and "쓴 값: 4,500" not in out
    got = {x["name"]: x["text"] for x in hw._fields()}[secs[0]]
    assert "4,500" not in got and "확인 필요" in got
    dlg.run({"section": secs[0], "gist": "목표", "redo_note": "수치 빼기"})
    assert "한 번까지" in dlg.run({"section": secs[0], "gist": "목표"})   # 다시 맡기기는 한 번
    # 양식 예시 글자도 같은 관문
    assert "예시 글자" in wa.check_body("1) ○○대학교 운영", None, 16384)


def test_main_long_write_rejected_when_context_low(tmp_path, monkeypatch):
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=93)
    hw.delegating = True
    d = llm_budget.track()
    d["items"].append({"label": "에이전트 · 9단계", "group": "메인", "in": 12000, "out": 700, "limit": 16384, "trimmed": False})
    long_text = "\n".join(f"{i}) 교육 과정 운영 내용을 자세히 적음" for i in range(1, 60))
    out = hw.write({"field": secs[0], "text": long_text})
    assert out.startswith("쓰지 않았다") and "delegate_section" in out
    assert hw.write({"field": secs[0], "text": "1) 짧은 본문임"}).startswith("「")      # 짧은 본문은 직접
    assert any("문맥: 남은 약 26%" in line for line in hw.state_lines())
    st = "\n".join(hw.state_lines())                                      # 빈 절 수는 범위가 아니다 — 절 하나 요청은 그 절만
    assert "절 하나·특정 절만 부탁했으면 그 절만" in st and "빈 절을 묶어 맡기는 것이 낫다" not in st
    hw.delegating = False                                                   # 맡기기 꺼짐 — 관문 없음, 상태 글에도 없음
    assert hw.write({"field": secs[0], "text": long_text}).startswith("「")
    assert not any("절 맡기기" in line for line in hw.state_lines())
    llm_budget._USAGE.set(None)


def test_off_setting(monkeypatch):
    monkeypatch.setenv("ZZAIMY_DELEGATE", "off")
    assert not delegate.enabled() and delegate.mode() == "off"
    monkeypatch.delenv("ZZAIMY_DELEGATE")
    assert delegate.enabled() and delegate.mode() == "auto"


def test_sub_call_label_groups_as_sub(tmp_path, monkeypatch):
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=94)
    client = FakeClient(["[본문]\n1) 내용임\n[확인 필요]\n- 없음"])
    hw.client, hw.delegating = client, True
    d = llm_budget.track()
    delegate.Delegator(client, db, hw.sid, hw, "써 줘", quality=False).run({"section": secs[0], "gist": "개요"})
    item = d["items"][-1]
    assert item["label"].startswith("서브 · 절 맡기기 · ") and item["group"] == "서브"
    llm_budget._USAGE.set(None)


def test_compress_fallback_and_rerank(monkeypatch):
    pieces = ["《공고》\n사업 목적은 지역 AI 교육 확산임. 날씨가 좋음. 총 사업비는 50,000천원임.",
              "《지침》\n점심 메뉴를 정함. 「AI 융합 인재 양성」 사업과 연계함."]
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    monkeypatch.delenv("ZZAIMY_LLM_RERANK", raising=False)
    text, info = delegate.compress("AI 교육 목적", pieces)
    assert info["method"] == "fallback" and "주소 없음" in info["note"] and "날씨" in text      # 리랭커 없으면 원문 그대로
    from zzaimy.app import rerank
    monkeypatch.setenv("ZZAIMY_RERANK_URL", "http://reranker.invalid/score")

    def fake(query, chunks, text_key="content"):
        sc = [0.9 if "목적" in c["content"] else 0.01 for c in chunks]
        return sorted(zip(chunks, sc), key=lambda x: -x[1])
    monkeypatch.setattr(rerank, "rerank_scored", fake)
    text, info = delegate.compress("AI 교육 목적", pieces)
    assert info["method"] == "rerank" and info["after"] < info["before"]
    assert "목적" in text and "50,000" in text and "AI 융합 인재 양성" in text              # 관련 문장 + 숫자·고유명사 우선 보존
    assert "날씨" not in text and "점심" not in text and "《공고》" in text
    monkeypatch.setattr(rerank, "rerank_scored", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    text, info = delegate.compress("AI 교육 목적", pieces)
    assert info["method"] == "fallback" and "실패" in info["note"] and "날씨" in text


def test_guide_needs_shown_and_missing_noticed_once(tmp_path, monkeypatch):
    """작성방법 상자가 요구한 요소(표·도식·출처) — 상태 글에 보이고, 빠지면 한 번 알린다. 쓴 모양은 meta shape 에 남는다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 95, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "사업계획서"}).splitlines()
               if line.startswith("tpl:") and "사업계획서" in line)
    hw.start({"form": tid, "title": "계획서"})
    needs = hw.needs_map()
    assert needs and all(set(v) <= {"표", "도식", "출처"} for v in needs.values())
    field = next(k for k, v in needs.items() if "출처" in v and k.startswith("절:"))
    assert any("작성방법 요구:" in line for line in hw.state_lines())
    out = hw.write({"field": field, "text": "1) 배경을 적음"})
    assert "작성방법이 요구한" in out and "출처" in out
    out2 = hw.write({"field": field, "text": "1) 배경을 다시 적음"})
    assert "작성방법이 요구한" not in out2                                  # 고쳐 쓰기 안내는 한 번
    hw.write({"field": field, "text": "1) 배경(출처: 기본계획)\n| 구분 | 내용 |\n|---|---|\n| 가 | 나 |\n```도식\n총장\n사업단 → 위원회\n```"})
    sh = webhwp.meta(db, hw.fid())["shape"][field]
    assert sh["tables"] == 1 and sh["diagrams"] == 1 and sh["numbered"] and sh["sources"] and "출처" not in sh["missing"]
    assert wa.needs_of("목표는 성과지표와 연결") == []                        # 「지표」「목표」 의 표 글자는 표 요구가 아니다


def test_outline_then_write_with_numbered_evidence_and_self_check(tmp_path, monkeypatch):
    """쓰기 품질 켬 — 검색어 2~3개로 여러 번 찾고, 번호·쪽 붙인 근거로 [개요] → [본문], 자기 점검이 고친 본문을 쓴다."""
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=96)
    asked = []

    def search(q):
        asked.append(q)
        return [{"title": "기본계획", "text": f"{q} 관련 — 지원 대상은 1학년 학생임. 사업 기간은 2027. 3. ~ 2028. 2.임.", "doc_id": None, "chunk_id": None}]
    client = FakeClient(['{"검색어": ["지원 대상", "추진 일정", "평가 지표"]}',
                         "[요구]\n- 대상·일정\n[분석]\n- 대상 1학년《기본계획》\n[짜임]\n- 1) 대상\n[표·도식]\n- 없음\n[모자람]\n- 없음",
                         "[개요]\n요지: 대상과 일정\n근거: [근거 1]\n표: 필요 없음\n[본문]\n1) 역량 강화함\n[확인 필요]\n- 없음",
                         "[판정] 고침\n[고칠 점]\n- 1 대상이 없음\n[본문]\n1) 1학년 학생 대상 AI 기초 교육 운영함(출처: 기본계획)\n2) 2027. 3. ~ 2028. 2. 운영함\n[확인 필요]\n- 없음"])
    hw.client, hw.evidence, hw.delegating = client, (lambda: ["써 줘"]), True
    dlg = delegate.Delegator(client, db, hw.sid, hw, "써 줘", search=search, quality=True)
    out = dlg.run({"section": secs[0], "gist": "대상과 일정"})
    assert len(asked) == 4 and "지원 대상" in asked and "평가 지표" in asked          # 절 제목+요지 + 27B 검색어 셋
    assert "[요구]" in client.sent[1][0]["content"]                                   # 쓰기 전 분석·작성 계획
    write_prompt = client.sent[2]
    assert "[근거 1]" in write_prompt[1]["content"] and "[근거 4]" in write_prompt[1]["content"]
    assert "[개요]" in write_prompt[0]["content"] and "출처" in write_prompt[0]["content"]
    assert "먼저 세운 분석·작성 계획" in write_prompt[1]["content"]
    assert "기준표" in client.sent[3][0]["content"]
    vals = {x["name"]: x["text"] for x in hw._fields()}
    assert vals[secs[0]].startswith("1) 1학년 학생 대상")                             # 자기 점검이 고친 본문
    rec = delegate.load_log(db, hw.sid)[-1]
    assert rec["queries"] == ["지원 대상", "추진 일정", "평가 지표"] and rec["check"]["used"] and "대상과 일정" in rec["outline"]
    assert "자기 점검 고침(고쳐 씀)" in out


def test_self_check_rewrite_with_invented_number_keeps_first_body(tmp_path, monkeypatch):
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=97)
    client = FakeClient(["[요구]\n- 대상·일정\n[분석]\n- 대상 1학년《기본계획》\n[짜임]\n- 1) 대상\n[표·도식]\n- 없음\n[모자람]\n- 없음",
                         "[개요]\n요지\n[본문]\n1) 교육 운영함\n[확인 필요]\n- 없음",
                         "[판정] 고침\n[고칠 점]\n- 1 수치 없음\n[본문]\n1) 학생 4,500명 교육 운영함\n[확인 필요]\n- 없음"])
    hw.client, hw.evidence, hw.delegating = client, (lambda: ["써 줘"]), True
    dlg = delegate.Delegator(client, db, hw.sid, hw, "써 줘", quality=True)      # 찾기 없음 — 검색어 호출도 없다
    dlg.run({"section": secs[0], "gist": "운영"})
    assert {x["name"]: x["text"] for x in hw._fields()}[secs[0]] == "1) 교육 운영함"
    chk = delegate.load_log(db, hw.sid)[-1]["check"]
    assert chk["verdict"] == "고침" and chk["used"] is False and "4,500" in chk["kept_why"]


def test_parallel_delegation_respects_slots(tmp_path, monkeypatch):
    """여러 절 동시 맡기기 — 한 번에 맡긴 절은 모두 쓰되, 연결별 동시 상한을 넘지 않게 빈 자리가 나는 대로 이어 쓴다(11-10 큐).
    쓰기(작업본 고치기)는 이 흐름에서 하나씩 모두 들어간다."""
    import threading
    import time as _t
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=98)
    if len(secs) < 4:
        secs = secs + secs[:4 - len(secs)]
    a, b = FakeClient(["[본문]\n1) 가 내용임\n[확인 필요]\n- 없음"] * 6), FakeClient(["[본문]\n1) 나 내용임\n[확인 필요]\n- 없음"] * 6)
    live, peak, lk = {}, {}, threading.Lock()
    for c in (a, b):
        inner = c.client.chat.completions.create

        def slow(*args, _c=c, _inner=inner, **kw):
            with lk:
                live[id(_c)] = live.get(id(_c), 0) + 1
                peak[id(_c)] = max(peak.get(id(_c), 0), live[id(_c)])
            _t.sleep(0.05)
            try:
                return _inner(*args, **kw)
            finally:
                with lk:
                    live[id(_c)] -= 1
        c.client.chat.completions.create = slow
    hw.client, hw.delegating = a, True
    dlg = delegate.Delegator(a, db, hw.sid, hw, "써 줘", pool=[(b, 2), (a, 1)], quality=False)
    assert dlg.slots() == [b, a, b]
    uniq = list(dict.fromkeys(secs))[:4]
    out = dlg.run({"sections": [{"section": n, "gist": "내용"} for n in uniq]})
    wrote = [n for n in uniq if {x["name"]: x["text"] for x in hw._fields()}[n]]
    assert len(wrote) == len(uniq)                                    # 동시 상한(3)을 넘는 넷째 절도 이어서 쓴다
    assert len(b.sent) + len(a.sent) == len(uniq)
    assert peak.get(id(b), 0) <= 2 and peak.get(id(a), 0) <= 1         # 연결별 동시 상한
    assert "넘은 절은 맡기지 않았다" not in out
    monkeypatch.setenv("ZZAIMY_DELEGATE_PARALLEL", "3")
    assert delegate.conn_cap(a) == 3 and delegate.parallel_on()
    monkeypatch.setenv("ZZAIMY_DELEGATE_PARALLEL", "0")
    assert not delegate.parallel_on()


def test_revise_checklist_gate_retries_then_writes(tmp_path, monkeypatch):
    """고쳐 쓰기 — 27B 가 지시를 점검표로, 코드는 바뀜·길이 방향·표 유무를 센다. 어기면 까닭을 붙여 한 번 다시 청한다."""
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=99)
    hw.evidence = lambda: ["일정은 표로 정리해 줘"]
    assert hw.write({"field": secs[0], "text": "1) 준비 단계 운영함\n2) 평가 단계 운영함"}).startswith("「")
    client = FakeClient(['{"의도": "일정을 표로", "길이": "그대로", "표": "넣음", "더할 항목": [], "검색어": []}',
                         "[본문]\n1) 준비 단계 운영함\n2) 평가 단계 운영함\n[확인 필요]\n- 없음",
                         "[본문]\n1) 추진 일정\n| 단계 | 내용 |\n|---|---|\n| 준비 | 과정 설계 |\n| 평가 | 성과 점검 |\n[확인 필요]\n- 없음"])
    hw.client = client
    rev = delegate.Reviser(client, db, hw.sid, hw, "일정은 표로 정리해 줘")
    out = rev.run({"field": secs[0], "instruction": "일정은 표로 정리"})
    assert "고쳐 썼다" in out and "표 0 → 1" in out
    retry = client.sent[2]
    assert "지금 글과 같다" in retry[-1]["content"]                                     # 첫 답이 그대로라 다시 청함
    assert "[지금 글" in client.sent[1][1]["content"] and "준비 단계 운영함" in client.sent[1][1]["content"]
    rec = delegate.load_log(db, hw.sid)[-1]
    assert rec["kind"] == "revise" and rec["written"] and len(rec["tries"]) == 2
    assert webhwp.meta(db, hw.fid())["shape"][secs[0]]["tables"] == 1
    # 비어 있는 절은 고쳐 쓰기가 아니다
    if len(secs) > 1:
        assert "아직 비어" in rev.run({"field": secs[1], "instruction": "더 구체적으로"})


def test_revise_problems_and_invented_numbers_block(tmp_path, monkeypatch):
    base_ = "1) 교육 운영함 " + "가" * 90
    p = delegate.revise_problems({"길이": "늘림", "표": "그대로", "더할 항목": ["운영 시기"]}, base_, base_ + "더")
    # 1.05배 넘게 늘면 길이 조건은 통과(12-30 v4 1232 요청 10: 절 전체 1.15배 요구로 두 번 거절)
    assert not any("길이를 늘려야" in x for x in delegate.revise_problems({"길이": "늘림"}, base_, base_ + "나" * 10))
    # 한자 낱말은 더할 항목 점검에서 뺀다
    assert not any("技術" in x for x in delegate.revise_problems({"길이": "그대로", "더할 항목": ["技術"]}, base_, base_))
    assert any("길이를 늘려야" in x for x in p) and any("운영 시기" in x or "시기" in x for x in p)
    assert delegate.revise_problems({"길이": "줄임"}, "1) " + "가" * 100, "1) " + "가" * 50) == []
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=100)
    hw.evidence = lambda: ["더 구체적으로"]
    hw.write({"field": secs[0], "text": "1) 교육 운영함"})
    client = FakeClient(['{"길이": "늘림"}'] + ["[본문]\n1) 학생 4,500명 대상 교육을 매주 운영함\n[확인 필요]\n- 없음"] * 2)
    hw.client = client
    out = delegate.Reviser(client, db, hw.sid, hw, "더 구체적으로").run({"field": secs[0], "instruction": "더 구체적으로"})
    assert "고쳐 썼다" in out and "근거에 없는 수치 4,500 는 「확인 필요」 로 바꿔 넣었다" in out   # 12-11: 수치만 막히면 그 수치만 바꿔 넣음
    got = {x["name"]: x["text"] for x in hw._fields()}[secs[0]]
    assert "4,500" not in got and "확인 필요" in got


def test_resolve_number_and_state_guidance(tmp_path, monkeypatch):
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=101)
    import re as _re
    nums = [_re.match(r"^절:\s*(\d+)\.\s", n).group(1) for n in secs if _re.match(r"^절:\s*\d+\.\s", n)]
    once = [k for k in nums if nums.count(k) == 1]
    twice = [k for k in nums if nums.count(k) > 1]
    if once:
        assert hw.resolve_number(f"{once[0]}번 절") == next(n for n in secs if n.startswith(f"절:{once[0]}. "))
    if twice:
        assert hw.resolve_number(f"{twice[0]}번 절") is None                 # 같은 번호 절이 여럿이면 정하지 않는다(에이전트가 이름으로 짚는다)
    assert hw.resolve_number("추진 일정") is None
    hw.revising, hw.delegating, hw.delegate_cap = True, True, 3
    st = "\n".join(hw.state_lines())
    assert "hwp_revise" in st and "sections" in st


def test_parse_sub_header_only_at_line_start():
    raw = ("[개요]\n- 비전: [확인 필요] 문구 없음\n[본문]\n| 구분 | 내용 |\n|---|---|\n| 비전 | [확인 필요] |\n[확인 필요]\n- 비전 문구: 근거 없음")
    body, unk = delegate.parse_sub(raw)
    assert body.startswith("| 구분 |") and "| 비전 | [확인 필요] |" in body and unk == ["비전 문구: 근거 없음"]
    assert delegate.parse_sub("1) 내용임\n[확인 필요]\n- 없음") == ("1) 내용임", [])
    assert delegate.revise_problems({"길이": "그대로", "더할 항목": ["취업 통계"]}, "1) 가", "1) 나", ["취업 통계: 근거 없음"]) == []


def test_parallel_delegation_commits_in_document_order(tmp_path, monkeypatch):
    """절 여럿 동시 맡기기 — 쓰기는 함께 하되 작업본에는 문서 차례대로 넣는다(12-14 사용자 「뒷쪽 하고 앞쪽 하고」, 11-09 의 끝난 차례 넣기를 바꿈)."""
    import time as _t
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=99)
    uniq = list(dict.fromkeys(secs))[:2]
    assert len(uniq) == 2

    class Slow(FakeClient):
        def __init__(self, answers):
            super().__init__(answers)
            create = self.client.chat.completions.create

            def slow_create(model, messages, max_tokens, **kw):
                _t.sleep(0.4)                              # 앞 절이 늦게 끝나도 뒤 절이 먼저 들어가지 않는다
                return create(model, messages, max_tokens, **kw)
            self.client.chat.completions.create = slow_create

    slow, fast = Slow(["[본문]\n1) 느린 절 내용임\n[확인 필요]\n- 없음"]), FakeClient(["[본문]\n1) 빠른 절 내용임\n[확인 필요]\n- 없음"])
    hw.client, hw.delegating = fast, True
    dlg = delegate.Delegator(fast, db, hw.sid, hw, "써 줘", pool=[(slow, 1), (fast, 1)], quality=False)
    seen = []
    commit = dlg._commit

    def spy(job):
        seen.append(job["section"])
        return commit(job)
    dlg._commit = spy
    out = dlg.run({"sections": [{"section": n, "gist": "내용"} for n in uniq]})
    assert seen == uniq                                    # 문서 차례대로 들어갔다
    vals = {x["name"]: x["text"] for x in hw._fields()}
    assert "느린 절" in vals[uniq[0]] and "빠른 절" in vals[uniq[1]]
    assert out.index(uniq[0][2:]) < out.index(uniq[1][2:])     # 보고는 맡긴 차례대로


def test_table_section_streams_text_preview_then_writes_table(tmp_path, monkeypatch):
    """표 든 절 — 글 판을 칸 길로 먼저 흘려 보이고(쓰는 모습), 그다음 표째 저장한다(11-09)."""
    from zzaimy.app import webhwp_coedit as ce
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=97)
    monkeypatch.setattr(wa.HwpTools, "STREAM_PACE", 0.001)
    monkeypatch.setattr(wa.HwpTools, "_watched", lambda self, fid: True)       # 누가 기안기로 열어 둔 때(쓰는 모습을 보인다)
    sent = []
    orig = ce.SectionStream.write

    def spy(self, text):
        sent.append(text)
        return orig(self, text)
    monkeypatch.setattr(ce.SectionStream, "write", spy)
    body = "추진 일정은 다음과 같음\n\n| 구분 | 기간 |\n|---|---|\n| 1학기 | 2027. 3. ~ 2027. 8. |\n| 2학기 | 2027. 9. ~ 2028. 2. |"
    out = hw.write({"field": secs[0], "text": body})
    assert out.startswith("「"), out
    assert len(sent) > 2 and sent[-1] == "추진 일정은 다음과 같음"             # 글만 흘리고 표는 흘리지 않는다(평문 표 줄이 표 위에 보이지 않게)
    assert not any("1학기" in x for x in sent)
    assert sent[0] and len(sent[0]) < len(sent[-1])                           # 조금씩
    assert wa.HwpTools.preview_text(body) == "추진 일정은 다음과 같음"
    # 개조식 줄은 깊이만큼 앞을 띄워 흘린다(곧 들어갈 단계 들여쓰기와 비슷하게)
    assert wa.HwpTools.preview_text("가. 목적\n1) 역량 강화\n2) 질 제고\n나. 대상").splitlines() == [
        "\u3000가. 목적", "\u3000\u30001) 역량 강화", "\u3000\u30002) 질 제고", "\u3000나. 대상"]
    import io
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(Path(webhwp.get(db, hw.fid())["path"]).read_bytes()))
    xml = "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.startswith("Contents/section"))
    assert "1학기" in xml and "<hp:tbl" in xml                              # 파일에는 표째 들어갔다
    assert "1학기   2027" not in xml                                           # 흘려 보인 글 판은 파일에 남지 않았다


def test_unwatched_document_skips_write_animation(tmp_path, monkeypatch):
    """문서를 연 사람이 없으면 흘려 쓰기를 하지 않는다 — 글만 든 절은 칸 길로 한 번에, 표 든 절의 글 판은 건너뛴다(12-22). 결과 글은 같다."""
    from zzaimy.app import webhwp_coedit as ce
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=98)
    assert hw._watched(hw.fid()) is False
    sent = []
    orig = ce.SectionStream.write

    def spy(self, text):
        sent.append(text)
        return orig(self, text)
    monkeypatch.setattr(ce.SectionStream, "write", spy)
    plain = "지역 기업의 인공지능 활용 수요가 늘어 실무 인재 양성이 필요하다. " * 6
    assert hw.write({"field": secs[0], "text": plain}).startswith("「")
    assert len(sent) == 1 and ww.field_values(Path(webhwp.get(db, hw.fid())["path"]).read_bytes())[secs[0]].strip()
    sent.clear()
    body = "추진 일정은 다음과 같음\n\n| 구분 | 기간 |\n|---|---|\n| 1학기 | 2027. 3. ~ 2027. 8. |"
    assert hw.write({"field": secs[1], "text": body}).startswith("「")
    assert sent == []


def test_append_with_existing_subheading_replaces_that_block(tmp_path, monkeypatch):
    """append 글이 절에 이미 있는 소제목(1.2.)으로 시작하면 끝에 또 붙이지 않고 그 덩이를 바꾼다 — 없던 소제목은 뒤에 잇는다(12-22 v4 요청 10)."""
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=99)
    monkeypatch.setattr(wa.HwpTools, "_watched", lambda self, fid: False)
    a_ = "지역 산업 인력 수요가 늘어 실무 인재 양성이 시급하다고 분석함."
    b_ = "충원율이 꾸준히 높게 유지되어 안정적인 모집 기반을 갖춤."
    c_ = "졸업생 취업률이 전국 평균을 웃돌아 현장 맞춤 교육의 성과를 보여 줌."
    d_ = "산학 협력 경험을 바탕으로 특성화 분야 교육을 넓혀 나감."
    assert hw.write({"field": secs[0], "text": f"1.1. 대외 여건\n{a_}\n\n1.2. 대내 여건\n{b_}"}).startswith("「")
    assert hw.write({"field": secs[0], "append": True, "text": f"1.2. 대내 여건\n{c_}"}).startswith("「")
    body = hw.current_body(secs[0])
    assert body.count("1.2. 대내 여건") == 1 and a_ in body and c_ in body and b_ not in body, body
    assert hw.write({"field": secs[0], "append": True, "text": f"1.3. 종합\n{d_}"}).startswith("「")
    body = hw.current_body(secs[0])
    assert body.index(c_) < body.index(d_) and body.count("1.2. 대내 여건") == 1


def test_project_search_includes_this_chats_work_copy(tmp_path, monkeypatch):
    # 「이 사업계획서를 바탕으로 공문」 — 방금 쓴 작업본 글이 search source=project 에 나와야 한다(11-09 운영 대화 161: 찾지 못함 되풀이)
    import json as _json
    from fastapi.testclient import TestClient
    from tests.test_doc_agent_tools import _step, _use_agent
    from tests.test_webhwp import _login
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    monkeypatch.setenv("ZZAIMY_DOC_AGENT", "1")
    # 문맥 한도가 기본값(작음)이면 에이전트 프롬프트가 넘쳐 줄이기 호출이 가짜 모델의 첫 걸음(search)을 가져간다 — 실제 서빙 한도로 둔다
    from zzaimy.app import llm_budget as _lb
    monkeypatch.setenv("ZZAIMY_WRITER_CONTEXT", "262144")
    monkeypatch.setattr(_lb, "_LEN_CACHE", {})
    from tests.test_webhwp import _setup as _s
    app0 = _s(tmp_path, monkeypatch)
    db = app0.state.db
    pid = db.create_project("교육", "가상 융합 교육 사업", owner="kim")
    db0_sid = db.create_chat_session("공문 대화", project_id=pid, owner="kim")
    from zzaimy.app import webhwp_templates as _wt
    _wt.ensure_all(db, Path(app0.state.data_dir))
    hw = wa.HwpTools(db, Path(app0.state.data_dir), db0_sid, "kim", "기획처", db.get_project(pid), lambda: [])
    out = hw.forms({"query": "사업계획서"})
    tid = next(line.split()[0] for line in out.splitlines() if line.split() and line.split()[0].startswith("tpl:"))
    hw.start({"form": tid, "title": "가상 융합 교육 사업계획서"})
    sec = next(x["name"] for x in hw._fields() if x["kind"] == "절")
    hw.write({"field": sec, "text": "1) 가상 융합 교육은 1학년 전체를 대상으로 기초 코딩과 데이터 문해 과정을 한 학기 동안 운영함\n2) 운영 성과는 이수율과 만족도로 점검함"})
    _use_agent(monkeypatch, [_step("search", source="project", query="융합 교육 운영 과정", **{"for": "공문 근거"}), _step("finish", message="끝")])
    c = TestClient(app0)
    assert _login(c, "kim", "pass-12345678")
    c.post("/chat/send", data={"question": "이 사업계획서 내용으로 내부 보고 공문 써 줘", "session_id": str(db0_sid)}, follow_redirects=False)
    eps = sorted(tmp_path.rglob("doc_agent_episodes.jsonl"))
    assert eps, "에이전트 기록이 없다"
    obs = _json.loads(eps[-1].read_text(encoding="utf-8").splitlines()[-1])["steps"][0]["observation"]
    assert "작업본" in obs and "기초 코딩" in obs


def test_sub_evidence_carries_fact_ledger(tmp_path, monkeypatch):
    """서브 근거 앞에 메인이 모은 실적 장부(문서별 인용 + 묶음 결과)가 그대로 붙는다(11-23 15차: 장부에 있는 인원을 서브가 「미기재」 로 적음)."""
    from zzaimy.app import fact_ledger as fl
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=95)
    fl.save(db, 95, {"items": ["활동", "참여 인원"], "docs": {"1:x": {"title": "파이썬 기초 집중 캠프(1기) 결과 보고",
                                                                     "records": [{"활동": "캠프", "참여 인원": "학생 42명", "quote": "참여 인원 | 학생 42명"}]}},
                     "aggregates": ["4월: 참여 인원 42"]})
    d = delegate.Delegator(FakeClient([]), db, 95, hw, "써 줘", search=lambda q: [])
    text, info, raw = d._evidence(secs[0], "월별 실적", 20000)
    assert text.startswith("[모은 실적 장부") and "학생 42명" in text and "4월: 참여 인원 42" in text
    assert info.get("ledger_chars") and any("학생 42명" in r for r in raw)


def test_write_same_text_again_says_nothing_changed(tmp_path, monkeypatch):
    # 12-05 52차 E: 「결과 부분 늘려 줘」 에 앞 글과 같은 글을 다시 넣고 「다시 정리했다」 고 답했다 — 도구가 같은 글·안 늘어남을 알린다
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    app, db, hw, secs = _work(tmp_path, monkeypatch)
    body = "1) 출석 확인 시간을 7분에서 25초로 줄였음\n2) 만족도 4.3점을 받았음"
    assert "썼다" in hw.write({"field": secs[0], "text": body})
    hw.request = "결과 부분 좀 더 자세히 늘려 줘"
    out = hw.write({"field": secs[0], "text": body})
    assert "똑같은 글" in out and "바뀐 것이 없다" in out
    out2 = hw.write({"field": secs[0], "text": "1) 출석 확인 시간을 줄였음"})
    assert "늘지 않았다" in out2


def test_revise_does_not_write_backwards_length(tmp_path, monkeypatch):
    # 12-05 52차 E: 「늘려 줘」 에 두 번 다 줄인 글(376→325자)을 넣어 절이 더 짧아졌다 — 반대 방향 글은 넣지 않는다
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=101)
    long_ = "1) 출석 확인 시간을 7분에서 25초로 줄였음\n2) 3개 강의 120명이 시범 운영에 참여했음\n3) 만족도 4.3점을 받았음"
    hw.evidence = lambda: [long_]
    hw.write({"field": secs[0], "text": long_})
    client = FakeClient(['{"길이": "늘림"}'] + ["[본문]\n1) 출석 확인 시간을 25초로 줄였음\n[확인 필요]\n- 없음"] * 2)
    hw.client = client
    out = delegate.Reviser(client, db, hw.sid, hw, "더 자세히 늘려 줘").run({"field": secs[0], "instruction": "더 자세히 늘려 줘"})
    assert "고쳐 쓰지 못했다" in out and "반대로" in out
    assert "3개 강의" in {x["name"]: x["text"] for x in hw._fields()}[secs[0]]


def test_fact_style_rules_shared_by_write_check_revise():
    """12-06 r66~r72 — 장면·원인·감정을 지어 분량을 채움, 끝 교훈 문장, 출처 꼬리, 관문에 막히면 자료 값을 바꿈, 절끼리 되풀이.
    쓰기·고쳐 쓰기는 같은 규칙(FACT_RULES)을, 점검은 같은 기준을 본다."""
    for sysmsg in (delegate.SUB_SYSTEM, delegate.REVISE_SYSTEM):
        assert delegate.FACT_RULES in sysmsg and "{FACT_RULES}" not in sysmsg
    r = delegate.FACT_RULES
    for w in ("사건·장면·과정·원인·결과·생각·느낌", "문장마다 대응하는 자료 줄", "자료 원문과 같은 값이면 바꾸지 않는다",
              "요약·교훈 문장을 덧붙이지 않는다", "1인칭", "[문서 개요]의 다른 절 제목", "「(출처: …)」 꼬리를 달지 않는다", "- 분량:"):
        assert w in r, w
    c = delegate.CHECK_SYSTEM
    assert "문장마다 대응하는 자료 줄" in c and "6. 절 제목" in c and "7. 문체" in c and "원문의 값을 다른 값으로 바꾸지" in c
    assert "출처 꼬리를 단다" not in delegate.QUALITY_RULES and "출처 꼬리를 단다" not in delegate.REVISE_SYSTEM
    assert "꼬리는 살린다" not in delegate.REVISE_SYSTEM


def test_cited_sources_from_outline_numbers():
    raw = ["[근거 1] 《기본계획》 3쪽\n본문", "[근거 2] 《운영 결과》\n본문", "메인 메모"]
    assert delegate.cited_sources("근거: [근거 2], [근거 1]", raw) == ["《운영 결과》", "《기본계획》 3쪽"]
    assert delegate.cited_sources("근거 1·2", raw) == ["《기본계획》 3쪽", "《운영 결과》"]
    assert delegate.cited_sources("근거 9", raw) == [] and delegate.cited_sources("", raw) == []


def test_delegate_reports_sources_and_short_note_without_tail(tmp_path, monkeypatch):
    """본문엔 출처 꼬리 없이 — 개요의 근거 번호를 보고·기록에 「쓴 근거」 로. 자료가 모자라 짧게 썼다는 알림은 늘리라고 되돌리지 않는다.
    점검에는 [문서 개요]를 함께 준다(절 제목에 맞는가)."""
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=131)

    def search(q):
        return [{"title": "기본계획", "text": "지원 대상은 1학년 학생임.", "doc_id": None, "chunk_id": None}]
    client = FakeClient(['{"검색어": []}',
                         "[요구]\n- 대상·일정\n[분석]\n- 대상 1학년《기본계획》\n[짜임]\n- 1) 대상\n[표·도식]\n- 없음\n[모자람]\n- 없음",
                         "[개요]\n요지: 대상\n근거: [근거 1]\n[본문]\n1) 1학년 학생 대상 운영함\n[확인 필요]\n- 분량: 자료가 모자라 짧게 씀(운영 결과)",
                         "[판정] 통과"])
    hw.client, hw.evidence, hw.delegating = client, (lambda: ["써 줘"]), True
    dlg = delegate.Delegator(client, db, hw.sid, hw, "써 줘", search=search, quality=True)
    out = dlg.run({"section": secs[0], "gist": "대상", "length": "1500자"})
    assert "쓴 근거: 《기본계획》" in out
    assert "자료가 모자라 짧게 썼다고 알렸다" in out and "redo_note 로 더 쓰게" not in out
    assert "비운 칸·확인 필요: 없음" in out                                           # 분량 알림은 묻는 값이 아니다
    assert "[문서 개요]" in client.sent[-1][1]["content"] and secs[-1][2:] in client.sent[-1][1]["content"]
    rec = [r for r in delegate.load_log(db, hw.sid) if r.get("section") == secs[0]][-1]
    assert rec["sources"] == ["《기본계획》"]


def test_revise_short_note_skips_lengthen_but_not_shrink():
    plan = {"길이": "늘림"}
    before, after = "1) " + "가" * 100, "1) " + "가" * 105
    assert any("길이를 늘려야" in x for x in delegate.revise_problems(plan, before, after, []))
    assert delegate.revise_problems(plan, before, after, ["분량: 자료가 모자라 짧게 씀"]) == []
    assert any("길이를 늘려야" in x for x in delegate.revise_problems(plan, before, "1) " + "가" * 60, ["분량: 자료가 모자람"]))
    assert delegate.short_noted(["분량: 모자람"]) and not delegate.short_noted(["대상 인원: 필요"])


def test_brief_lists_sibling_gists_so_sections_do_not_repeat():
    """함께 맡긴 다른 절의 요지를 건넨다 — 나눠 동시에 쓰면 같은 한계·기간을 절마다 되풀이했다(12-07 캡스톤)."""
    from zzaimy.app import delegate as d
    b = dict(section="절:1. 개요", rules="", gist="배경", form="", marks="", institution="", length="", goal="g",
             confirmed="c", outline="o", prev="p", quotes="q", siblings="- 4) 설계 검증: 한계와 남은 과제")
    t = d.render_brief(b, 100000)
    assert "함께 맡긴 다른 절" in t and "한계와 남은 과제" in t and "[담당자 원문 인용]" in t
    b.pop("siblings")
    assert "함께 맡긴 다른 절" not in d.render_brief(b, 100000)


def test_diagram_asks_pulled_from_evidence():
    """근거 속 도식 계획 줄을 따로 뽑는다(12-07: 메모의 「도식: … 새로 작성」 을 지시로 여겨 그리지 않음)."""
    from zzaimy.app.delegate import diagram_asks
    ev = "방향: 코어기업 채용 연계\n도식: 비전 체계도, 추진체계도 — 새로 작성\n그림: 수급 전망 인포그래픽\n본문 글"
    assert diagram_asks(ev) == ["비전 체계도, 추진체계도 — 새로 작성", "수급 전망 인포그래픽"]
    assert diagram_asks("도식 블록이 없다") == []


def test_redo_reuses_same_plan_and_queries_prompt(tmp_path, monkeypatch):
    """관문에 막혀 다시 맡긴 절 — 검색어·계획 지시가 똑같으면 앞 답을 쓰고 다시 부르지 않는다(12-08 v4: 맡김마다 같은 계획을 다시 받음).
    쓰기는 메인의 검토(redo_note)를 붙여 새로 한다."""
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    monkeypatch.setattr(delegate.effort, "self_check", lambda: False)
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=98)
    plan = "[요구]\n- 대상\n[분석]\n- 대상 1학년\n[짜임]\n- 1) 대상\n[표·도식]\n- 없음\n[모자람]\n- 없음"
    client = FakeClient(['{"검색어": ["지원 대상"]}', plan, "[개요]\n요지\n[본문]\n1) 학생 4,500명 교육함\n[확인 필요]\n- 없음",
                         "[개요]\n요지\n[본문]\n1) 1학년 교육 운영함\n[확인 필요]\n- 없음"])
    hw.client, hw.evidence, hw.delegating = client, (lambda: ["써 줘"]), True
    search = lambda q: [{"title": "기본계획", "text": "지원 대상은 1학년 학생임.", "doc_id": None, "chunk_id": None}]
    dlg = delegate.Delegator(client, db, hw.sid, hw, "써 줘", search=search, quality=True)
    assert "「확인 필요」 로 바꿔 넣었다" in dlg.run({"section": secs[0], "gist": "대상"})   # 12-11: 막힌 수치만 바꿔 넣음
    assert len(client.sent) == 3                                        # 검색어 · 계획 · 쓰기
    dlg.run({"section": secs[0], "gist": "대상", "redo_note": "수치 빼기"})
    assert len(client.sent) == 4                                        # 다시 맡김은 쓰기 한 번만
    assert "수치 빼기" in client.sent[3][1]["content"] and "먼저 세운 분석·작성 계획" in client.sent[3][1]["content"]
    assert {x["name"]: x["text"] for x in hw._fields()}[secs[0]] == "1) 1학년 교육 운영함"
    assert set(delegate.load_log(db, hw.sid)[-1]["reused"]) == {"검색어", "계획"}


def test_write_records_stage_times(tmp_path, monkeypatch):
    """걸음 기록의 단계별 시간(step_timing) — 그릇을 열면 쓰기의 관문·저장 같은 단계가 남고, 열지 않으면 아무것도 하지 않는다."""
    from zzaimy.app import step_timing
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=99)
    hw.evidence = lambda: ["써 줘"]
    monkeypatch.setattr(step_timing, "_clock", iter(range(0, 10_000, 1)).__next__)   # 단계마다 1초씩 흐른 셈
    tk = step_timing.begin()
    assert hw.write({"field": secs[0], "text": "| 구분 | 내용 |\n|---|---|\n| 대상 | 1학년 |"}).startswith("「")
    got = step_timing.end(tk)
    assert {"쓰기 · 관문", "쓰기 · 채우기", "쓰기 · 저장"} <= set(got)
    assert hw.write({"field": secs[1], "text": "1) 운영함"}).startswith("「")      # 그릇 없이도 그대로


def test_main_write_warns_once_before_shrinking_long_section(tmp_path, monkeypatch):
    """글이 있는 절을 절반 넘게 줄여 덮어쓰면 한 번 알리고, 같은 호출을 다시 부르면 쓴다(12-12 회차 12 요청 19)."""
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    app, db, hw, secs = _work(tmp_path, monkeypatch)
    long_ = "\n".join(f"{i}) 의견 수렴 채널을 운영하고 결과를 심의 자료로 반영하는 절차를 정례화함 {i}" for i in range(1, 15))
    assert hw.write({"field": secs[0], "text": long_}).startswith("「")
    short = {"field": secs[0], "text": "1) 아래 절 참조"}
    first = hw.write(short)
    assert first.startswith("쓰지 않았다") and "append: true" in first and "hwp_revise" in first
    assert hw.write(short).startswith("「")                                      # 같은 호출 다시 — 쓴다
    hw.request = "1.2 절 짧게 줄여 줘"
    assert hw.write({"field": secs[0], "text": long_}).startswith("「")
    assert hw.write({"field": secs[0], "text": "1) 줄인 글"}).startswith("「")          # 줄이라는 요청이면 알리지 않는다


def test_brief_names_place_and_child_fields():
    """같은 이름 칸이 프로그램마다 있을 때 자리(프로그램)와 아래 칸을 지시서에 — 회차 12 검수: 다른 프로그램 내용, 위 칸에 아래 칸 본문 통째로."""
    class HW:
        def _paths(self):
            base = ["Ⅱ. 사업추진 계획", "2. 특성화", "2.3. 인재육성", "2.3.2 프로그램별 추진계획"]
            return {"절:1) 유연학사제도 혁신": base, "절:(1) 5개년 추진계획#8": base + ["1) 유연학사제도 혁신"],
                    "절:(2) 1단계 세부 추진계획#8": base + ["1) 유연학사제도 혁신"], "절:2) 역량인증 제도": base,
                    "절:(2) 1단계 세부 추진계획#14": base + ["2) 역량인증 제도"]}
    place, kids, others = delegate.field_place(HW(), "절:(2) 1단계 세부 추진계획#14")
    assert place.endswith("2) 역량인증 제도 › (2) 1단계 세부 추진계획") and kids == [] and others == ["1) 유연학사제도 혁신"]
    place, kids, _ = delegate.field_place(HW(), "절:1) 유연학사제도 혁신")
    assert kids == ["(1) 5개년 추진계획", "(2) 1단계 세부 추진계획"]
    txt = delegate.render_brief({"section": "절:1) 유연학사제도 혁신", "place": place, "kids": kids, "gist": "", "form": "", "length": "",
                                 "goal": "", "confirmed": "", "outline": "", "prev": "", "quotes": ""}, 20000)
    assert "이 칸의 자리" in txt and "개요만 짧게" in txt and "(1) 5개년 추진계획 / (2) 1단계 세부 추진계획" in txt


def test_write_strips_evidence_number_tags(tmp_path, monkeypatch):
    """서브의 근거 번호 꼬리표(「[근거 3]」)는 본문에 넣지 않는다(12-12 쪽 그림 점검: 39곳)."""
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    app, db, hw, secs = _work(tmp_path, monkeypatch)
    assert hw.write({"field": secs[0], "text": "1) 충원율은 100%를 유지함 [근거 3]\n2) 취업률은 높음 [근거 9][근거 3]\n3) 협약 5건 [근거 2, 5]"}).startswith("「")
    body = hw.current_body(secs[0])
    assert "근거 3" not in body and "[근거" not in body and "충원율은 100%를 유지함" in body


def test_delegate_warns_when_gist_belongs_to_other_program():
    """프로그램① 칸에 프로그램② 요지를 짝지으면 맡기기 전에 한 번 알린다(12-13 회차 12 요청 29)."""
    class HW:
        def _paths(self):
            base = ["Ⅱ. 사업추진 계획", "3. 진로 취업", "3.2. 채용직결 매칭", "3.2.2 프로그램별 추진계획"]
            return {"절:1) 산학협력 거버넌스 기반 채용수요 DB 구축 및 운영": base,
                    "절:2) 채용직결 매칭 및 유지취업 관리": base,
                    "절:(2) 1단계 세부 추진계획#18": base + ["1) 산학협력 거버넌스 기반 채용수요 DB 구축 및 운영"],
                    "절:(2) 1단계 세부 추진계획#21": base + ["2) 채용직결 매칭 및 유지취업 관리"]}
    dl = delegate.Delegator.__new__(delegate.Delegator)
    dl.hw = HW()
    bad = [{"section": "(2) 1단계 세부 추진계획#18", "gist": "프로그램2 채용직결 매칭데이·유지취업 관리 1단계 목표"}]
    out = dl._program_mismatch(bad)
    assert "맡기지 않았다" in out and "유지취업" in out
    assert dl._program_mismatch(bad) == ""                                    # 같은 호출을 다시 부르면 맡긴다
    good = [{"section": "(2) 1단계 세부 추진계획#18", "gist": "프로그램1 산학협력 거버넌스 기반 DB 구축 1단계"}]
    assert dl._program_mismatch(good) == ""


def test_parallel_each_applies_in_job_order():
    """나눠 쓴 절은 끝난 차례가 아니라 맡긴(문서) 차례로 넣는다(12-14 사용자 「뒷쪽 하고 앞쪽 하고」)."""
    import time
    from zzaimy.app import delegate as dg
    d = dg.Delegator.__new__(dg.Delegator)
    d.client = object()
    got = []

    def fn(j, c):
        time.sleep(j["wait"])
    jobs = [{"n": 1, "wait": 0.3, "rec": {}}, {"n": 2, "wait": 0.05, "rec": {}}, {"n": 3, "wait": 0.1, "rec": {}}]
    d._parallel_each(fn, jobs, [object(), object(), object()], lambda j: got.append(j["n"]))
    assert got == [1, 2, 3]


def test_missing_diagrams_lists_written_sections_without_required_diagram(tmp_path, monkeypatch):
    """작성방법이 도식을 요구한 절에 글만 있으면 빠진 도식 후보, 도식을 넣으면 빠진다(12-22 v4 요청 30)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 96, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "사업계획서"}).splitlines()
               if line.startswith("tpl:") and "사업계획서" in line)
    hw.start({"form": tid, "title": "계획서"})
    field = next(k for k, v in hw.needs_map().items() if "도식" in v and k.startswith("절:"))
    assert field not in hw.missing_diagrams()                                # 빈 절은 후보가 아니다(쓰기 요청이 맡는다)
    hw.write({"field": field, "text": "1) 추진 체계를 적음(출처: 기본계획)\n| 구분 | 내용 |\n|---|---|\n| 가 | 나 |"})
    assert field in hw.missing_diagrams()
    hw.write({"field": field, "text": "1) 추진 체계를 적음(출처: 기본계획)\n| 구분 | 내용 |\n|---|---|\n| 가 | 나 |\n```도식\n총장\n사업단 → 위원회\n```"})
    assert field not in hw.missing_diagrams()


def test_missing_diagrams_counts_inserted_pictures(tmp_path, monkeypatch):
    """절에 넣은 그림(사진)도 「그림·도표 활용」 요구를 채운다 — 4-4 에 사진 셋을 넣고도 「도식 없음」 이 매 요청 나왔다(12-24 v4 회차)."""
    from zzaimy.app import webhwp, webhwp_write as ww
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 98, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "사업계획서"}).splitlines()
               if line.startswith("tpl:") and "사업계획서" in line)
    hw.start({"form": tid, "title": "계획서"})
    field = next(k for k, v in hw.needs_map().items() if "도식" in v and k.startswith("절:"))
    hw.write({"field": field, "text": "1) 실습실 사진을 붙임(출처: 기본계획)\n| 구분 | 내용 |\n|---|---|\n| 가 | 나 |"})
    assert field in hw.missing_diagrams()
    f = webhwp.get(db, hw.fid())
    data = Path(f["path"]).read_bytes()
    zin, secs = ww._open(data)
    n = next(k for k, x in secs.items() if "실습실 사진을 붙임" in x)
    i = secs[n].index("실습실 사진을 붙임")
    secs[n] = secs[n][:i] + "<hp:pic id=\"1\"></hp:pic>" + secs[n][i:]
    Path(f["path"]).write_bytes(ww._pack(zin, {n: secs[n]}))
    assert field not in hw.missing_diagrams()


def test_gate_rejected_sub_draft_is_repaired_once_not_discarded(tmp_path, monkeypatch):
    """쓰기 관문에 막힌 서브 글은 막힌 까닭을 주어 한 번 고쳐 쓰게 하고 고친 글을 넣는다 — 통째로 버리지 않는다(12-22 v4 요청 21~34)."""
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=97)
    client = FakeClient(["[본문]\n1) 추진 목표를 정함\n| 지표 | 목표 |\n|---|---|\n| 취업률 | 90% |\n[확인 필요]\n- 없음",
                         "[본문]\n1) 추진 목표를 정함(표5 참조)\n[확인 필요]\n- 없음"])
    hw.client, hw.delegating = client, True
    real = hw.write
    calls = []

    def gate(a, by="메인"):
        calls.append(a.get("text", ""))
        if "| 취업률 |" in a.get("text", ""):
            return "쓰지 않았다 — 머리·행 이름이 같은 표가 이미 표5(「문서 앞부분」)에 채워져 있다."
        return real(a, by=by)
    monkeypatch.setattr(hw, "write", gate)
    out = delegate.Delegator(client, db, hw.sid, hw, "써 줘", quality=False).run({"section": secs[0], "gist": "목표"})
    assert "막혔다" not in out and len(calls) == 2
    assert "막힌 까닭" in client.sent[-1][-1]["content"] and "표5" in client.sent[-1][-1]["content"]
    got = {x["name"]: x["text"] for x in hw._fields()}[secs[0]]
    assert "표5 참조" in got
    assert delegate.load_log(db, hw.sid)[-1].get("repaired")


def test_result_notes_planned_diagram_missing(tmp_path, monkeypatch):
    """자료에 「도식:」 계획 줄이 있는데 서브 글에 도식이 없으면 맡긴 결과에 알린다(12-23 v4 재회차 요청 36)."""
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=97)
    client = FakeClient(["[본문]\n1) 월 1회 이행점검을 운영함\n2) 반기 성과분석을 함\n"])
    ev = "점검 리듬: 월별 / 수시 / 반기\n도식: 조직 운영도, 평가 환류도 — 새로 작성"
    hw.client, hw.evidence, hw.delegating = client, (lambda: [ev]), True
    dlg = delegate.Delegator(client, db, hw.sid, hw, "성과관리 체계 써 줘",
                             search=lambda q: [{"title": "메모 성과관리 체계", "text": ev}], quality=False)
    out = dlg.run({"section": secs[1], "gist": "성과관리 체계", "form": "번호 문단", "length": "500자"})
    assert "맡겨 썼다" in out and "[도식 계획]" in out and "평가 환류도" not in out.split("[도식 계획]")[1][:200]


def test_planned_diagrams_lists_written_sections_whose_material_plans_a_diagram(monkeypatch):
    """자료·메모의 「도식:」 계획이 있는데 그 절(같은 장·번호)에 도식이 없으면 다시 읽기 후보로(12-24 v4 회차 요청 30)."""
    from types import SimpleNamespace
    from zzaimy.app import webhwp, webhwp_agent as wa, webhwp_write as ww
    hw = wa.HwpTools.__new__(wa.HwpTools)
    chunks = {1: [{"content": "도식: 추진체계 — 새로 작성"}], 2: [{"content": "도식: 흐름"}], 3: [{"content": "그냥 글"}], 4: [{"content": "도식: 조직도"}]}
    hw.db = SimpleNamespace(list_doc_chunks=lambda i: chunks[i])
    hw.fid = lambda: 1
    monkeypatch.setattr(webhwp, "get", lambda db, i: {"id": 1, "path": __file__})
    monkeypatch.setattr(ww, "field_chapters", lambda data: {"절:2.1. 교육과정": "Ⅱ", "절:2.2. 협력": "Ⅱ", "절:2.3. 제도": "Ⅱ", "절:1. 추진체계": "Ⅲ"})
    hw._fields = lambda: [{"name": "절:2.1. 교육과정", "kind": "절", "text": "글"}, {"name": "절:2.2. 협력", "kind": "절", "text": "글"},
                          {"name": "절:2.3. 제도", "kind": "절", "text": "글"}, {"name": "절:1. 추진체계", "kind": "절", "text": ""}]
    hw.diagram_sections = lambda: {"절:2.2. 협력"}
    docs = [{"id": 1, "filename": "메모_Ⅱ 2.1. [과제 1] 교육과정.docx"}, {"id": 2, "filename": "메모_Ⅱ 2.2. [과제 2] 협력.docx"},
            {"id": 3, "filename": "메모_Ⅱ 2.3. [과제 3] 제도.docx"}, {"id": 4, "filename": "메모_Ⅲ 1.1. 전담조직.docx"}]
    got = hw.planned_diagrams(docs)
    assert [f for f, _ in got] == ["절:2.1. 교육과정"]          # 도식 있는 2.2, 계획 없는 2.3, 아직 안 쓴 Ⅲ 1 은 빼고
    # 그 번호 절이 비고 글은 아래 절(「1.1.1.」)에 있으면 아래 절로 — 위 「1.」 로 올라가 다른 과제 절을 짚지 않는다(12-25 v4 1224b 요청 17)
    monkeypatch.setattr(ww, "field_chapters", lambda data: {"절:1. 정원 감축": "Ⅱ", "절:1.1. 개편 체계": "Ⅱ", "절:1.1.1. 추진배경 및 목표": "Ⅱ"})
    hw._fields = lambda: [{"name": "절:1. 정원 감축", "kind": "절", "text": "글"}, {"name": "절:1.1. 개편 체계", "kind": "절", "text": ""},
                          {"name": "절:1.1.1. 추진배경 및 목표", "kind": "절", "text": "글"}]
    hw.diagram_sections = lambda: {"절:1. 정원 감축"}
    got = hw.planned_diagrams([{"id": 1, "filename": "메모_Ⅱ 1.1. [과제1] 개편 체계.docx"}])
    assert [f for f, _ in got] == ["절:1.1.1. 추진배경 및 목표"]
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    assert "끝내기 전에: 이번에 쓴 절의 자료에 도식 계획" in src and 'plan_checked = {"done": False}' in src
    # 번호 없는 프로그램 칸도 위 제목 사슬로 과제 자료를 짚는다(12-25 1224b 요청 18)
    assert 'named_ = mats().named_in(q + " " + fld_ + " " + up_)' in src


def test_foreign_word_block_repairs_only_those_lines(tmp_path, monkeypatch):
    """외국어 낱말 하나로 막힌 서브 글은 그 줄만 고쳐 받는다 — 절 전체를 다시 쓰게 하면 다른 데가 새로 막혀 버려졌다(12-24 v4 회차 요청 36)."""
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=96)
    client = FakeClient(["[본문]\n1) 성과관리 체계를 운영함\n가) 사업단이 olarak 월별 점검을 맡음\n나) 위원회가 환류함\n[확인 필요]\n- 없음",
                         "1: 가) 사업단이 월별 점검을 맡음"])
    hw.client, hw.delegating = client, True
    real = hw.write

    def gate(a, by="메인"):
        if "olarak" in a.get("text", ""):
            return "쓰지 않았다 — 한국어 문서에 영어 낱말 「olarak」 이(가) 섞였다 — 한글 낱말로 바꿔 쓴다."
        return real(a, by=by)
    monkeypatch.setattr(hw, "write", gate)
    out = delegate.Delegator(client, db, hw.sid, hw, "써 줘", quality=False).run({"section": secs[0], "gist": "성과관리"})
    assert "막혔다" not in out
    ask = client.sent[-1][-1]["content"]
    assert "olarak" in ask and "위원회가 환류함" not in ask                    # 고칠 줄만 보냈다
    got = {x["name"]: x["text"] for x in hw._fields()}[secs[0]]
    assert "사업단이 월별 점검을 맡음" in got and "위원회가 환류함" in got and "olarak" not in got


def test_named_in_skips_same_number_in_other_chapter():
    """Ⅲ 1.1 을 쓰는데 「Ⅱ 1.1. [과제1] … 체계 구축·운영」 자료를 읽으라 했다 — 장 번호가 다르면 짚지 않는다(12-25 v4 1224b 요청 31)."""
    from zzaimy.app import drafting
    m = drafting.Materials.__new__(drafting.Materials)
    m.past_docs = lambda forms=False: [{"id": 1, "filename": "자료_Ⅱ 1.1. [과제1] 정원감축 및 학과 개편 체계 구축·운영.docx"},
                                       {"id": 2, "filename": "메모_Ⅲ 1.1. 전담조직 구축.docx"}]
    got = m.named_in("Ⅲ장 1.1 전담조직 써 줘 1. 사업추진체계 구축 및 운영 계획 Ⅲ. 성과관리 계획 › 1. 사업추진체계 구축 및 운영 계획")
    assert [d["doc_id"] for d in got] == [2]


def test_planned_diagrams_flags_sections_with_fewer_diagrams_than_planned(monkeypatch):
    """도식이 하나라도 있으면 통과로 봐 계획 둘·셋 중 하나만 그리고 끝냈다(12-26 v4 1225 요청 20·22) — 계획 수와 견준다."""
    from types import SimpleNamespace
    from zzaimy.app import webhwp, webhwp_agent as wa, webhwp_write as ww
    assert wa.HwpTools.planned_count(["도식: 추진전략 두 장 — 새로 작성"]) == 2
    assert wa.HwpTools.planned_count(["도식: 배지 체계표, 추진전략 — 새로 작성"]) == 2
    assert wa.HwpTools.planned_count(["도식: 연도별 정원·개편 추진 차트 — 새로 작성"]) == 1
    assert wa.HwpTools.planned_count(["도식: 의견수렴 체계, 2장 첫머리 AS-IS/TO-BE"]) == 2   # 「2장」 은 장 번호
    hw = wa.HwpTools.__new__(wa.HwpTools)
    chunks = {1: [{"content": "도식: 배지 체계표, 추진전략 — 새로 작성"}], 2: [{"content": "도식: 흐름 — 새로 작성"}]}
    hw.db = SimpleNamespace(list_doc_chunks=lambda i: chunks[i])
    hw.fid = lambda: 1
    monkeypatch.setattr(webhwp, "get", lambda db, i: {"id": 1, "path": __file__})
    monkeypatch.setattr(ww, "field_chapters", lambda data: {"절:2.3. 제도": "Ⅱ", "절:2.2. 협력": "Ⅱ"})
    hw._fields = lambda: [{"name": "절:2.3. 제도", "kind": "절", "text": "글"}, {"name": "절:2.2. 협력", "kind": "절", "text": "글"}]
    hw.diagram_sections = lambda: {"절:2.3. 제도", "절:2.2. 협력"}
    hw.diagram_counts = lambda: {"절:2.3. 제도": 1, "절:2.2. 협력": 1}
    got = hw.planned_diagrams([{"id": 1, "filename": "메모_Ⅱ 2.3. [과제 3] 제도.docx"}, {"id": 2, "filename": "메모_Ⅱ 2.2. [과제 2] 협력.docx"}])
    assert [(f, t.split(" · ")[0]) for f, t in got] == [("절:2.3. 제도", "계획 2개 중 1개")]   # 계획 하나에 하나 그린 2.2 는 통과
    hw.diagram_counts = lambda: {"절:2.3. 제도": 2}
    assert hw.planned_diagrams([{"id": 1, "filename": "메모_Ⅱ 2.3. [과제 3] 제도.docx"}]) == []
    # 소제목 1.1·1.2·1.3 메모가 한 절 필드에 이어지면 계획을 더한다(12-26 v4 1226 요청 11: 1.3 계획 둘이 앞 도식 넷에 묻힘)
    chunks.update({3: [{"content": "도식: 수급 전망, 인력 수요 — 새로 작성"}], 4: [{"content": "도식: 연혁 인포그래픽, 학과 구성 차트"}],
                   5: [{"content": "도식: 의견수렴 체계, 선정 절차"}]})
    monkeypatch.setattr(ww, "field_chapters", lambda data: {"절:1. 대내·외 여건 분석": "Ⅰ"})
    hw._fields = lambda: [{"name": "절:1. 대내·외 여건 분석", "kind": "절", "text": "글"}]
    hw.diagram_sections = lambda: {"절:1. 대내·외 여건 분석"}
    hw.diagram_counts = lambda: {"절:1. 대내·외 여건 분석": 4}
    docs3 = [{"id": 3, "filename": "메모_Ⅰ 1.1. 대외 여건.docx"}, {"id": 4, "filename": "메모_Ⅰ 1.2. 대내 여건.docx"},
             {"id": 5, "filename": "메모_Ⅰ 1.3. 선정 타당성.docx"}]
    got3 = hw.planned_diagrams(docs3)
    assert [(f, t.split(" · ")[0]) for f, t in got3] == [("절:1. 대내·외 여건 분석", "계획 6개 중 4개")]
    hw.diagram_counts = lambda: {"절:1. 대내·외 여건 분석": 6}
    assert hw.planned_diagrams(docs3) == []


def test_repeat_check_skips_numbered_form_headings_and_soft_note_is_not_a_failure():
    """프로그램마다 되풀이되는 양식 제목 줄은 되풀이로 세지 않고, 한 번 돌려주는 되풀이 알림은 잇단 실패로 세지 않는다
    (12-26 v4 1225 요청 25: 프로그램2 기대성과 쓰기가 막힘)."""
    from zzaimy.app import webhwp_agent as wa, doc_agent
    other = ["(다) 1단계 추진일정 및 학과구조 개편 연계\n(2) 추진일정: 2026. 10.~2028. 02.\n교원 12명을 채용하여 트랙별로 배속하고 운영한다."]
    new = "(다) 1단계 추진일정 및 학과구조 개편 연계\n(2) 추진일정: 2026. 10.~2028. 02.\n교원 12명을 채용하여 트랙별로 배속하고 운영한다."
    assert wa.repeated_lines(new, other) == ["교원 12명을 채용하여 트랙별로 배속하고 운영한다."]
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/webhwp_agent.py").read_text(encoding="utf-8")
    assert doc_agent.SOFT_REFUSAL in src


def test_diagram_asks_skips_plans_from_other_section_documents():
    """근거에 함께 든 다른 절 번호 자료의 도식 계획은 이 절 것으로 알리지 않는다(12-26 v4 1225 요청 34)."""
    from zzaimy.app import delegate as dl
    ev = ("[근거 1] 《메모 Ⅲ 2.2.3. 직무역량인증 지수》 1쪽\n도식: 배지 단계 구조도\n"
          "[근거 2] 《메모 Ⅱ 2.3. [과제 3] 인재육성 제도》 1쪽\n도식: 제도 혁신 추진체계\n"
          "[근거 3] 《기본계획》\n도식: 공통 흐름도")
    got = dl.diagram_asks(ev, "절:2.2.3. 자율성과지표-3 : 특성화 직무역량인증 지수")
    assert "배지 단계 구조도" in got and "공통 흐름도" in got and not any("제도 혁신" in g for g in got)
    assert len(dl.diagram_asks(ev)) == 3


def test_planned_diagrams_skips_subsection_memo_not_yet_written(monkeypatch):
    """2.1 만 쓴 절 칸(2.1~2.3 이 한 칸)에서 2.2·2.3 메모의 도식 계획까지 세어 그 도식을 2.1 글 끝에 그리게 했다(12-28 v4 1229 요청 12) —
    위 번호 절로 올라가 짚은 소제목 자료는 그 소제목이 절 글에 쓰였을 때만 센다."""
    from types import SimpleNamespace
    from zzaimy.app import webhwp, webhwp_agent as wa, webhwp_write as ww
    hw = wa.HwpTools.__new__(wa.HwpTools)
    chunks = {1: [{"content": "도식: 비전 체계도 — 새로 작성"}], 2: [{"content": "도식: 연계 구조"}], 3: [{"content": "도식: 5개년 로드맵"}]}
    hw.db = SimpleNamespace(list_doc_chunks=lambda i: chunks[i])
    hw.fid = lambda: 1
    monkeypatch.setattr(webhwp, "get", lambda db, i: {"id": 1, "path": __file__})
    monkeypatch.setattr(ww, "field_chapters", lambda data: {"절:2. 특성화 계획": "Ⅰ"})
    hw._fields = lambda: [{"name": "절:2. 특성화 계획", "kind": "절", "text": "2.1. 특성화 사업 비전 및 목표\n가. 비전\n1) 비전 문구"}]
    hw.diagram_sections = lambda: set()
    docs = [{"id": 1, "filename": "메모_Ⅰ 2.1. 특성화 사업 비전 및 목표.docx"}, {"id": 2, "filename": "메모_Ⅰ 2.2. 발전계획 연계.docx"},
            {"id": 3, "filename": "메모_Ⅰ 2.3. 단계별 추진 로드맵.docx"}]
    got = hw.planned_diagrams(docs)
    assert got == [("절:2. 특성화 계획", "메모 Ⅰ 2.1. 특성화 사업 비전 및 목표")] or [t for _, t in got] and all("2.1" in t for _, t in got)
    hw._fields = lambda: [{"name": "절:2. 특성화 계획", "kind": "절", "text": "2.1. 비전\n글\n2.3. 로드맵\n글"}]
    got = hw.planned_diagrams(docs)
    assert any("2.3" in t for _, t in got) and not any("2.2" in t for _, t in got)
