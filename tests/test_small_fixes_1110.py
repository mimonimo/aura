"""11-10 운영 검증에서 남은 작은 결함 — 작업본을 바꾼 뒤 같은 인자 다시 하기, 찾기 공백 꼴, 금액을 자리표시로 보지 않기, 날짜 열 최소 폭."""
import json
from types import SimpleNamespace

from zzaimy.app import doc_agent
from zzaimy.app import webhwp_edit_ops as eo
from zzaimy.app import webhwp_templates as wt
from zzaimy.app.main import _PLACEHOLDER
from zzaimy.ingest.hwpx_fill import _min_col_widths


def _client(replies):
    it = iter(replies)

    class C:
        def create(self, **kw):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(it)))])
    return SimpleNamespace(model="m", client=SimpleNamespace(chat=SimpleNamespace(completions=C())))


def _step(action, **args):
    return json.dumps({"thought": "t", "action": action, "args": args}, ensure_ascii=False)


def test_same_args_after_switching_work_doc_is_a_new_try():
    cur = {"doc": 1}
    calls = []
    tools = [doc_agent.Tool("hwp_replace", "바꾸기", lambda a: calls.append((cur["doc"], a["find"])) or f"문서{cur['doc']}", writes=True),
             doc_agent.Tool("hwp_switch", "바꾸기", lambda a: cur.update(doc=2) or "바꿨다"),
             doc_agent.Tool("finish", "끝", lambda a: "", final=True)]
    replies = [_step("hwp_replace", find="시험1"), _step("hwp_switch", doc="원본"), _step("hwp_replace", find="시험1"),
               _step("hwp_replace", find="시험1"), _step("finish", message="끝")]
    ep = doc_agent.run(_client(replies), "지워 줘", lambda: "s", tools, scope=lambda: str(cur["doc"]))
    assert calls == [(1, "시험1"), (2, "시험1")]                       # 바꾼 뒤 첫 번은 실제로 돌고, 같은 문서의 되풀이만 막힌다
    assert "이미 썼다" in ep.steps[3]["observation"] and ep.finished


def test_replace_finds_text_despite_leading_space_or_fullwidth_space():
    d = wt.build(wt.GRANT["budget_change"])
    d, _ = eo.replace_text(d, {"find": "변경 사유", "replace": "변경　사유"})       # 문서 글에 전각 공백
    d2, msg = eo.replace_text(d, {"find": " 변경 사유", "replace": "조정 사유"})
    assert "곳을 바꿨다" in msg


def test_amounts_are_not_placeholders():
    assert not _PLACEHOLDER.search("총사업비 500,000,000원") and not _PLACEHOLDER.search("1000명")
    assert _PLACEHOLDER.search("제000호") and _PLACEHOLDER.search("20○○. ○.") and _PLACEHOLDER.search("「○○○○ 사업」")


def test_date_and_short_value_columns_keep_one_line_width():
    rows = [["프로그램명", "일시", "장소", "주요 내용"],
            ["고객만족 서비스 관리사 특강", "2018. 10. 06(토) 1일", "협동관 컨벤션홀", "아주 긴 서술 " * 10],
            ["소방안전관리자 특강", "2018. 11. 03(토) ~ 11. 11(일)", "미래관 251호", "긴 서술 " * 10]]
    m = _min_col_widths(rows, 4, 1000)
    one_char = 1000 * 1.05
    assert m[1] >= 7 * one_char           # 「2018. 10. 06(토)」 한 덩이(약 8자 폭)가 한 줄
    assert m[2] >= 7 * one_char           # 짧은 값 열 「협동관 컨벤션홀」


def test_finish_with_all_sections_empty_is_nudged_once_to_delegate():
    """채워 달라는 요청인데 양식만 만들고 빈 절을 다 남긴 채 끝내던 일(11-10 대화 182·185, 절 25개 가운데 0개) —
    끝내기 전에 한 번만 빈 절을 delegate_section 으로 한 번에 맡기라고 되짚는다(걸음이 남았고 맡기기 도구가 있을 때만, 판단은 에이전트)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    fin = src[src.index("def t_finish(a: dict)"):]
    fin = fin[:fin.index("\n        def ", 10)]
    assert 'empty_checked["done"] = True' in fin and "delegate_section {{sections: [빈 절 전부]}}" in fin
    assert "doc_agent._STEP.get()" in fin and '== "delegate_section" for t_ in tools' in fin
    assert 'empty_checked = {"done": False}' in src



def test_finish_keeps_first_message_after_empty_nudge():
    """빈 절 되짚기 뒤 짧은 덧말만 다시 내면 앞서 쓴 끝내는 말(넣은 값 목록)이 사라졌다(11-12 특성화 재현 3차 2단계) — 앞 말을 살린다."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    fin = src[src.index("def t_finish(a: dict)"):]
    fin = fin[:fin.index("\n        def ", 10)]
    # 겹치는 말이면 앞 말만 남긴다(finish_overlaps) — 아니면 앞 말 뒤에 덧말을 잇는다
    assert 'held_finish["text"] = msg' in fin and 'else prev_ + "\\n\\n" + msg' in fin and "finish_overlaps(msg, prev_)" in fin
    assert 'held_finish = {"text": ""}' in src

def test_calc_from_supported_numbers_is_not_flagged():
    """근거 수치끼리 셈한 결과에는 「근거 확인 필요」를 붙이지 않는다 — 근거에 없는 수로 한 셈은 그대로 표시."""
    from zzaimy.verify.numbers import flag_unsupported
    ev = ["사업비 월 500만 원, 기간 12개월"]
    out, flagged = flag_unsupported("총액은 500만 원 × 12개월 = 6,000만 원입니다. 결론적으로 6,000만 원이 필요합니다.", ev)
    assert not flagged and "확인 필요" not in out
    out, flagged = flag_unsupported("총액은 700만 원 × 12개월 = 8,400만 원입니다.", ev)
    assert flagged


def test_agent_state_lists_uploaded_pictures_by_upload_name():
    """에이전트 상태에 프로젝트에 올린 그림 파일을 올린 이름으로 보인다 — 이름이 그림 속 글로 바뀌거나 다른 문서에 이어져 「없다」 고 판단하던 것(11-13 5차)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    assert "프로젝트에 올린 그림 파일" in src and 'get("original_filename")' in src
    blk = src[src.index("pics_ = []"):src.index("프로젝트에 올린 그림 파일")]
    assert "_viewer_sees(session_id, d)" in blk                     # 열람 범위 밖 문서 이름은 보이지 않는다


def test_fact_ask_with_empty_sections_is_sent_back_to_write_first():
    """보고서를 쓰라는 요청인데 절 하나만 쓰고 학년·학번만 묻고 끝나던 일(12-06 69차 E) — 사실 값만 묻고 빈 절이 남았으면
    한 번 돌려보내 「확인 필요」 로 두고 빈 절부터 쓰게 한다(결정 값을 묻는 것은 그대로)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    ask = src[src.index("ask_empty: list[bool] = []"):]
    i = ask.index("if (not ask_empty and hw is not None")
    blk = ask[i:i + 1500]
    assert "all(x[\"kind\"] != _asks.DECISION for x in items)" in blk and "delegate_section {sections: [빈 절 전부]}" in blk
    assert blk.index("ask_empty.append(True)") < blk.index("raise doc_agent.Retry")


def test_ask_after_writing_must_say_what_was_written_and_answer_is_not_the_ending():
    """70차 E: 절 다섯을 써 놓고 묻는 글에 물을 값만 적음 → 쓴 것을 첫머리에 적게 한 번 돌려보냄.
    70차 F: 작업본에 쓴 요청을 answer_question 의 채팅 초안으로 끝냄 → finish 로 끝내게 한 번 돌려보냄."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    ask = src[src.index("        def t_ask(a: dict)"):]
    ask = ask[:ask.index("\n        def ", 10)]
    i = ask.index("if (touched_a and not ask_done")
    assert i < ask.index("_asks.add_pending(") and "ask_done.append(True)" in ask[i:i + 600]
    ans = src[src.index("        def t_answer(a: dict)"):]
    ans = ans[:ans.index("kw = dict(")]
    assert "answer_bounced.append(True)" in ans and "finish {message" in ans and 'lead_start["writes"]' in ans


def test_friendly_change_line_hides_tool_internals():
    """71차 G 2단계: 걸음 한도로 끊긴 답에 도구 결과의 검사·번호 밀림·인자 묶음이 그대로 나갔다."""
    from zzaimy.app.main import _friendly_change as f
    assert f("표3 을 만들었다(6행×5열, 머리줄 있음). [표3 보기 검사] 문제 없음. 표 수가 2개에서 3개로 바뀌어 뒤쪽 표 번호가 밀렸다") \
        == "표3을 만들었습니다(6행×5열, 머리줄 있음)"
    assert f("표 서식을 입혔다(표 2; head_fill=#E5E5E5, outer=0.4)") == "표 서식을 입혔습니다"
    assert f("이 작업본에는 절 필드가 없다 — hwp_tables 로") == "" and f("바꾸지 않았다 — 표3") == ""


def test_delete_table_with_only_auto_paragraph_fields_is_allowed():
    """71차 G 2단계: 방금 넣은 표가 문단마다 붙는 자동 누름틀(문단:N) 때문에 서식 표로 막혀 지우지 못함."""
    from zzaimy.app import webhwp_edit_ops as eo
    src = (__import__("pathlib").Path(eo.__file__)).read_text(encoding="utf-8")
    blk = src[src.index('if op == "delete_table":'):]
    blk = blk[:blk.index("sx = doc.secs")]
    assert 'not str(f).startswith("문단:")' in blk
    assert 'keys_[0] in st_' in src


def test_one_char_replace_in_many_places_is_refused():
    """71차 G 2단계: 표 칸 「토」 를 비운다며 본문 「(토)」 까지 지움 — 여러 곳에 있는 한 글자 찾기는 막는다."""
    import pytest
    from zzaimy.app import webhwp_edit_ops as eo
    src = (__import__("pathlib").Path(eo.__file__)).read_text(encoding="utf-8")
    assert "한 글자 「{find.strip()}」 는 문서 여러 곳" in src
    assert hasattr(eo, "replace_text") and pytest is not None


def test_table_inserted_after_body_cell_table_gets_placement_note():
    """71차 G 2단계: 날짜별 표를 본문 칸이 든 머리 표 「뒤」 로 넣어 본문 밖에 놓음 — 자리 안내를 붙인다."""
    from zzaimy.app import webhwp_edit_ops as eo
    long_ = "가" * 320
    d, _ = eo.table_insert(__import__("tests.test_webhwp_edit_ops", fromlist=["_doc"])._doc(),
                           {"at": {"field": "1. 변경 사유"}, "values": [["머리"], [long_]]})
    no = next(t["no"] for t in eo.list_tables(eo._Doc(d)) if t["head"].startswith("머리"))
    note = eo.body_cell_note(d, {"at": {"table": no, "where": "after"}})
    assert "본문 글" in note and "after_text" in note
    assert eo.body_cell_note(d, {"at": {"field": "1. 변경 사유"}}) == ""


def test_meta_talk_catches_defending_against_review_candidate():
    """72차 E 2단계: 끝맺음 끝에 다시 읽기 후보에 대꾸한 「…여러 행에 걸쳐 있는 것이 정상입니다」."""
    from zzaimy.app.doc_agent import meta_talk
    assert meta_talk("참고로 표3은 흐름도 형태라 같은 이름이 여러 행에 걸쳐 있는 것이 정상입니다.")
    assert not meta_talk("「4. 예산 집행 내역」 절을 표로 정리했습니다. 합계 4,200,000원이 맞습니다.")


def test_asked_length_and_new_text_chars():
    """72차 G 1단계: 「한 페이지 이상」 요청에 본문 565자로 마침 — 요청 분량을 읽고 새로 쓴 글자 수와 견줘 한 번 되짚는다."""
    from zzaimy.app.main import _asked_length
    from zzaimy.app import webhwp_edit_ops as eo
    from tests.test_webhwp_edit_ops import _doc
    assert _asked_length("한 페이지 넘게 써 줘") == 1000 and _asked_length("800자 정도로") == 800
    assert _asked_length("2쪽 분량으로") == 2000 and _asked_length("보고서 써 줘") == 0
    d = _doc()
    st = eo.unit_texts(d)
    assert eo.new_text_chars(d, st) == 0
    d2, _ = eo.table_insert(d, {"at": {"field": "1. 변경 사유"}, "values": [["가나다"], ["라마 바사"]]})
    assert eo.new_text_chars(d2, st) == 7
    src = (__import__("pathlib").Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    assert "length_checked.append(True)" in src and "want_ * 0.6" in src


def test_repeat_block_strips_leading_numbers_from_names(monkeypatch):
    """특성화 v3 1번 요청: 이름에 번호를 붙여 넘겨 「1.1. 1. 정원감축」「1) ① 규정」 처럼 번호가 겹쳤다 — 이름 앞 번호를 뗀다."""
    from zzaimy.app import webhwp_edit_ops as eo, webhwp_blocks as wb
    from tests.test_webhwp_edit_ops import _doc
    got = {}

    def fake(x, head, names, ids, taken):
        got["names"] = names
        return x, ["ok"]
    monkeypatch.setattr(wb, "repeat_tree", fake)
    eo.repeat_block(_doc(), {"field": "1. 변경 사유", "names": [
        {"name": "1. 정원감축 및 학과 개편", "children": ["① 규정 정비", "(2) 학과 지원", "[과제1] 그대로"]}, "2) 의견수렴", "2026 계획"]})
    n = got["names"]
    assert n[0]["name"] == "정원감축 및 학과 개편" and n[0]["children"] == ["규정 정비", "학과 지원", "[과제1] 그대로"]
    assert n[1] == "의견수렴" and n[2] == "2026 계획"


def test_read_found_by_project_title_and_scoped_empty_nudge():
    """특성화 v3 3번: 프로젝트 문서를 제목으로 읽으려다 「결과에 없던 문서」 로 막힘, 「표지 채워 줘」 에 빈 절 132개를 다 맡기라는 되짚기."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    pick = src[src.index("        def pick_found(want: str)"):]
    pick = pick[:pick.index("\n        def ", 10)]
    assert "past_docs(forms=True)" in pick and "found_docs.setdefault(ex_[0][0]" in pick
    assert "scoped_ = (len(empty_) > 15 or" in src and "not scoped_ and not empty_checked" in src


def test_workbook_mentions_guard_new_doc():
    """특성화 v3 4번: 「사업계획 요약본 써 줘」 에 작업본 안 「사업계획 요약본」 자리를 두고 새 문서를 만들었다 — 요청이 짚은 작업본 안 제목 글을 찾는다."""
    import io, zipfile
    from zzaimy.app.main import _workbook_mentions
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Contents/section0.xml", "<hp:t>사업계획 요약본</hp:t><hp:t>1. 대학 현황</hp:t><hp:t>2026</hp:t>")
    d = buf.getvalue()
    assert _workbook_mentions(d, "사업계획 요약본 써 줘") == ["사업계획 요약본"]
    assert _workbook_mentions(d, "대학 현황 표 채워 줘") == ["1. 대학 현황"]
    assert _workbook_mentions(d, "공문 기안해 줘") == []
    src = (__import__("pathlib").Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    assert "_guard_new_doc(hw.start)" in src and "_guard_new_doc(hw.form_create)" in src


def test_paragraph_holding_nested_table_is_not_deleted():
    """74차 G 3단계: 칸 안 표를 품은 문단이 「 T0 」 으로 보여 set_paragraph 빈 글로 지워 날짜별 표가 사라졌다."""
    from zzaimy.app import webhwp_edit_ops as eo
    src = (__import__("pathlib").Path(eo.__file__)).read_text(encoding="utf-8")
    assert 'bool(re.search(r"\\x00T\\d+\\x00", p_))' in src and "칸 안에 든 표 자리다" in src
    assert "[칸 안에 든 표 — 글 문단 아님]" in src


def test_whole_doc_nudge_skips_requests_that_name_a_section():
    """「4-4 써 줘」(번호)·「과제3 인재육성 제도 혁신 써 줘」(제목 낱말)는 일부 요청 — 빈 절 되짚기를 하지 않는다(12-24 v4 회차 요청 7·18·22)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    blk = src[src.index("if touched_ and not whole_checked"):]
    blk = blk[:blk.index("raise doc_agent.Retry(f\"끝내기 전에: 절 {len(secs_w)}개")]
    assert "asked_sections(hw._doc_bytes()" in blk and "w in str(x.get(\"name\") or \"\")) >= 2 for x in secs_w" in blk
    assert "and not part_w:" in blk


def test_form_table_refusal_carries_text_gate_reason():
    """서식 표 자리를 못 맞춰 표 밖 글만 쓰다 다른 관문에 막히면 그 까닭도 돌려준다(12-24 v4 회차 요청 32)."""
    import inspect
    from zzaimy.app import webhwp_agent as wa
    src = inspect.getsource(wa)
    assert "표 밖 글도 막혔다" in src and 'wrote_ = ""' in src


def test_after_write_table_check_skips_untouched_form_tables():
    """쓴 절의 표 검사는 이번에 쓴 표만 — 같은 절 끝에 걸린 목차 상자(손대지 않은 양식 표)의 경고를 붙이지 않는다(12-25 v4 1224b 요청 7)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/webhwp_agent.py").read_text(encoding="utf-8")
    body = src[src.index("def _after_write("):]
    body = body[:body.index("\n    def ", 10)]
    assert "mine_ = [c.strip() for ln in text.splitlines()" in body and "if mine_ and not any(" in body


def test_pics_in_section_counts_section_pictures(tmp_path):
    """절을 다시 써서 그 절 그림·도식이 빠지면 알리는 데 쓰는 셈(12-25 v4 1224b 요청 10: 1.2 도식이 조용히 빠짐)."""
    import io, zipfile
    from zzaimy.app import webhwp_agent as wa
    fp = lambda n, i: (f'<hp:p id="2"><hp:run><hp:ctrl><hp:fieldBegin id="{i}" type="CLICK_HERE" name="{n}" editable="1"><hp:parameters/></hp:fieldBegin></hp:ctrl>'
                       f'<hp:t>글</hp:t><hp:ctrl><hp:fieldEnd beginIDRef="{i}" fieldid="{i}"/></hp:ctrl></hp:run></hp:p>')
    pic = '<hp:p id="3"><hp:run><hp:pic id="9"><hc:img binaryItemIDRef="image1"/></hp:pic></hp:run></hp:p>'
    xml = '<hs:sec xmlns:hs="s" xmlns:hp="p" xmlns:hc="c">' + fp("절:1. 가", 1) + pic + pic + fp("절:2. 나", 2) + pic + "</hs:sec>"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", xml)
    d = buf.getvalue()
    assert wa.pics_in_section(d, "절:1. 가") == 2 and wa.pics_in_section(d, "절:2. 나") == 1
    assert wa.pics_in_section(d, "절:1. 가", "tbl") == 0
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/webhwp_agent.py").read_text(encoding="utf-8")
    assert "[그림 빠짐]" in src and "[표 빠짐]" in src and "lost_pics = max(0, pics_in_section(raw, field) - pics_in_section(data, field))" in src


def test_answer_question_bounced_when_fix_was_requested_but_nothing_written():
    """「맞는지 확인하고 다르면 고쳐 줘」 에 대조 결과만 답하고 끝냄 → 고치는 일이면 한 번 돌려보냄(12-25 v4 1224b 요청 35)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    ans = src[src.index("        def t_answer(a: dict)"):]
    ans = ans[:ans.index("kw = dict(")]
    i = ans.index("고쳐|고치|수정")
    blk = ans[i - 200:i + 900]
    assert '<= lead_start["writes"]' in blk and "answer_bounced.append(True)" in blk and "hwp_table_edit" in blk


def test_diagram_plan_gate_counts_sections_rewritten_this_request():
    """이미 채운 절에 이어 쓴 절(1.1 뒤 1.2)도 도식 계획 되짚기에 든다 — 새로 채운 절만 보아 계획을 두고 끝냄(12-25 v4 1225 요청 9)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    assert 'lead_start["written"] = dict(_w0)' in src
    i = src.index('new_p = hw.filled_sections(hw.fid()) - set(lead_start.get("filled") or set())')
    assert "v != _w0.get(k)" in src[i:i + 600]


def test_hwp_fields_under_warns_when_request_number_points_elsewhere():
    """hwp_fields under 로 좁힌 자리가 요청 번호의 자리가 아니면 그 자리에서 알린다 — Ⅱ장 2.1 자료 일곱 조각을 읽은 뒤에야 쓰기 자리 확인이 돌려보냄(12-25 v4 1225 요청 12)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/webhwp_agent.py").read_text(encoding="utf-8")
    body = src[src.index("    def fields(self, a: dict) -> str:"):src.index("    def section_order(self) -> str:")]
    assert "ref_note(data_, self.request, f0" in body and "[자리 확인]" in body


def test_read_found_by_project_title_before_any_search():
    """12-27 v4 1226 요청 36: 다시 읽기가 《메모 Ⅲ 2.3.1 …》 을 이름으로 보였는데 찾기 전이라 「찾은 문서가 없다」 로 두 번 막혔다 —
    찾기 전에도 프로젝트 자료 제목으로 짚으면 pick_found 로 읽는다(못 찾으면 예전처럼 찾기부터)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    blk = src[src.index("        def t_read_found(a: dict)"):]
    blk = blk[:blk.index("search 로 찾은 문서가 없다") + 40]
    assert "if not found_docs:" in blk and "pick_found(" in blk and "if did is None:" in blk


def test_ask_user_without_document_nudges_answer_question():
    """작업 문서·프로젝트 없는 대화의 묻는 말은 되묻기 전에 answer_question 으로 — 규정 질문을 문서 작성으로 읽고 기간·기한을 되물었다
    (12-27 규정 QA 전수조사 b1-880-2)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    blk = src[src.index("if (not ask_rule_q and not project"):]
    blk = blk[:blk.index("touched_a = ")]
    assert "answer_question" in blk and "ask_rule_q.append(True)" in blk and "_asks.DECISION" in blk


def test_rules_search_appends_article_list_of_hit_regulation():
    """규정 찾기 결과 뒤에 그 규정의 조 목록 — 결과 조 밖의 조(다음 조·총칙)를 골라 읽게(12-27 규정 QA)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    assert 'toc_ = _rule_toc(hits[:4]) if src == "rules" else ""' in src
    blk = src[src.index("def _rule_toc("):]
    blk = blk[:blk.index("def found_texts(")]
    assert "db.chunks_for_docs" in blk and "read_found" in blk and "len(seen_d) >= 2" in blk
