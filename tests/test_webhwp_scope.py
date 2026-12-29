"""요청 범위 알림 — 요청이 짚은 절 밖 자리·점검만 하는 요청의 고치기·장이 갈리는 번호를 한 번 알리고, 같은 호출을 다시 내면 한다(12-11).
작은 합성 서식(장 셋, 장마다 같은 번호 「2.」「2.2」, 장 앞 표지 표)으로 본다."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tests.test_webhwp_fields import _hwpx, _p
from tests.test_webhwp_fields import _table as _tbl
from tests.test_webhwp_placement import _empty, _rect
from zzaimy.app import doc_agent
from zzaimy.app import webhwp_agent as wa
from zzaimy.app import webhwp_fields as wf


def _table(rows: list[list[str]], base: int) -> str:
    """칸 자리(cellAddr)까지 든 표 — 편집 도구의 표 목록(list_tables)이 읽는 꼴."""
    x = _tbl(rows, base)
    for i, r in enumerate(rows):
        for j, _c in enumerate(r):
            x = x.replace("<hp:tc><hp:subList>", f'<hp:tc><hp:cellAddr colAddr="{j}" rowAddr="{i}"/><hp:cellSpan colSpan="1" rowSpan="1"/><hp:subList x="">', 1)
    return x


def _doc() -> bytes:
    sec = (_p("2026년 시험 사업계획서", 11)
           + _table([["대학명", ""], ["총괄책임자", ""]], 100)
           + _rect("Ⅰ. 사업추진 목표", 200) + _empty(210)
           + _p("1. 대내·외 여건 분석", 220) + _empty(221)
           + _p("2. 특성화 계획 및 사업수행 의지", 230) + _empty(231)
           + _rect("Ⅱ. 사업추진 계획", 400) + _empty(410)
           + _p("2.1. 진로설계 기반 구축", 420) + _empty(421)
           + _p("2.1.1. 추진배경 및 목표", 430) + _empty(431)
           + _p("2.2. 교육인프라 구축", 440) + _empty(441)
           + _p("2.2.1. 추진배경 및 목표", 450) + _empty(451)
           + _table([["지표", "목표"], ["", ""]], 600)
           + _rect("Ⅲ. 성과관리", 700) + _empty(710)
           + _p("1. 자율성과지표", 720) + _empty(721)
           + _table([["성과지표", "값"], ["", ""]], 800))
    data, _ = wf.fieldize(_hwpx(sec))
    return data


DATA = _doc()
I2, II2, II21, II22, II221, III1 = ("절:2. 특성화 계획 및 사업수행 의지", "절:2.1. 진로설계 기반 구축", "절:2.1.1. 추진배경 및 목표",
                                    "절:2.2. 교육인프라 구축", "절:2.2.1. 추진배경 및 목표", "절:1. 자율성과지표")


def test_asked_sections_by_number_title_and_chapter():
    got = wa.asked_sections(DATA, "교육인프라 구축 부분 써 줘")
    assert got == {II22, II221}                                        # 제목 낱말 + 아래 절
    assert wa.asked_sections(DATA, "Ⅲ장 써 줘") == {III1}
    assert {I2, II22, II221} <= wa.asked_sections(DATA, "2.2 써 줘")      # 장을 모르면 장마다 후보
    assert wa.asked_sections(DATA, "문서 전체 써 줘") is None              # 문서 전체 — 범위를 정하지 않는다
    assert wa.asked_sections(DATA, "자료 참고해서 잘 부탁해") is None       # 짚은 절을 못 가림


def test_title_words_match_word_heads_only():
    names = ["절:2.2. 산업체 공동운영형 지산학협력 체계", "절:1) 산학협력 거버넌스 기반 매칭"]
    assert wa.title_hits("지산학협력 부분 써 줘", names) == {names[0]}   # 「지산학협력」 이 「산학협력」 제목에 걸리지 않는다


def test_scope_note_outside_and_cover():
    req = "교육인프라 구축 부분 써 줘"
    assert wa.scope_note(DATA, req, [II221]) == ""
    out = wa.scope_note(DATA, req, [III1])
    assert out.startswith("요청 범위 밖") and "자율성과지표" in out and "같은 호출" in out
    assert "표지·첫 절 앞" in wa.scope_note(DATA, req, [None])           # 표지·현황 표
    assert wa.scope_note(DATA, "2.1과 Ⅲ장 1. 자율성과지표 써 줘", [III1]) == ""   # 여러 곳을 짚은 요청은 그 곳 모두
    assert wa.scope_note(DATA, "모든 절 다듬어 줘", [III1]) == ""


def test_check_only_requests():
    assert wa.check_only("사업비 표 합계 맞는지 확인해 줘")
    assert wa.check_only("작업본 처음부터 끝까지 한번 봐 줘. 빈 칸 있으면 알려 줘")
    assert not wa.check_only("빠진 거 있는지 보고 있으면 채워 줘")
    assert not wa.check_only("교육인프라 구축 써 줘")


def test_ref_note_uses_chapter_context_and_asks_when_unsettled():
    req = "2.2 중장기 발전계획 써 줘"
    # 앞서 Ⅰ장을 쓰던 대화 — Ⅱ장 2.2.1 은 후보가 아니다
    note = wa.ref_note(DATA, req, II221, "Ⅰ")
    assert note.startswith("쓰지 않았다(자리 확인)") and "Ⅰ장" in note and "특성화 계획" in note and "아래 항목" in note
    assert wa.ref_note(DATA, req, I2, "Ⅰ") == ""
    # 맥락이 없고 장마다 있으면 담당자에게 묻게
    assert "ask_user" in wa.ref_note(DATA, req, II22, None)
    # 장을 적었거나 제목 낱말이 한 장 후보와 맞으면 정해진 것
    assert wa.ref_note(DATA, "Ⅱ장 2.2 써 줘", II221, "Ⅰ") == ""
    assert wa.ref_note(DATA, "2.2 교육인프라 구축 써 줘", II221, "Ⅰ") == ""
    assert wa.ref_note(DATA, "교육인프라 써 줘", III1, None) == ""        # 번호가 없으면 번호 확인은 하지 않는다


class _Hw(wa.HwpTools):
    """작업본 바이트만 주는 HwpTools — DB·파일 없이 범위 알림만 본다."""

    def __init__(self, data: bytes, request: str):
        self.db, self.sid, self.request, self._data = None, 1, request, data

    def fid(self):
        return 1

    def _doc_bytes(self):
        return self._data

    def last_chapter(self, data):
        return None

    def _fields(self):
        from zzaimy.app import webhwp_write as ww
        return ww.fields(self._data)


@pytest.fixture
def in_tool():
    tok = doc_agent._IN_TOOL.set(True)
    yield
    doc_agent._IN_TOOL.reset(tok)


def test_gate_holds_once_then_allows_same_call(in_tool, caplog):
    import logging
    caplog.set_level(logging.INFO, logger="zzaimy.app.webhwp_agent")
    hw = _Hw(DATA, "교육인프라 구축 부분 써 줘")
    a = {"table": 3, "op": "set_cells", "start": [2, 1], "values": [["주민번호 900101"]]}
    with pytest.raises(doc_agent.Hold) as e:
        hw.scope_gate("hwp_table_edit", a, [III1])
    assert str(e.value).startswith("요청 범위 밖")
    tail = hw.scope_gate("hwp_table_edit", a, [III1])                   # 같은 호출을 다시 — 에이전트 판단으로 한다
    assert "요청 범위 알림 뒤" in tail and hw.scope_log and hw.scope_log[0]["tool"] == "hwp_table_edit"
    rec = hw.scope_log[0]                                              # 기록에는 도구·자리·인자 지문만 — 인자 글·값은 남기지 않는다
    assert rec["where"] == [III1] and len(rec["args_sha1"]) == 12 and "args" not in rec
    assert "set_cells" not in json.dumps(rec, ensure_ascii=False) and '"1"' not in json.dumps(rec["where"])
    assert caplog.records and all("주민번호 900101" not in r.getMessage() for r in caplog.records)
    with pytest.raises(doc_agent.Hold):                                 # 인자가 다르면 다시 알린다
        hw.scope_gate("hwp_table_edit", {**a, "start": [2, 2]}, [III1])
    assert hw.scope_gate("hwp_write", {"field": "2.2.1"}, [II221]) == ""   # 범위 안


def test_gate_outside_agent_loop_never_holds():
    hw = _Hw(DATA, "교육인프라 구축 부분 써 줘")
    assert hw.scope_gate("hwp_table_edit", {"table": 3}, [III1]) == ""   # MCP·시연처럼 루프 밖에서 부른 도구는 그대로


def test_gate_check_only_and_nested_calls(in_tool):
    hw = _Hw(DATA, "사업비 표 합계 맞는지 확인해 줘")
    with pytest.raises(doc_agent.Hold) as e:
        hw.scope_gate("hwp_table_edit", {"table": 2, "op": "set_cells"}, [])
    assert str(e.value).startswith("점검 요청")
    assert hw.scope_gate("hwp_table_edit", {"table": 2, "op": "shade"}, []) == ""   # 모양만 바꾸는 호출은 본문이 아니다
    assert hw.scope_gate("hwp_replace", {"find": "가"}, []) == ""                  # 세기만
    with hw._gated():                                                               # 도구 안의 도구는 알리지 않는다
        assert hw.scope_gate("hwp_fill", {"values": {"대학명": "가"}}, []) == ""


def test_gate_number_reference_on_section_write(in_tool):
    hw = _Hw(DATA, "2.2 중장기 발전계획 써 줘")
    hw.last_chapter = lambda data: "Ⅰ"
    with pytest.raises(doc_agent.Hold) as e:
        hw.scope_gate("hwp_write", {"field": II221, "text": "글"}, [II221], fields=[II221])
    assert "Ⅰ장" in str(e.value)
    assert hw.scope_gate("hwp_write", {"field": I2, "text": "글"}, [I2], fields=[I2]) == ""


def test_edit_targets_find_table_section():
    hw = _Hw(DATA, "")
    from zzaimy.app import webhwp_edit_ops as eo
    nos = [t["no"] for t in eo.list_tables(eo._Doc(DATA))]
    got = {n: hw._edit_targets("hwp_table_edit", {"table": n})[0] for n in nos}
    assert list(got.values()) == [None, II221, III1]                    # 표지 표 · Ⅱ 2.2.1 표 · Ⅲ 1. 표
    assert hw._field_targets(["칸:대학명", II22]) == [None, II22]


def test_delegate_gate_uses_resolved_sections(in_tool):
    from zzaimy.app import delegate as dg
    seen = []
    hw = SimpleNamespace(fid=lambda: 1, resolve=lambda n, kinds=None: "절:" + n if not n.startswith("절:") else n,
                         _field_targets=lambda names: names,
                         scope_gate=lambda tool, a, targets, fields=(): seen.append((tool, targets(), list(fields))) or "")
    d = dg.Delegator.__new__(dg.Delegator)
    d.hw = hw
    assert d._scope_gate({"sections": ["2.2. 교육인프라 구축"]}, [{"section": "2.2. 교육인프라 구축"}]) == ""
    assert seen == [("delegate_section", [II22], [II22])]


def _client(replies):
    it = iter(replies)

    class C:
        def create(self, **kw):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(it)))])
    return SimpleNamespace(model="m", client=SimpleNamespace(chat=SimpleNamespace(completions=C())))


def _step(action, **args):
    return json.dumps({"thought": "t", "action": action, "args": args}, ensure_ascii=False)


def test_loop_lets_held_call_run_when_repeated():
    """Hold 는 거절 기록에 남지 않는다 — 같은 인자로 다시 오면 루프가 도구를 다시 돌리고 도구가 한다."""
    ran, held = [], []

    def edit(a):
        if not held:
            held.append(1)
            raise doc_agent.Hold("요청 범위 밖 — 확인")
        ran.append(a["table"])
        return "표3: 칸 1개에 값을 넣었다."
    tools = [doc_agent.Tool("hwp_table_edit", "표", edit, writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("hwp_table_edit", table=3), _step("hwp_table_edit", table=3), _step("finish", message="표3 칸을 채웠습니다.")]
    ep = doc_agent.run(_client(replies), "교육인프라 써 줘", lambda: "s", tools)
    assert ran == [3] and ep.writes == 1
    assert "요청 범위 밖" in ep.steps[0]["observation"] and "같은 도구를 같은 인자로" not in ep.steps[1]["observation"]
    assert not doc_agent.can_hold()                                     # 루프 밖으로 나오면 꺼진다


def test_number_hint_for_missing_subsection():
    """서식에 없는 절(「2.2.3 …」)을 짚으면 번호가 가리킬 수 있는 절을 「그런 절 필드가 없다」 앞에 보인다(12-11 v4 10회차 요청 36)."""
    h = wa.number_hint(DATA, "2.2.3 운영 성과", "Ⅱ장 2.2.3 운영 성과 써 줘")
    assert "2.2. 교육인프라 구축" in h and "아래 항목" in h and "특성화 계획" not in h
    assert "특성화 계획" in wa.number_hint(DATA, "2.2.3 운영 성과", "", "Ⅰ") and "교육인프라" not in wa.number_hint(DATA, "2.2.3 운영 성과", "", "Ⅰ")
    assert wa.number_hint(DATA, "운영 성과") == ""                       # 번호가 없으면 붙이지 않는다
    note = wa.missing_section_note("절:2.2.3 운영 성과", ["절:2.2. 교육인프라 구축"], h)
    assert note.startswith("그런 절 필드가 없다. 번호로 보면")


def test_fields_list_shows_remaining_sections_when_cut():
    """칸이 많아 목록이 잘려도 남은 절 이름은 보인다(12-11 v4 10회차 요청 36: 2.2.x 칸에서 잘려 「2.3.」 절이 안 보임)."""
    class _L(wa.HwpTools):
        def __init__(self):
            self.db = None
        def fid(self):
            return 1
        def _fields(self):
            out = [{"name": "절:2. 성과관리", "kind": "절", "text": ""}]
            for i in range(80):
                out += [{"name": f"절:2.2.{i} 지표{i}", "kind": "절", "text": ""}, {"name": f"칸:목표값#{i}", "kind": "칸", "text": ""}]
            return out + [{"name": "절:2.3. 성과 공유·확산", "kind": "절", "text": ""}]
        def _paths(self):
            ps = {x["name"]: ["Ⅲ. 성과관리", x["name"][2:]] for x in self._fields()}
            return ps
    out = _L().fields({"under": "Ⅲ"})
    assert "나머지 필드" in out and "남은 절" in out and "절:2.3. 성과 공유·확산" in out


def test_asked_sections_reads_every_named_chapter():
    """장을 여럿 짚은 요청은 장마다 그 뒤 글로 그 장 안의 제목을 맞춘다(12-11 v4 11회차 요청 1: Ⅲ장 지표 표가 범위 밖으로 잡힘)."""
    got = wa.asked_sections(DATA, "Ⅱ장 교육인프라 구축 틀 잡고, Ⅲ장 자율성과지표 칸도 맞춰 줘")
    assert {II22, II221, III1} <= got and II21 not in got and I2 not in got
    assert wa.scope_note(DATA, "Ⅱ장 교육인프라 구축 틀 잡고, Ⅲ장 자율성과지표 칸도 맞춰 줘", [III1]) == ""


def test_ref_note_settles_on_chapter_most_titles_match(monkeypatch):
    """제목이 맞은 절이 한 장에 몰리면 덤으로 맞은 다른 장 하나 때문에 갈리지 않는다(12-11 v4 11회차 요청 5)."""
    from zzaimy.app import webhwp_write as ww
    every = [{"name": "절:1. 대학 현황", "chapter": "", "how": "같은 번호", "num": "1"},
             {"name": "절:1. 여건 분석", "chapter": "Ⅰ", "how": "같은 번호", "num": "1"},
             {"name": "절:2. 대학 기구표", "chapter": "", "how": "같은 번호", "num": "2"},
             {"name": "절:2. 특성화 계획", "chapter": "Ⅰ", "how": "같은 번호", "num": "2"},
             {"name": "절:3. 특성화분야 현황", "chapter": "", "how": "같은 번호", "num": "3"},
             {"name": "절:3. 진로 지원", "chapter": "Ⅱ", "how": "같은 번호", "num": "3"}]
    chap = {c["name"]: c["chapter"] for c in every}
    monkeypatch.setattr(ww, "ref_targets", lambda data, req: every)
    monkeypatch.setattr(ww, "field_chapters", lambda data: chap)
    monkeypatch.setattr(wa, "title_hits", lambda req, names: {"절:1. 대학 현황", "절:2. 대학 기구표", "절:3. 특성화분야 현황", "절:2. 특성화 계획"})
    q = "현황 1~3번, 대학 현황이랑 기구표, 특성화분야 현황 채워 줘"
    assert wa.ref_note(b"", q, "절:3. 특성화분야 현황", None) == ""
    assert wa.ref_note(b"", q, "절:3. 진로 지원", None).startswith("쓰지 않았다(자리 확인)")


def test_title_word_matches_end_of_longer_title_word():
    """「성과지표」 는 제목 낱말 「자율성과지표」 의 끝과 맞는다 — 범위 알림이 지표 표를 범위 밖으로 잡지 않게(12-11 다시 돌리기, 요청 35)."""
    names = ["절:2.2. 자율성과지표", "절:1. 대학 현황", "절:3. 진로 지원"]
    assert wa.title_hits("성과지표 목표값 맞는지 봐 줘", names) == {"절:2.2. 자율성과지표"}
    assert wa.title_hits("지표 봐 줘", names) == set()                      # 짧은 낱말은 끝 맞추기를 하지 않는다


def test_ref_note_dash_range_counts_numbers_inside(monkeypatch):
    """「4-1~4-3」 의 4-2 처럼 범위 안 번호도 요청의 번호 꼴(붙임표)로 본다(12-11 v4 11회차 요청 6)."""
    from zzaimy.app import webhwp_write as ww
    every = [{"name": "절:4-1. 교육비", "chapter": "", "how": "같은 번호", "num": "4.1"},
             {"name": "절:4.1. 1차년도", "chapter": "Ⅳ", "how": "같은 번호", "num": "4.1"},
             {"name": "절:4-2. 취업률", "chapter": "", "how": "같은 번호", "num": "4.2"},
             {"name": "절:4.2. 2차년도", "chapter": "Ⅳ", "how": "같은 번호", "num": "4.2"}]
    monkeypatch.setattr(ww, "ref_targets", lambda data, req: every)
    monkeypatch.setattr(ww, "field_chapters", lambda data: {c["name"]: c["chapter"] for c in every})
    assert wa.ref_note(b"", "4-1~4-3 교육 여건 표 채워 줘", "절:4-2. 취업률", None) == ""
    assert wa.ref_note(b"", "4-1~4-3 교육 여건 표 채워 줘", "절:4.2. 2차년도", None).startswith("쓰지 않았다(자리 확인)")


def test_ref_note_says_field_exists_and_names_subheading_from_titles():
    """「…는 그 가운데 없다」 를 「필드를 못 찾았다」 로 읽고 열한 번 다시 냈다 — 필드는 있고 자리가 다르다는 것, 자료 제목의 소제목 이름과
    요청 낱말이 어디에 맞는지를 함께(12-23 v4 재회차 요청 12)."""
    req = "2.2 중장기 발전계획 써 줘"
    note = wa.ref_note(DATA, req, II221, "Ⅰ", ["메모 Ⅰ 2.2. 중장기 발전계획 연계", "자료 Ⅱ 3.1 지표"])
    assert "는 있다" in note and "요청의 「2.2」 가 아니다" in note
    assert "「2.2. 중장기 발전계획 연계」" in note and "「중장기」" in note


def test_ref_note_titled_materials_beat_last_chapter():
    """앞 요청에서 Ⅱ장에 잘못 썼어도, 요청 낱말이 「메모 Ⅰ 2.2. …」 소제목에만 맞으면 Ⅰ장으로 본다(12-23 v4 재회차 요청 13)."""
    titles = ["메모 Ⅰ 2.2. 대학 중장기 발전계획과 연계한 특성화 계획", "자료 Ⅱ 2.2. [과제 2] 교육인프라 구축"]
    note = wa.ref_note(DATA, "2.2 중장기 발전계획이랑 연계성 써 줘", II221, "Ⅱ", titles)
    assert note.startswith("쓰지 않았다(자리 확인)") and "Ⅰ장" in note
    assert wa.ref_note(DATA, "2.2 중장기 발전계획이랑 연계성 써 줘", I2, "Ⅱ", titles) == ""


def test_place_where_it_fits_is_whole_document():
    """「원래 있는 그림은 맞는 자리에 넣고」 — 자리를 찾으라는 요청은 범위를 좁히지 않는다(12-24 v4 회차 요청 2: 예시 낱말로 한 절에 좁혀 두 번 막음)."""
    assert wa.asked_sections(DATA, "사진이나 교육인프라 그림처럼 원래 있는 그림은 맞는 자리에 넣어 줘") is None
    assert wa.asked_sections(DATA, "그림을 알맞은 곳에 넣어 줘") is None
    assert wa.asked_sections(DATA, "교육인프라 구축 부분 써 줘") == {II22, II221}   # 자리 말이 없으면 그대로


def test_report_words_keeps_tell_only_clause_of_mixed_request():
    """「OOO 남은 곳 … 알려 주고, 목차 쪽 번호 맞춰 줘」 — 앞 마디는 알리기만(12-26 v4 1225 요청 44: OOO 16곳을 지웠다)."""
    rw = wa.report_words("작업본 처음부터 끝까지 한번 봐 줘. 서식 안내 문구나 OOO 남은 곳, 빈 칸 있으면 알려 주고, 목차 쪽 번호 지금 문서에 맞춰 줘.")
    assert any("OOO" in w for w in rw) and not any("목차" in w for w in rw)
    assert wa.report_words("OOO 지워 줘") == []
    assert wa.report_words("OOO 남은 곳 찾아서 지우고 알려 줘") == []


def test_live_insert_text_gets_same_place_check_as_write(in_tool):
    """화면 넣기(hwp_live insert_text)도 절 쓰기와 같은 자리 확인 — 자리 확인에 다섯 번 막힌 글을 화면 넣기로 Ⅱ장에 넣었다(v4 1231 요청 12)."""
    hw = _Hw(DATA, "2.2 중장기 발전계획 써 줘")
    hw.last_chapter = lambda data: "Ⅰ"
    hw.resolve = lambda f: f if f.startswith("절:") else None
    ran = []
    hw.edit_tools = SimpleNamespace(run=lambda name, a: ran.append(name) or "넣었다")
    a = {"action": "insert_text", "params": {"field": II221, "text": "가) 글"}}
    with pytest.raises(doc_agent.Hold) as e:
        hw.edit_tools.run("hwp_live", a)
    assert "자리 확인" in str(e.value) and not ran
