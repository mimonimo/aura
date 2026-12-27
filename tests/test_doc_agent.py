"""문서 작업 에이전트 루프 — 모델이 도구를 고르고 코드는 실행·제한·기록만."""
import json
from types import SimpleNamespace

from zzaimy.app import doc_agent


def _client(replies):
    it = iter(replies)

    class C:
        def create(self, **kw):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(it)))])
    return SimpleNamespace(model="m", client=SimpleNamespace(chat=SimpleNamespace(completions=C())))


def _step(action, **args):
    return json.dumps({"thought": "t", "action": action, "args": args}, ensure_ascii=False)


def test_loop_runs_tools_until_finish_and_limits_writes():
    calls = []
    tools = [doc_agent.Tool("search", "찾기", lambda a: calls.append(("search", a["query"])) or "《지난 계획서》 교원 12명"),
             doc_agent.Tool("write_section", "쓰기", lambda a: calls.append(("write", a["section"])) or "썼다", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("search", source="library", query="교원 현황"), "형식 깨짐", _step("write_section", section="1. 현황"),
               _step("write_section", section="2. 여건"), _step("finish", message="두 절을 썼습니다")]
    ep = doc_agent.run(_client(replies), "초안 써 줘", lambda: "상태", tools, max_writes=1)
    assert calls == [("search", "교원 현황"), ("write", "1. 현황")]                   # 두 번째 쓰기는 한도로 막힘
    assert ep.finished and ep.final_message == "두 절을 썼습니다" and ep.writes == 1
    assert "쓰기 한도" in ep.steps[2]["observation"]


def test_on_act_reports_tool_start_and_end_and_never_breaks_the_loop():
    seen = []

    def boom(a):
        raise RuntimeError("x")
    tools = [doc_agent.Tool("write_section", "쓰기", lambda a: "썼다", writes=True),
             doc_agent.Tool("edit_document", "고치기", boom, writes=True),
             doc_agent.Tool("finish", "끝", lambda a: "", final=True)]
    replies = [_step("write_section", section="1. 현황"), _step("edit_document", instruction="표"), _step("finish", message="끝")]
    ep = doc_agent.run(_client(replies), "초안 써 줘", lambda: "s", tools, on_act=lambda n, a, ph: seen.append((n, ph)))
    assert seen[:4] == [("write_section", "start"), ("write_section", "done"), ("edit_document", "start"), ("edit_document", "fail")]
    assert ep.finished

    def bad_hook(n, a, ph):                                     # 화면 표시가 실패해도 걸음은 이어진다
        raise ValueError("화면")
    ep = doc_agent.run(_client(replies[:1] + replies[2:]), "초안 써 줘", lambda: "s", tools, on_act=bad_hook)
    assert ep.finished and ep.steps[0]["observation"] == "썼다"


def test_repeated_call_is_refused_and_bad_output_ends_loop():
    tools = [doc_agent.Tool("search", "찾기", lambda a: "결과"), doc_agent.Tool("finish", "끝", lambda a: "", final=True)]
    ep = doc_agent.run(_client([_step("search", query="a"), _step("search", query="a"), "x", "y", "z"]), "q", lambda: "s", tools)
    assert "이미 썼다" in ep.steps[1]["observation"] and not ep.finished and "형식 오류" in ep.steps[-1]["error"]


def test_positional_delete_can_repeat_but_same_text_write_cannot():
    """자리로 짚는 지우기(op delete_…)는 하고 나면 번호가 밀려 같은 인자를 다시 해도 된다 — 글 쓰기 같은 호출은 예전처럼 막고 하지 않았다고 알린다(12-22)."""
    ran = []
    tools = [doc_agent.Tool("hwp_table_edit", "표", lambda a: ran.append(a.get("op")) or f"표{a.get('table')} 을 지웠다", writes=True),
             doc_agent.Tool("hwp_write", "쓰기", lambda a: ran.append("write") or "썼다", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: "", final=True)]
    replies = [_step("hwp_table_edit", table=24, op="delete_table"), _step("hwp_table_edit", table=24, op="delete_table"),
               _step("hwp_write", field="1.", text="가"), _step("hwp_write", field="1.", text="가"), _step("finish", message="끝")]
    ep = doc_agent.run(_client(replies), "겹친 표 지워 줘", lambda: "s", tools)
    assert ran == ["delete_table", "delete_table", "write"]
    assert "이번 걸음은 하지 않았다(문서는 그대로)" in ep.steps[3]["observation"]


def test_irreversible_tool_needs_user_words_and_observations_are_fenced():
    ran = []
    tools = [doc_agent.Tool("rewrite_section", "다시", lambda a: ran.append(a) or "다시 썼다", writes=True, consent=r"다시|고쳐"),
             doc_agent.Tool("finish", "끝", lambda a: "", final=True)]
    ep = doc_agent.run(_client([_step("rewrite_section", section="1."), _step("finish", message="")]), "초안 써 줘", lambda: "s", tools)
    assert ran == [] and "지시가 없어" in ep.steps[0]["observation"]                    # 문서 속 글이 시켜도 담당자 요청에 없으면 안 한다
    ep = doc_agent.run(_client([_step("rewrite_section", section="1."), _step("finish", message="")]), "1절 다시 써 줘", lambda: "s", tools)
    assert ran and ep.steps[0]["observation"] == "다시 썼다"


# ---------------------------------------------------------------- 찾은 문서 이어 읽기 · 걸음 한도 뒤 마지막 답하기


def test_read_window_cuts_at_chunk_and_line_boundaries_and_resumes():
    rows = "\n".join(f"| 지표 {i} | 목표 {i * 3} |" for i in range(1, 121))     # 한 조각이 한도를 넘는 표
    texts = ["머리말 조각", rows, "맺음 조각"]
    got, at = [], (0, 0)
    while at is not None:
        text, _end, nxt = doc_agent.read_window(texts, *at, budget=600)
        assert len(text) <= 600 and text
        assert all(ln.startswith("|") and ln.endswith("|") for ln in text.split("\n") if ln.startswith("| 지표"))   # 줄 중간에서 자르지 않는다
        got.append(text)
        assert nxt != at
        at = nxt
    joined = "\n".join(got)
    assert all(f"| 지표 {i} | 목표 {i * 3} |" in joined for i in range(1, 121)) and "맺음 조각" in joined
    assert doc_agent.locate(texts, "지표 77") == (1, 76)
    assert doc_agent.locate(texts, "없는 낱말") is None


def _answer_tools(calls):
    return [doc_agent.Tool("search", "찾기", lambda a: calls.append(("search", a["query"])) or "《가상 계획서》 지표 일부", gathers=True),
            doc_agent.Tool("write_section", "쓰기", lambda a: calls.append(("write", a)) or "썼다", writes=True),
            doc_agent.Tool("answer_question", "답", lambda a: calls.append(("answer", a)) or "답했다", final=True, needs_evidence=True),
            doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]


def test_step_limit_gives_one_last_answer_step_when_evidence_was_found():
    calls, seen = [], []
    replies = iter([_step("search", query="지표 목록"), _step("search", query="지표 목표값"), _step("answer_question", question="q")])

    class C:
        def create(self, **kw):
            seen.append(kw["messages"][-1]["content"])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(replies)))])
    client = SimpleNamespace(model="m", client=SimpleNamespace(chat=SimpleNamespace(completions=C())))
    ep = doc_agent.run(client, "지표 알려 줘", lambda: "s", _answer_tools(calls), max_steps=2)
    assert ep.finished and ep.stop == "finished" and ep.final_message == "답했다"
    assert calls[-1][0] == "answer" and "걸음 한도(2)" in seen[-1] and "answer_question" in seen[-1]


def test_last_step_never_runs_writing_tools_and_needs_found_evidence():
    calls = []
    # 한도 뒤 걸음에서 쓰기 도구를 고르면 두 번 청한 뒤 한도 안내로 끝난다(쓰지 않는다)
    ep = doc_agent.run(_client([_step("search", query="a"), _step("search", query="b"),
                                _step("write_section", section="1"), _step("write_section", section="1")]),
                       "q", lambda: "s", _answer_tools(calls), max_steps=2)
    assert ep.stop == "steps" and not ep.finished and all(c[0] == "search" for c in calls) and ep.writes == 0
    assert "요청을 끝내지 못했습니다" in doc_agent.failure_message(ep)
    # 모델이 답하지 않기로 하면(stop) 멈춘다
    ep = doc_agent.run(_client([_step("search", query="a"), _step("search", query="b"), _step("stop")]),
                       "q", lambda: "s", _answer_tools([]), max_steps=2)
    assert ep.stop == "steps" and ep.steps[-1]["action"] == "stop"
    # 이번 요청에서 근거를 찾지 않았으면 마지막 걸음을 주지 않는다(세 번째 응답을 청하지 않는다)
    ep = doc_agent.run(_client([_step("finish_x"), _step("write_section", section="1"), _step("write_section", section="2")]),
                       "q", lambda: "s", _answer_tools([]), max_steps=2)
    assert ep.stop == "steps" and ep.writes == 2


def test_finish_claiming_writes_is_refused_once_when_nothing_changed():
    """쓰기 도구가 모두 거절됐는데 「채웠습니다」 로 끝맺으면 한 번 돌려보낸다 — 결과대로 고친 끝맺음은 받는다(운영 10-27 거짓 완료)."""
    tools = [doc_agent.Tool("hwp_write", "쓰기", lambda a: "쓰지 않았다 — 근거에 없는 수치", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("hwp_write", field="1. 개요", text="x"), _step("finish", message="세 절을 채웠습니다"),
               _step("finish", message="수치 근거가 없어 1절을 쓰지 못했습니다")]
    ep = doc_agent.run(_client(replies), "써 줘", lambda: "상태", tools)
    assert ep.finished and ep.final_message.startswith("수치 근거가 없어")
    assert "실제로 바뀐 것이 없다" in ep.steps[1]["observation"]
    # 실제로 쓴 뒤의 끝맺음은 그대로
    tools[0] = doc_agent.Tool("hwp_write", "쓰기", lambda a: "「1. 개요」 을 썼다", writes=True)
    ep = doc_agent.run(_client([_step("hwp_write", field="1. 개요", text="x"), _step("finish", message="1절을 썼습니다")]), "써 줘", lambda: "상태", tools)
    assert ep.final_message == "1절을 썼습니다"
    # 기안기 직접 조작이 안 됐고(쓰기 실패) 「추가했습니다」 로 끝맺으면 돌려보낸다(11-27 시연 ③: 쓰기 셋 모두 실패했는데 추가했다고 답함)
    tools[0] = doc_agent.Tool("hwp_live", "기안기", lambda a: "바꾸지 않았다 — 기안기에서 「글 넣기」 이 안 됐다", writes=True)
    ep = doc_agent.run(_client([_step("hwp_live", params={"text": "x"}), _step("finish", message="맨 끝에 항목을 추가했습니다"),
                                _step("finish", message="항목을 넣지 못했습니다")]), "넣어 줘", lambda: "상태", tools)
    assert "실제로 바뀐 것이 없다" in ep.steps[1]["observation"] and ep.final_message == "항목을 넣지 못했습니다"
    # 쓰기 없이 앞 대화의 「추가했습니다」 를 되풀이하면 돌려보내고, 같은 글을 그대로 다시 내면 맴돌지 않고 사실대로 바꿔 마친다(11-28 시연 ③, 12-11)
    same = "Ⅵ 맨 끝에 항목을 추가했습니다."
    ep = doc_agent.run(_client([_step("finish", message=same), _step("finish", message=same), _step("finish", message=same)]),
                       "넣어 줘", lambda: "상태", tools)
    assert "앞 대화의 답을 되풀이하지 않는다" in ep.steps[0]["observation"] and len(ep.steps) == 2
    assert ep.final_message.startswith("요청하신 내용을 이번에는 문서에 반영하지 못했습니다")
    # 글을 바꿔 가며 또 했다고 말하면 두 번째까지 돌려보낸다
    ep = doc_agent.run(_client([_step("finish", message=same), _step("finish", message="항목을 추가했습니다."),
                                _step("finish", message="항목을 넣었습니다.")]), "넣어 줘", lambda: "상태", tools)
    assert "실제로 바뀐 것이 없다" in ep.steps[1]["observation"]
    assert ep.final_message.startswith("요청하신 내용을 이번에는 문서에 반영하지 못했습니다")


def test_finish_checks_report_all_problems_at_once():
    """끝맺음 점검은 걸린 것을 모두 한 번에 알린다 — 하나씩 돌려보내 finish 를 서너 번 부르던 일(12-11 운영 평균 3.4번)."""
    tools = [doc_agent.Tool("hwp_text_style", "모양", lambda a: "문단 3개에 첫 줄 5mm 을 입혔다.", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    bad = "들여쓰기를 했습니다. 합계는 40… 아니, 42입니다. 나머지는 기안기에서 직접 적용해 주십시오."
    good = "본문 문단 세 개에 들여쓰기를 했습니다. 합계는 42입니다."
    reviews = []
    ep = doc_agent.run(_client([_step("hwp_text_style", scope="all", indent_mm=5), _step("finish", message=bad),
                                _step("finish", message=good)]), "문단 들여쓰기", lambda: "상태", tools,
                       review=lambda: reviews.append(1) or "작업본을 다시 읽는다 — 문제 후보 없음")
    obs = ep.steps[1]["observation"]
    assert "2가지" in obs and "직접 하라고 넘긴다" in obs and "셈하던 과정" in obs and "다시 읽는다" in obs
    assert ep.finished and ep.final_message == good and len(ep.steps) == 3 and len(reviews) == 2   # 다시 읽기는 끝맺음마다 한 번만 부른다
    # 고치지 않고 같은 글을 다시 내면 받는다(같은 안내로 맴돌지 않는다)
    ep = doc_agent.run(_client([_step("hwp_text_style", scope="all", indent_mm=5), _step("finish", message=bad),
                                _step("finish", message=bad)]), "문단 들여쓰기", lambda: "상태", tools)
    assert ep.finished and len(ep.steps) == 3 and ep.final_message.startswith("들여쓰기를 했습니다")


def test_same_call_reruns_after_document_changed():
    """열을 늘린 뒤(문서가 바뀐 뒤) 같은 인자의 값 넣기는 옛 결과를 되보이지 않고 새로 한다(11-12 특성화 재현 3차 7단계)."""
    cols = {"n": 9}
    calls = []

    def set_cells(a):
        calls.append(cols["n"])
        return "표: 칸 10개에 값을 넣었다" if cols["n"] >= 10 else "바꾸지 않았다 — 값이 표 밖으로 나간다"

    def add_col(a):
        cols["n"] += 1
        return "표: 1열을 넣었다"
    tools = [doc_agent.Tool("set_cells", "넣기", set_cells, writes=True),
             doc_agent.Tool("add_col", "열", add_col, writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("set_cells", v=1), _step("add_col"), _step("set_cells", v=1), _step("finish", message="넣었습니다")]
    ep = doc_agent.run(_client(replies), "표에 넣어 줘", lambda: "상태", tools, max_writes=5)
    assert calls == [9, 10]
    assert "칸 10개" in ep.steps[2]["observation"]


def test_same_result_with_different_args_counts_as_repeat():
    """인자만 바꾸고 같은 결과를 잇달아 받으면(표 보기 from 만 늘리기) 세 번째부터 되풀이로 센다(11-13 6차)."""
    calls = []
    tools = [doc_agent.Tool("view", "보기", lambda a: calls.append(a["n"]) or "표18 — 4행"),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("view", n=i) for i in range(1, 8)] + [_step("finish", message="끝")]
    ep = doc_agent.run(_client(replies), "봐 줘", lambda: "상태", tools, max_writes=1)
    assert len(calls) <= 4


def test_model_json_repairs_missing_closing_brace():
    """바깥 「}」 하나를 빠뜨린 걸음도 읽는다 — 형식 오류 세 번으로 양식 만들기가 끊기던 것(11-13 특성화 7차 1단계)."""
    from zzaimy.generate import model_json as mj
    raw = '{"thought": "늘린다", "action": "hwp_repeat_block", "args": {"field": "1.1. OOO", "names": [{"name": "가", "children": ["나 \\"다\\" {라}"]}]}'
    got = mj.loads(raw, key="action")
    assert got["action"] == "hwp_repeat_block" and got["args"]["names"][0]["children"] == ['나 "다" {라}']
    assert mj.loads('{"action": "x", "args": {"a": 1}}}', key="action")["action"] == "x"   # 하나 더 닫은 꼴은 그대로


def test_writes_with_same_result_text_are_not_treated_as_circling():
    """행마다 값을 넣는 쓰기는 결과 글이 같아도 매번 실행한다(11-14 12차: 교원 7번째 행부터 되풀이로 보고 실행하지 않아 빈 행)."""
    rows = []
    tools = [doc_agent.Tool("hwp_table_edit", "표", lambda a: rows.append(a["start"][0]) or "표8: 칸 7개에 값을 넣었다 — 지금 19행×7열.", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("hwp_table_edit", table=8, op="set_cells", start=[r, 1], values=[[str(r)]]) for r in range(2, 10)]
    ep = doc_agent.run(_client(replies + [_step("finish", message="끝")]), "표 채워 줘", lambda: "s", tools, max_writes=30)
    assert rows == list(range(2, 10)) and ep.finished
    # 읽기 도구는 여전히 같은 결과 네 번째부터 맴돌기로 센다
    seen = []
    tools2 = [doc_agent.Tool("hwp_table_view", "보기", lambda a: seen.append(a["from"]) or "같은 표"),
              doc_agent.Tool("finish", "끝", lambda a: "", final=True)]
    replies2 = [_step("hwp_table_view", table=8, **{"from": f}) for f in range(1, 6)] + [_step("finish", message="끝")]
    ep2 = doc_agent.run(_client(replies2), "q", lambda: "s", tools2)
    assert len(seen) == 4 and "하지 않았다" in ep2.steps[4]["observation"]


def test_aggregate_reruns_after_collect_changed_items():
    """실적을 다시 모은 뒤 같은 인자의 집계는 옛 거절을 되보이지 않고 새로 한다(11-22 5차 7번 요청)."""
    items = {"v": ["날짜"]}
    calls = []

    def agg(a):
        calls.append(list(items["v"]))
        return "묶음 5개" if "비목" in items["v"] else "모은 항목에 없는 이름: 비목"

    def collect(a):
        items["v"] = ["비목", "금액"]
        return "기록 36건"
    tools = [doc_agent.Tool("agg", "집계", agg, gathers=True),
             doc_agent.Tool("collect", "모으기", collect, gathers=True, refreshes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("agg", g="비목"), _step("collect"), _step("agg", g="비목"), _step("finish", message="집계했습니다")]
    ep = doc_agent.run(_client(replies), "집계해 줘", lambda: "상태", tools, max_writes=5)
    assert len(calls) == 2 and "묶음 5개" in ep.steps[2]["observation"]


def test_after_editing_the_answer_tool_is_redirected_to_finish_once():
    # 고친 뒤 끝맺음을 답하기 도구로 하면 한 일을 모르는 답이 나온다(11-23 녹화: 하지 않은 수정을 「교정한 곳」 으로 적음)
    asked = []
    tools = [doc_agent.Tool("search", "찾기", lambda a: "《결과 보고》 참여 24명"),
             doc_agent.Tool("hwp_table_edit", "표 고치기", lambda a: "표3: 칸 1개에 값을 넣었다", writes=True),
             doc_agent.Tool("answer_question", "답하기", lambda a: asked.append(1) or "지어 낸 답", final=True, needs_evidence=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("search", source="project", query="참여"), _step("hwp_table_edit", table=3),
               _step("answer_question", question="점검 결과는?"), _step("finish", message="표3 합계 행을 넣었습니다")]
    ep = doc_agent.run(_client(replies), "작업본 점검해 줘", lambda: "상태", tools)
    assert not asked and ep.finished and ep.final_message == "표3 합계 행을 넣었습니다"
    assert "finish 의 message" in ep.steps[2]["observation"]


def test_answer_after_document_reads_only_is_redirected_to_finish_once():
    # 작업본을 읽기만 하고 답하기 도구로 끝맺으면 그 도구는 읽은 결과를 모른다(12-23 v4 재회차 요청 43: 「틀린 곳 3개」 를 「검증 통과」 로 답함)
    asked = []
    tools = [doc_agent.Tool("search", "찾기", lambda a: "결과", gathers=True),
             doc_agent.Tool("hwp_table_view", "표 보기", lambda a: "[표168 합계 셈] 틀린 곳 3개"),
             doc_agent.Tool("answer_question", "답하기", lambda a: asked.append(1) or "검증 통과", final=True, needs_evidence=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("hwp_table_view", table=168, sums=True), _step("answer_question", question="합계 맞나?"),
               _step("finish", message="표168 합계 틀린 곳 3개")]
    ep = doc_agent.run(_client(replies), "사업비 표 합계 맞는지 확인해 줘", lambda: "상태", tools)
    assert not asked and ep.final_message == "표168 합계 틀린 곳 3개"
    assert "finish 의 message" in ep.steps[1]["observation"]
    # 읽기 없이 바로 답하기는 이 돌림이 아니라 찾기 먼저 안내
    asked.clear()
    ep = doc_agent.run(_client([_step("answer_question", question="몇 명?"), _step("finish", message="끝")]), "몇 명이야?", lambda: "상태", tools)
    assert not asked and ep.steps[0]["observation"].startswith(doc_agent.SEARCH_FIRST[:20])
    # 찾기를 한 질문 답은 그대로
    asked.clear()
    replies = [_step("hwp_table_view", table=1), _step("search", query="참여"), _step("answer_question", question="몇 명?")]
    ep = doc_agent.run(_client(replies), "참여 인원 몇 명이야?", lambda: "상태", tools)
    assert asked


def test_ask_user_after_editing_is_not_redirected():
    # 고친 뒤에도 담당자에게 묻기(ask_user)는 그대로 — 끝맺음 돌림은 답을 지어 내는 답하기 도구에만(11-23 4차 녹화 01: 묻기가 막힘)
    asked = []
    tools = [doc_agent.Tool("hwp_table_edit", "표 고치기", lambda a: "표3: 칸 1개에 값을 넣었다", writes=True),
             doc_agent.Tool("ask_user", "묻기", lambda a: asked.append(1) or "물었다", final=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("hwp_table_edit", table=3), _step("ask_user", items=[{"name": "달성치"}])]
    ep = doc_agent.run(_client(replies), "보고서 써 줘", lambda: "상태", tools)
    assert asked and ep.finished


def test_short_second_finish_after_review_keeps_first_message():
    # 다시 읽기 뒤 고친 것 없이 끝맺음을 한 줄로 줄이면 앞 끝맺음을 쓴다(12-02 실사용: 「보고서가 완성되어 있습니다」 한 줄로 나감)
    tools = [doc_agent.Tool("hwp_write", "쓰기", lambda a: "썼다", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    full = "참가 보고서를 작성했습니다. 본문 칸에 대회 개요·진행 과정·느낀 점을 서술형으로 채웠고, 학번은 확인이 필요합니다."
    replies = [_step("hwp_write", field="본문", text="글"), _step("finish", message=full), _step("finish", message="완성되어 있습니다.")]
    ep = doc_agent.run(_client(replies), "보고서 써 줘", lambda: "상태", tools, review=lambda: "작업본을 다시 읽는다 — 문제 후보 없음")
    assert ep.finished and ep.final_message == full


def test_finish_handing_edit_back_to_user_is_returned_once():
    """끝맺음이 도구로 할 수 있는 손질을 담당자에게 「직접 적용해 주십시오」 로 넘기면 한 번 돌려보낸다(12-04 G 37차)."""
    styled = []
    tools = [doc_agent.Tool("hwp_text_style", "모양", lambda a: styled.append(a.get("scope")) or "문단 19개에 첫 줄 5mm 을 입혔다.", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    hand = "일부 문단에 들여쓰기를 했습니다. 문단 전체에 일괄 적용하려면 기안기에서 직접 적용해 주십시오."
    replies = [_step("hwp_text_style", scope={"text": "1. 개요"}, indent_mm=5), _step("finish", message=hand),
               _step("hwp_text_style", scope="all", indent_mm=5), _step("finish", message="본문 문단 모두 들여 썼습니다")]
    ep = doc_agent.run(_client(replies), "문단은 들여쓰기 해서", lambda: "상태", tools)
    assert "담당자에게 직접 하라고 넘긴다" in ep.steps[1]["observation"] and 'scope: "all"' in ep.steps[1]["observation"]
    assert styled[-1] == "all" and ep.final_message == "본문 문단 모두 들여 썼습니다"
    # 한 번만 — 도구로 못 하는 일이면 다시 마칠 때 그대로 나간다
    ep = doc_agent.run(_client([_step("hwp_text_style", scope="all", indent_mm=5), _step("finish", message=hand), _step("finish", message=hand)]),
                       "들여쓰기", lambda: "상태", tools)
    assert ep.final_message == hand


def test_review_short_form_falls_back_to_last_full_text():
    """작업본이 그대로라 다시 읽기가 짧은 글로 오면 앞서 받은 전체 글로 대조·표시한다 — 12-04 G 42차: 문서에 있는 「평균 4.7점」 을
    두 번째 대조에서 「없다」 고 짚었고, 양식 값 칸 후보가 한 번도 보이지 않았다."""
    calls = {"n": 0}

    def review():
        calls["n"] += 1
        return ("다시 읽기 — 만족도 평균 4.7점 · 양식에 처음부터 적혀 있던 값이 그대로인 칸 1곳" if calls["n"] == 1
                else "작업본이 앞서 다시 읽은 뒤로 바뀌지 않았다(2번째 다시 읽기) — 위에 보인 글로 판단한다.")
    last: dict = {}
    assert "4.7점" in doc_agent._review_text(review, last)
    assert "처음부터 적혀" in doc_agent._review_text(review, last)
    assert doc_agent._review_text(review, {}).startswith("작업본이 앞서")   # 다른 실행의 글은 쓰지 않는다


def test_ask_after_bounced_finish_keeps_work_summary_as_lead():
    """고친 뒤 끝맺음이 돌려보내지고 묻기로 끝나도 한 일이 답에 남는다(12-06 63차 G: 「학번과 성명을 알려 주세요」 만 나감)."""
    asked, tries = [], []

    def fin(a):
        if not tries:
            tries.append(1)
            raise doc_agent.Retry("다시 읽어 본다")
        return a.get("message", "")
    tools = [doc_agent.Tool("write_section", "쓰기", lambda a: "썼다", writes=True),
             doc_agent.Tool("ask_user", "묻기", lambda a: asked.append(a["message"]) or "물었다.", final=True),
             doc_agent.Tool("finish", "끝", fin, final=True)]
    replies = [_step("write_section", section="본문"),
               _step("finish", message="본문 칸에 봉사활동 기록을 서술형으로 채웠습니다.\n확인 필요로 둔 값: 학번 — 알려 주세요."),
               _step("ask_user", message="학번을 알려 주세요.", items=[{"name": "학번", "why": "자료에 없음"}])]
    doc_agent.run(_client(replies), "보고서 써 줘", lambda: "s", tools)
    assert asked and asked[0].startswith("본문 칸에 봉사활동 기록을 서술형으로 채웠습니다.") and asked[0].count("학번") == 1


def test_repeated_guidance_in_tool_results_is_trimmed_for_the_model():
    """최근 걸음에 이미 실린 긴 안내 문장은 새 결과에서 「n번째 걸음과 같음」 으로 줄인다 — 문서 글·표 줄·새 정보는 그대로(12-11)."""
    guide = "표 번호는 hwp_tables 로, 칸 자리는 hwp_table_view {table, cell} 로 확인한 뒤 set_cells 로 고친다."
    recent = [(2, "표3: 칸 2개에 값을 넣었다. " + guide, "")]
    data, note = doc_agent.trim_repeats("표4: 칸 1개에 값을 넣었다. " + guide + "\n| 이름 | 표 번호는 hwp_tables 로 보는 긴 문서 줄이라도 그대로 둔다 |",
                                        "", recent, ("hwp_tables", "hwp_table_view"))
    assert data.startswith("표4: 칸 1개에 값을 넣었다.") and guide not in data and "2번째 걸음" in data
    assert "| 이름 |" in data                                                     # 표 줄은 손대지 않는다
    # 도구 이름이 없는 문서 글은 같아도 그대로
    body = "본 사업은 지역 산업과 연계한 교육과정을 운영하여 취업률을 높이는 것을 목표로 한다."
    assert doc_agent.trim_repeats(body, "", [(1, body, "")], ("hwp_tables",))[0] == body
    # 코드가 쓴 안내(note)는 문장마다 줄인다 — 처음 보는 문장은 남는다
    n1 = "쓰기 한도에 닿았다. 남은 절은 delegate_section 으로 묶어 맡기고, 짧은 절만 hwp_write 로 직접 쓴 뒤 이것으로 다음 걸음을 고른다."
    _, note = doc_agent.trim_repeats("", n1 + " 새로 알리는 긴 안내 문장은 처음 나왔으니 줄이지 않고 그대로 모델에 건넨다.", [(3, "", n1)])
    assert "새로 알리는" in note and "3번째 걸음" in note and "이것으로 다음 걸음을 고른다" not in note
    # 최근 걸음이 없으면 그대로
    assert doc_agent.trim_repeats("a " + guide, "n", [], ("hwp_tables",)) == ("a " + guide, "n")


def test_loop_sends_trimmed_results_but_records_full_observation():
    sent = []
    guide = "칸 자리는 hwp_table_view 로 확인한 뒤 고친다 — 표 번호는 목록에서 보고 같은 칸을 두 번 넣지 않는다."
    tools = [doc_agent.Tool("hwp_table_view", "표 보기", lambda a: f"표{a['table']} 보기. " + guide),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = iter([_step("hwp_table_view", table=1), _step("hwp_table_view", table=2), _step("finish", message="봤습니다")])

    class C:
        def create(self, **kw):
            sent.append(kw["messages"])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(replies)))])
    client = SimpleNamespace(model="m", client=SimpleNamespace(chat=SimpleNamespace(completions=C())))
    ep = doc_agent.run(client, "표 봐 줘", lambda: "상태", tools)
    assert ep.finished and guide in ep.steps[1]["observation"]                  # 기록은 그대로
    last = "\n".join(str(m["content"]) for m in sent[-1])
    assert last.count(guide) == 1 and "1번째 걸음 결과의 안내와 같음" in last


def test_second_look_once_at_first_finish_and_hidden_from_answer():
    """마무리 검수(12-12) — 쓴 요청을 처음 마치려 할 때 한 번 짚은 점을 돌려주고, 고친 뒤 끝맺음은 그대로 받는다."""
    tools = [doc_agent.Tool("hwp_write", "쓰기", lambda a: "썼다", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    seen = []
    look = lambda msg, log: seen.append((msg, len(log))) or "- [2.1] Ⅱ장 과제 절에 썼다 — Ⅰ장 「2.」 절 안 소제목으로 옮긴다"
    ep = doc_agent.run(_client([_step("hwp_write", field="2.1", text="글"), _step("finish", message="썼습니다"),
                                _step("hwp_write", field="2. 특성화 계획", text="2.1. 비전"), _step("finish", message="Ⅰ장 2.1을 썼습니다")]),
                       "2.1 비전 써 줘", lambda: "상태", tools, second_look=look)
    obs = ep.steps[1]["observation"]
    assert "마무리 검수에서 짚은 점" in obs and "Ⅰ장 「2.」" in obs and "언급하지 않는다" in obs
    assert ep.finished and ep.final_message == "Ⅰ장 2.1을 썼습니다" and len(seen) == 1     # 요청마다 한 번
    # 아무것도 안 바꾼 요청·마무리 검수가 빈 글이면 끼어들지 않는다
    ep = doc_agent.run(_client([_step("finish", message="답입니다")]), "질문", lambda: "상태", tools, second_look=look)
    assert ep.finished and len(seen) == 1


def test_finish_notes_once_and_second_look_first():
    """작업본 쪽 알림(새로 섞인 한자)은 쓴 요청 끝맺음 점검에 한 번, 마무리 검수는 맨 앞에(12-12 회차 12 요청 17)."""
    tools = [doc_agent.Tool("hwp_write", "쓰기", lambda a: "썼다", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    n = []
    notes = lambda: n.append(1) or ["이번에 쓴 글에 한자 「规定」 이(가) 섞였다"]
    ep = doc_agent.run(_client([_step("hwp_write", field="1", text="规定"), _step("finish", message="썼습니다"),
                                _step("hwp_write", field="1", text="규정"), _step("finish", message="고쳤습니다")]),
                       "1 써 줘", lambda: "상태", tools, second_look=lambda m, l: "- [표23] 겹친 표", finish_notes=notes)
    obs = ep.steps[1]["observation"]
    assert "规定" in obs and obs.index("마무리 검수") < obs.index("规定") and ep.finished and len(n) == 1


def test_finish_report_is_plain():
    """끝맺음 보고의 굵은 글씨·이모지·제목 기호를 걷는다(12-13 마무리 검수)."""
    from zzaimy.app.main import _plain_report
    out = _plain_report("## 결과\n**2.2.2. 지표** ✅ 일치\n- 표5 ❌ 다름\n| a | b |")
    assert out == "결과\n2.2.2. 지표 ○ 일치\n- 표5 × 다름\n| a | b |"   # 표시 이모지는 기호로(1227 요청 43)


def test_unbacked_figures_skips_section_numbers_and_char_counts():
    """「2.3.1. …를 작성했습니다」·「(2,593자)」 는 채운 값이 아니다(12-13 회차 12 요청 36 — 끝맺음을 세 번 돌려보냄)."""
    rv = "x\n지금 문서 전체:\n성과관리 체계 본문 15.0"
    msg = "2.3.1. 사업 성과관리 체계를 작성했습니다.\n- 2.3.1. 사업 성과관리 체계(2,593자)\n추가 작성(2.3.2 등)이 필요하시면 말씀해 주세요."
    assert doc_agent.unbacked_figures(msg, rv) == []
    assert doc_agent.unbacked_figures("합계 51,600천원을 채웠습니다.", rv)


def test_already_done_message_is_not_a_change_claim():
    """「이미 작성되어 있다」·「앞 요청에서 작성했다」 는 이번에 바꿨다는 말이 아니다 — 사실대로 마친 답을 실패 글로 바꾸지 않는다(12-22 v4 요청 17·18)."""
    msg17 = ("1.1 정원감축 및 학과 개편 체계 구축·운영은 앞 요청(Ⅱ장 1번 정원 감축)에서 이미 작성 완료했습니다.\n"
             "말씀하신 범위는 이미 포함되어 있고, 두 번째·세 번째 프로그램까지 작성된 상태입니다.")
    msg18 = "나머지 프로그램 두 개는 이미 작성되어 있습니다.\n이전 요청에서 1.1 과제1의 전체 프로그램을 한 번에 작성했습니다."
    assert not doc_agent._claims_change(msg17) and not doc_agent._claims_change(msg18)
    assert doc_agent._claims_change("2.1 절을 작성했습니다. 표도 채웠습니다.")
    assert doc_agent._claims_change("앞 절은 이미 있습니다. 이번에 2.2 절을 새로 썼습니다.")


def test_section_range_end_is_not_a_filled_value():
    """「(2.4~2.6) 등 남은 빈 절」 의 2.6 은 절 번호다 — 채웠다고 적은 값으로 읽지 않는다(12-22 v4 요청 22)."""
    rv = "[작업본]\n2.3.1 추진배경 중도탈락률 8.1%"
    msg = "과제3의 9개 절을 작성했습니다.\n이어 쓸 절: Ⅱ장 2번의 나머지(2.4~2.6) 등 남은 빈 절 70개"
    assert doc_agent.unbacked_figures(msg, rv) == []
    assert doc_agent.unbacked_figures("합계 51,600천원을 채웠습니다.", rv)


def test_finish_value_check_reads_untruncated_doc():
    """다시 읽기 글이 잘려도 끝맺음 값 대조는 문서 전체로 — 뒤쪽 표의 380,000 을 「없다」 고 돌려보내던 것(12-22 v4 요청 26)."""
    from zzaimy.app import doc_review
    rows = "\n".join(f"| 항목{i} | {i * 7},000 |" for i in range(3000))
    full = rows + "\n| 반도체 환경 고도화 | 380,000 |"
    cut = doc_review.FULL_MAX
    assert len(full) > cut
    msg = "표를 채웠습니다: 반도체 환경 고도화 380,000천원."
    assert doc_agent.unbacked_figures(msg, "\n지금 문서 전체:\n" + full[:cut] + "\n…(뒤는 줄임)")
    assert doc_agent.unbacked_figures(msg, "\n지금 문서 전체:\n" + full) == []


def test_run_finish_value_check_uses_doc_text_not_cut_review():
    """run 의 끝맺음 값 대조는 doc_text(줄이지 않은 전체)로 — 잘린 다시 읽기 글만 보고 돌려보내지 않는다(12-22 v4 요청 26)."""
    tools = [doc_agent.Tool("hwp_write", "쓰기", lambda a: "썼다", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    msg = "과제6 표를 채웠습니다: 반도체 환경 고도화 380,000천원."
    replies = [_step("hwp_write", field="본문", text="글"), _step("finish", message=msg), _step("finish", message=msg)]
    cut = "마치기 전에 작업본을 처음부터 다시 읽는다.\n\n지금 문서 전체:\n\n| 항목 | 1,000 |\n…(뒤는 줄임)"
    ep = doc_agent.run(_client(replies), "과제6 써 줘", lambda: "상태", tools, review=lambda full=False: cut,
                       doc_text=lambda: "| 항목 | 1,000 |\n| 반도체 환경 고도화 | 380,000 |")
    assert ep.finished and not any("작업본에 없다" in str(s.get("observation")) for s in ep.steps)


def test_old_value_in_change_report_is_not_a_filled_value():
    """「기준값: 74.0 → 72.9」·「❌ 74.0」 의 74.0 은 바꾸기 전 값이다 — 문서에 없어도 돌려보내지 않는다(12-22 v4 요청 35)."""
    rv = "\n지금 문서 전체:\n| 자체 취업률 | 72.9 | 78.0 |"
    msg = "목표값을 비교해 고쳤습니다.\n- 자율④ 자체 취업률 기준값: 74.0 → 72.9\n| 요약본 | 기준값 | ❌ 74.0 |"
    assert doc_agent.unbacked_figures(msg, rv) == []
    assert doc_agent.unbacked_figures("취업률 75.5%를 채웠습니다.", rv)          # 바뀐 뒤 값이 없으면 여전히 짚는다


def test_scope_allows_front_matter_when_request_names_summary():
    from zzaimy.app import webhwp_agent as wa
    assert wa._FRONT_ASK.search("성과지표 목표값이 Ⅱ장 총괄표, 요약본에 쓴 거랑 맞는지 확인해 줘")
    assert not wa._FRONT_ASK.search("2.3.1 사업 성과관리 체계 써 줘")


def test_unbacked_fixes_ignores_section_number_in_claim():
    """「4.1 1차년도 세부 산출내역 표(표168)를 자료 그대로 채웠습니다」 의 4.1 은 절 번호 — 채운 값으로 보지 않는다(12-22 v4 요청 41).
    채웠다고 한 금액이 작업본에 없으면 여전히 잡는다."""
    from zzaimy.app import doc_agent as da
    rv = "\n이번에 쓴 절의 글:\n| 영역 | 합계 |\n| ① | 2,000 |"
    msg = "4.1 1차년도 세부 산출내역 표(표168)를 자료 그대로 채웠습니다."
    assert da.unbacked_fixes(msg, rv) == [] and da.unbacked_figures(msg, rv) == []
    assert da.unbacked_fixes("4.1 1차년도 합계를 3,500으로 고쳤습니다.", rv)
    assert da.unbacked_figures("합계 3,500을 채웠습니다.", rv)


def test_titled_docs_points_to_project_material_by_title():
    """기준 문서만 열여섯 번 찾던 걸음(12-23 v4 재회차 요청 19) — 제목이 검색어와 맞는 프로젝트 자료를 고른다."""
    from zzaimy.app import doc_agent as da
    nouns = lambda q: [w for w in q.split() if len(w) >= 2]
    docs = [(1, "메모 Ⅱ 1.2. [과제2] 구성원 의견수렴 및 학내 합의·참여유도"), (2, "자료 Ⅱ 2.2. 산업체 공동운영형"), (3, "회의록 구성원")]
    got = da.titled_docs("과제2 구성원 의견수렴 프로그램", docs, nouns)
    assert [g[1] for g in got] == [1]


def test_titled_docs_uses_section_number_and_numbered_name():
    """절 번호·「지표-2」 는 명사 뽑기에서 빠져도 자료 제목을 가린다(12-23 v4 재회차 요청 1). 「2.2」 는 「2.2.2」 에 붙지 않는다."""
    from zzaimy.app import doc_agent as da
    nouns = lambda q: [w for w in q.split() if len(w) >= 2 and not any(c.isdigit() for c in w)]
    docs = [(1, "자료 Ⅲ 2.2. 자율성과지표(총괄표)"), (2, "자료 Ⅲ 2.2.2. 자율성과지표-2  마이크로디그리 교육운영 지수"),
            (3, "자료 Ⅲ 2.2.3. 자율성과지표-3  특성화 직무역량인증 지수"), (4, "메모 Ⅱ 2.2. 산업체")]
    got = da.titled_docs("자료 Ⅲ 2.2.2 자율성과지표", docs, nouns)
    assert got[0][1] == 2 and got[0][0] > max(g[0] for g in got[1:])
    got = da.titled_docs("자율성과지표-3 지표명", docs, nouns)
    assert got[0][1] == 3
    got = da.titled_docs("Ⅲ 2.2 자율성과지표 총괄표", docs, nouns)
    assert got[0][1] == 1


def test_title_name_mismatch_flags_wrong_indicator_name():
    """절 제목 이름이 같은 번호 자료 제목 이름과 다르면 알린다(12-23 v4 재회차 요청 1·34). 같으면 조용하다."""
    from zzaimy.app import doc_agent as da
    titles = ["자료 Ⅲ 2.2.2. 자율성과지표-2  마이크로디그리 교육운영 지수"]
    w = da.title_name_mismatch("절:2.2.2. 자율성과지표-2 : 기업 지정률", titles)
    assert w and "마이크로디그리 교육운영 지수" in w and "기업 지정률" in w
    assert da.title_name_mismatch("2.2.2. 자율성과지표-2 : 마이크로디그리 교육운영 지수", titles) is None
    assert da.title_name_mismatch("2.2.3. 자율성과지표-3 : 듀얼패스웨이 취업률", titles) is None      # 번호가 다른 자료
    assert da.title_name_mismatch("2.2. 자율성과지표", titles) is None                                  # 이름 없는 절


def test_read_then_write_then_finish_with_second_look_and_notes():
    # 읽기 걸음 표시(read_only_seen)가 마무리 검수 횟수(looked)와 섞이지 않는다 — 읽기 → 쓰기 → 끝맺음에서 검수·알림이 한 번씩
    seen = []
    tools = [doc_agent.Tool("hwp_table_view", "표 보기", lambda a: "표3 보기"),
             doc_agent.Tool("hwp_write", "쓰기", lambda a: "썼다", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("hwp_table_view", table=3), _step("hwp_write", field="본문", text="글"),
               _step("finish", message="썼습니다"), _step("finish", message="썼습니다"), _step("finish", message="썼습니다")]
    ep = doc_agent.run(_client(replies), "써 줘", lambda: "상태", tools,
                       second_look=lambda *a: seen.append("look") or "다시 읽는다", finish_notes=lambda: seen.append("notes") or ["알림"])
    assert ep.finished and seen.count("look") <= 1 and seen.count("notes") <= 1


def test_titled_chapter_reads_underscored_file_titles():
    """「메모_Ⅰ 2.2. …」 처럼 밑줄로 붙인 자료 이름도 장 표시로 읽는다 — \\w 는 밑줄을 낱자로 봐 놓쳤다(12-23 v4 재회차 요청 13 다시 보기)."""
    from zzaimy.app import webhwp_agent as wa
    cands = [{"name": "절:2. 특성화 계획 및 사업수행 의지", "chapter": "Ⅰ", "num": "2.2", "how": "아래 항목"},
             {"name": "절:2.2. 산업체 공동운영형 지산학협력 체계", "chapter": "Ⅱ", "num": "2.2", "how": "같은 번호"}]
    titles = ["메모_Ⅰ 2.2. 대학 중장기 발전계획과 연계한 특성화 계획의 일관성 및 연계", "자료_Ⅱ 2.2. [과제 2] 산업체 공동운영형 지산학협력 체계 구축"]
    assert wa.titled_chapter(cands, titles, "2.2 중장기 발전계획이랑 연계성 부분 써 줘.") == "Ⅰ"
    assert "메모_Ⅰ 2.2." in wa._titled_hint(cands, titles)
    assert wa.titled_chapter(cands, ["메모Ⅰ2.2 대학 중장기"], "2.2 중장기 발전계획") is None   # 낱자에 붙은 Ⅰ 는 장 표시로 보지 않는 것은 그대로


def test_main_write_of_sub_number_needs_matching_head_once():
    """요청 「1.2 …」 가 절 「1. …」 안의 소제목이면 메인이 바로 쓴 글 첫 줄도 「1.2.」 꼴 — 「1) …」 로 들어가 같은 절 소제목 꼴이 갈렸다(12-23 v4 재회차 요청 38)."""
    from zzaimy.app import webhwp_agent as wa
    from zzaimy.app import webhwp_templates as wt
    d = wt.build(wt.GRANT["self_review"])
    hw = wa.HwpTools.__new__(wa.HwpTools)
    hw._doc_bytes = lambda: d
    hw.request = "2.2 목표 대비 세부 성과 써 줘."
    f = "절:2. 목표 대비 성과"
    note = hw._part_head_note(f, "1) 세부 성과\n본문")
    assert "「2.2. 소제목」" in note
    assert hw._part_head_note(f, "1) 세부 성과\n본문") == ""          # 한 번만
    hw2 = wa.HwpTools.__new__(wa.HwpTools)
    hw2._doc_bytes = lambda: d
    hw2.request = "2.2 목표 대비 세부 성과 써 줘."
    assert hw2._part_head_note(f, "2.2. 세부 성과\n본문") == ""       # 맞는 머리
    assert "「2.2. 소제목」" in hw2._part_head_note(f, "<표> 학과별 성과\n| a | b |")   # 소제목 없이 표부터(12-24 요청 8)
    hw2._part_told = set()
    assert hw2._part_head_note(f, "<표> 표\n\n2.2. 세부 성과\n본문") == ""           # 요청 번호 줄이 있으면 그대로
    hw2.request = "2. 목표 대비 성과 써 줘."
    assert hw2._part_head_note(f, "1) 세부 성과") == ""              # 절 번호 그대로 짚은 요청


def test_near_looping_catches_counting_repeats_not_prose():
    """숫자만 바뀌며 같은 꼴을 되풀이하는 생성도 끊는다(12-24 v4 회차 요청 33: 한 걸음 93분·28만 자). 보통 글·표 값은 그대로."""
    import random
    from zzaimy.app import doc_agent as da
    rep = "".join(f'[{i // 11 + 3}, {i % 11 + 1}, "확인 필요"], ' for i in range(2000))
    assert not da.looping(rep[-da.LOOP_WINDOW:]) and da.near_looping(rep)
    rnd = random.Random(1)
    words = ["특성화", "학과", "교육과정", "산업체", "협력", "운영", "성과", "지표", "목표", "기준값", "달성", "전략", "취업률", "현장실습", "기업",
             "마이크로디그리", "인증", "역량", "진단", "프로그램", "연계", "구축", "확대", "개편", "지원", "평가", "환류", "학생", "교원", "예산"]
    prose = " ".join(rnd.choice(words) + rnd.choice(["을", "를", "이", "가", "의", "와", "으로"]) + (f" {rnd.randint(1, 999)}명" if rnd.random() < .2 else "")
                     for _ in range(4000))
    assert not da.near_looping(prose)
    cells = ", ".join(f'[{r}, {c}, "{rnd.uniform(0, 99):.1f}"]' for r in range(3, 300) for c in range(4, 11))
    assert not da.near_looping(cells)


def test_finish_message_with_chinese_words_bounces_once():
    """끝맺음 글에 섞인 중국어 낱말(「고칠之处」)도 한 번 돌려보낸다 — 작업본만 보던 점검이 놓쳤다(12-24 v4 회차 요청 35)."""
    tools = [doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    ep = doc_agent.run(_client([_step("finish", message="모두 일치합니다. 고칠之处 없습니다."),
                                _step("finish", message="모두 일치합니다. 고칠 곳 없습니다.")]),
                       "목표값 맞는지 봐 줘", lambda: "상태", tools)
    assert "之处" in ep.steps[0]["observation"] and ep.finished and len(ep.steps) == 2
    ep = doc_agent.run(_client([_step("finish", message="「規定」 표기를 그대로 두었습니다.")]), "「規定」 표기 확인해 줘", lambda: "상태", tools)
    assert ep.finished and len(ep.steps) == 1                     # 요청에 있던 한자는 그대로


def test_main_write_of_second_requested_sub_number_is_accepted():
    """요청이 「2.2 … 이랑 2.3 … 써 줘」 면 「2.3.」 으로 시작하는 글도 맞는 머리 — 2.2 로 시작하라며 돌려보냈다(12-25 v4 1224b 요청 39)."""
    from zzaimy.app import webhwp_agent as wa
    from zzaimy.app import webhwp_templates as wt
    d = wt.build(wt.GRANT["self_review"])
    hw = wa.HwpTools.__new__(wa.HwpTools)
    hw._doc_bytes = lambda: d
    hw.request = "2.2 목표 대비 세부 성과랑 2.3 우수 사례 써 줘."
    f = "절:2. 목표 대비 성과"
    assert hw._part_head_note(f, "2.3. 우수 사례\n본문") == ""
    assert "소제목" in hw._part_head_note(f, "1) 우수 사례\n본문")
