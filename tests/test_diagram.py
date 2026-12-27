"""개념도 문법·그리기·작업본 넣기·고쳐 그리기(app/diagram, hwp_diagram)."""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pytest

from zzaimy.app import diagram as dg

PDCA = """제목: 추진전략 | 전담 인력체계를 조기에 안착
열: 운영주체별 역할
- 총괄 의사결정 | 사업단, 인사위원회
- 프로그램 운영 | 참여 학과
순환: PDCA 기반 운영
· 분야별 교원 확보
- P 계획 | 필요 인력 산정
- D 운영 | 위촉·배치
- C 점검 | 활동 실적 점검
- A 환류 | 재배치
아래: 정기 점검으로 지속성 확보
열: 성과 관리
- 운영 성과 | 인력체계 완비
- 진로 성과 | 기업 연계 지도"""


def _sections(data: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(data))
    return "".join(z.read(n).decode() for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n))


# ── 문법 ──
def test_parse_layouts():
    sp = dg.parse(PDCA)
    assert sp["title"] == {"head": "추진전략", "text": "전담 인력체계를 조기에 안착"}
    assert [s["kind"] for s in sp["sections"]] == ["column", "cycle", "column"]
    cyc = sp["sections"][1]
    assert cyc["points"] == ["분야별 교원 확보"] and len(cyc["items"]) == 4
    assert cyc["note"] == "정기 점검으로 지속성 확보" and sp["footer"] == ""      # 묶음 사이 「아래」 는 그 묶음 밑줄
    assert dg._step_parts(cyc["items"][0], 0) == ("P", "계획", "필요 인력 산정")
    rm = dg.parse("단계: 로드맵\n- 1단계(2026) | 기반 구축\n- 2단계 | 운영 고도화 | 2027 | 현장실습 확대\n  · 협약 10곳")
    a, b = rm["sections"][0]["items"]
    assert dg._stage_parts(a) == ("1단계", "2026", "기반 구축")
    assert dg._stage_parts(b) == ("2단계 운영 고도화", "2027", "현장실습 확대") and b["points"] == ["협약 10곳"]
    tr = dg.parse("위계: 조직\n- 총장\n  - 사업단\n    - 운영팀\n    - 성과팀\n  - 자문위원회")
    roots = dg._tree(tr["sections"][0]["items"])
    assert roots[0]["label"] == "총장" and [c["label"] for c in roots[0]["children"]] == ["사업단", "자문위원회"]
    assert [c["label"] for c in roots[0]["children"][0]["children"]] == ["운영팀", "성과팀"]


def test_parse_is_lenient_and_falls_back():
    messy = ("**[추진전략]** 지역 산업 맞춤 인재 양성\n## 열\n* 교육 혁신\n* 산학 협력\n순환\n1) Plan(계획) - 수요 조사\n"
             "2) Do(실행) - 과정 운영\n흐름:\n수요 조사 → 과정 설계 → 운영\n색: 밝게, 파랑\n글자: 작게")
    sp = dg.parse(messy)
    assert sp["title"] == {"head": "추진전략", "text": "지역 산업 맞춤 인재 양성"}
    assert [s["kind"] for s in sp["sections"]] == ["column", "cycle", "flow"]
    assert [i["parts"][0] for i in sp["sections"][0]["items"]] == ["교육 혁신", "산학 협력"]     # 머리표만 쓴 열은 그 줄들이 상자
    assert dg._step_parts(sp["sections"][1]["items"][0], 0) == ("P", "계획", "수요 조사")
    assert sp["sections"][2]["rows"] == [["수요 조사", "과정 설계", "운영"]]
    assert sp["size"] < 1 and "밝게" in sp["color"] and dg.theme(sp["color"])["main"] != dg.theme([])["main"]
    # 갈래 줄이 없는 옛 꼴은 None — 표 칸 도식으로
    assert dg.parse("총장\n사업단 → 운영위원회 → 성과관리센터") is None
    assert dg.parse("") is None and dg.parse("색: 밝게") is None
    # 「체계 구축」 같은 글 줄은 갈래 낱말로 읽지 않는다(콜론이 없으면)
    sp2 = dg.parse("열: 과제\n체계 구축 | 규정 정비\n조직 정비")
    assert [s["kind"] for s in sp2["sections"]] == ["column"] and len(sp2["sections"][0]["items"]) == 2


# ── 그리기 ──
@pytest.mark.parametrize("text", [PDCA, "단계: 로드맵\n- 1단계 | 2026 | 기반\n- 2단계 | 2027 | 확산",
                                  "위계: 조직\n- 총장\n  - 사업단\n    - 운영팀\n    - 성과팀",
                                  "순환: 다섯 단계\n- 진단\n- 설계\n- 실행\n- 점검\n- 개선\n열: 효과\n- 학생 | 진로 확립"])
def test_render_png_with_spec_inside(text):
    from PIL import Image
    png = dg.render(text)
    im = Image.open(io.BytesIO(png))
    assert im.format == "PNG" and im.size[0] == dg.W and 150 < im.size[1] < 3000
    colors = im.convert("RGB").getcolors(1 << 20)
    assert len(colors) > 50                                         # 빈 그림이 아니다(글자 가장자리·색 칸)
    assert dg.spec_of_png(png) == text                              # 원문이 그림 안에
    with pytest.raises(ValueError):
        dg.render("총장 → 사업단")


def test_long_text_wraps_inside_box():
    from PIL import Image, ImageDraw
    pen = dg._Pen(ImageDraw.Draw(Image.new("RGB", (8, 8))), 1.0, dg.theme([]))
    lines = pen.wrap("아주 긴 설명 글이 상자 폭을 넘으면 낱말 경계에서 줄을 나누어 상자 안에 들어가야 한다", pen.f(25), 300)
    assert len(lines) > 1 and all(pen.d.textlength(x, font=pen.f(25)) <= 300 for x in lines)
    long_ = "열: 역할\n- " + "가나다라마바사" * 12 + " | " + "설명 " * 40
    assert Image.open(io.BytesIO(dg.render(long_))).size[1] > Image.open(io.BytesIO(dg.render("열: 역할\n- 짧음"))).size[1]


# ── 작업본 ──
def _form():
    from zzaimy.app import webhwp_templates as t
    from zzaimy.app import webhwp_write as ww
    data = t.build(t.GRANT["budget_change"])
    name = next(f["name"] for f in ww.fields(data) if f["kind"] == "절")
    return data, name


def test_write_section_draws_rich_diagram_as_picture_and_keeps_old_table_form():
    from zzaimy.app import webhwp_write as ww
    data, name = _form()
    body = "1) 추진 체계\n```도식\n" + PDCA + "\n```\n2) 운영 방식\n```도식\n총장\n사업단 → 운영위원회\n```"
    items = ww.parse_body(body)
    assert [k for k, _ in items] == ["text", "diagram", "text", "diagram"]
    out, put = ww.write_section(data, name, items, {})
    x = _sections(out)
    assert "⟦도식" not in x and x.count("<hp:pic ") == _sections(data).count("<hp:pic ") + 1
    assert "운영위원회" in x and "→" in x                            # 옛 꼴은 그대로 표 칸 도식
    z = zipfile.ZipFile(io.BytesIO(out))
    assert any(n.startswith("BinData/") and n.endswith(".png") for n in z.namelist())
    assert 'media-type="image/png"' in z.read(next(n for n in z.namelist() if n.endswith("content.hpf"))).decode()
    ds = dg.find(out)
    assert len(ds) == 1 and ds[0]["spec"] == PDCA and ds[0]["title"].startswith("추진전략")
    pic = re.search(r"<hp:pic\b.*?</hp:pic>", x, re.S).group(0)
    w = int(re.search(r'<hp:curSz width="(\d+)"', pic).group(1))
    assert 30000 < w < 60000                                         # 본문 폭에 맞춤
    again, _ = ww.write_section(out, name, ww.parse_body("1) 새 본문"), {name: put})
    assert dg.find(again) == [] and "운영위원회" not in _sections(again)    # 다시 쓰면 도식 그림도 지워진다


def test_replace_redraws_in_same_place():
    from zzaimy.app import webhwp_write as ww
    data, name = _form()
    out, _ = ww.write_section(data, name, ww.parse_body("1) 체계\n```도식\n" + PDCA + "\n```\n2) 끝"), {})
    before = _sections(out)
    pos = before.index("<hp:pic ")
    new_spec = PDCA.split("\n열: 성과 관리")[0] + "\n색: 밝게"
    out2, msg = dg.replace(out, 1, new_spec)
    after = _sections(out2)
    assert "도식1" in msg and after.index("<hp:pic ") == pos and after.count("<hp:pic ") == before.count("<hp:pic ")
    d2 = dg.find(out2)[0]
    assert d2["spec"] == new_spec and "성과 관리" not in d2["spec"]
    assert d2["png"] != dg.find(out)[0]["png"]
    with pytest.raises(ValueError):
        dg.replace(out, 3, new_spec)
    # 기안기가 그림을 다시 압축해 글 조각을 잃어도 장부(픽셀 지문)로 찾는다
    from PIL import Image
    buf = io.BytesIO()
    Image.open(io.BytesIO(d2["png"])).save(buf, "PNG")
    stripped = buf.getvalue()
    assert dg.spec_of_png(stripped) is None
    z = zipfile.ZipFile(io.BytesIO(out2))
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as zo:
        for i in z.infolist():
            zo.writestr(i, stripped if i.filename == d2["href"] else z.read(i.filename))
    assert dg.find(b.getvalue()) == []
    assert dg.find(b.getvalue(), {dg.pixel_key(d2["png"]): new_spec})[0]["spec"] == new_spec


# ── 도구 시나리오: 내용·느낌만 준 요청 → 초안 → 「오른쪽 칸 빼 줘」·「단계를 4개로」·「밝게」 ──
def test_hwp_diagram_tool_scenario(tmp_path, monkeypatch):
    from test_webhwp_edit_ops import _setup
    from zzaimy.app import webhwp, webhwp_agent as wa, webhwp_edit_ops as eo, webhwp_templates as wt
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 57, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "도식 시험"})
    fid = hw.fid()
    # 요청: 「추진체계 그림 — 사업단·교수학습센터·학과 역할, PDCA 로 돌아가는 느낌」 → 27B 가 짠 도식 글
    out = et.run("hwp_diagram", {})
    assert "도식 그림이 없다" in out and "순환:" in out                     # 문법 안내를 돌려준다
    assert "넣지 않았다" in et.run("hwp_diagram", {"spec": "사업단 → 학과"}) or "바꾸지 않았다" in et.run("hwp_diagram", {"spec": "사업단 → 학과"})
    draft = ("제목: 추진체계 | 역할 분담과 PDCA 환류로 운영\n열: 역할\n- 사업단 | 총괄·예산\n- 교수학습센터 | 교수법 지원\n- 학과 | 프로그램 운영\n"
             "순환: PDCA 운영\n- P 계획 | 연간 계획\n- D 실행 | 프로그램 운영\n- C 점검 | 성과 점검\n- A 환류 | 개선\n열: 성과\n- 교육 성과 | 만족도 향상")
    out = et.run("hwp_diagram", {"spec": draft, "at": {"field": "1. 변경 사유", "where": "end"}})
    assert out.startswith("도식1을 넣었다"), out
    data1 = Path(webhwp.get(db, fid)["path"]).read_bytes()
    x1 = _sections(data1)
    pos1 = x1.index("<hp:pic ")
    # 「오른쪽 칸 빼 줘」 — 지금 글을 읽고 고친 글로 같은 자리에
    cur = et.run("hwp_diagram", {"which": 1})
    assert "열: 성과" in cur and "도식1 지금 글" in cur
    spec = cur.split("\n", 1)[1].split("\n\n")[0]
    fixed = spec.split("\n열: 성과")[0] + "\n색: 밝게\n글자: 작게"
    out = et.run("hwp_diagram", {"which": 1, "spec": fixed})
    assert out.startswith("도식1을 다시 그렸다"), out
    data2 = Path(webhwp.get(db, fid)["path"]).read_bytes()
    x2 = _sections(data2)
    assert x2.index("<hp:pic ") == pos1 and x2.count("<hp:pic ") == x1.count("<hp:pic ")
    d = dg.find(data2)
    assert len(d) == 1 and "열: 성과" not in d[0]["spec"] and "색: 밝게" in d[0]["spec"]
    # 「단계를 3개로」 — 이름으로도 짚는다
    three = re.sub(r"- C 점검 \| 성과 점검\n", "", fixed)
    assert et.run("hwp_diagram", {"which": "추진체계", "spec": three}).startswith("도식1을 다시 그렸다")
    sp = dg.parse(dg.find(Path(webhwp.get(db, fid)["path"]).read_bytes())[0]["spec"])
    assert len(next(s for s in sp["sections"] if s["kind"] == "cycle")["items"]) == 3
    assert (webhwp.meta(db, fid) or {}).get("diagram_specs")          # 옆 장부에도
    assert "도식 1개" in et.run("hwp_diagram", {})
    assert "hwp_diagram" in eo.LABELS


def test_bar_line_charts_and_keywordless_diagrams_render():
    """막대·선 차트와 갈래 낱말 없이 쓴 도식도 그림이 된다(12-12 v4 회차 12: 차트 계획이 글 상자로, 메인 도식 13개 중 8개가 표로 남음)."""
    from zzaimy.app import diagram as D
    spec = D.parse("제목: 정원 추이\n막대: 입학정원(명)\n- 연도 | 입학정원 | 특성화\n- '26 | 2,161 | 577\n- '27 | 2,140 | 600\n선: 비율(%)\n- '26 | 26.7\n- '27 | 28.0")
    assert [s["kind"] for s in spec["sections"]] == ["bar", "line"]
    assert D.render("제목: 정원 추이\n막대: 입학정원(명)\n- '26 | 2,161\n- '27 | 2,140")[:4] == b"\x89PNG"
    inf = D.parse("VISION2030 전략\n가 | 나\n가 → 과제 1\n나 → 과제 2")
    assert inf and inf["title"]["head"] == "VISION2030 전략" and inf["sections"][-1]["kind"] == "flow" and inf["sections"][-1]["map"]
    assert all(s["kind"] != "column" for s in inf["sections"])                 # 화살표 앞쪽을 늘어놓은 줄은 되풀이라 뺀다
    assert D.parse("- 열: 역할\n- 총괄 | 사업단\n- 운영 | 운영팀")["sections"][0]["kind"] == "column"   # 「- 열:」 도 갈래 줄
    assert D.parse("그냥 문장 한 줄") is None


def test_down_arrow_chain_becomes_grouped_columns_and_wrapped_flow():
    """「↓」 로만 이은 세로 사슬 — 「대내 채널: …」 묶음은 열, 절차 묶음은 접은 흐름, 묶음 없으면 다섯 상자씩 접은 흐름.
    옛 화살표 칸 표로 상자 15개가 두 쪽을 차지했다(12-22 v4 시각 비교)."""
    from zzaimy.app import diagram as dg
    src = ("의견수렴 체계 및 결정 절차: 채널과 결정 흐름\n↓\n- 대내 채널: 구성원 의견수렴\n↓\n- 전체교수회\n↓\n- 대외 채널: 산업체 의견수렴\n↓\n"
           "- 코어기업 설문\n↓\n- 결정 절차: 5단계\n↓\n- 정원조정위원회 심의\n↓\n- 법인 이사회 의결\n↓\n- 학칙 심의\n↓\n- 공개\n↓\n- 환류\n↓\n- 회의록 공개")
    sp = dg.parse(src)
    kinds = [(s["kind"], s["title"]) for s in sp["sections"]]
    assert sp["title"]["head"] == "의견수렴 체계 및 결정 절차"
    assert kinds == [("column", "대내 채널"), ("column", "대외 채널"), ("flow", "결정 절차")]
    flow = sp["sections"][2]
    assert flow["wrap"] and [len(r) for r in flow["rows"]] == [5, 1] and "5단계" not in str(flow["rows"])
    plain = dg.parse("업무 흐름\n↓\n신청\n↓\n접수\n↓\n심사\n↓\n선정\n↓\n협약\n↓\n집행\n↓\n정산")
    assert [len(r) for r in plain["sections"][0]["rows"]] == [5, 2]
    assert dg.render(plain)[:4] == b"\x89PNG"


def test_step_rows_with_pipe_label_and_arrows_become_step_flow():
    """「STEP 1 | 이름 | 가 → 나」 줄들은 단계 상자 + 흐름 상자 그림 — 옛 화살표 칸 표로 남아 단계 이름이 세로로 접혔다(12-22 v4)."""
    from zzaimy.app import diagram as dg
    sp = dg.parse("운영 단계\n↓\n- STEP 1 | 설계 | JD 분석 → 모듈 설계 → 모델 개발\n↓\n- STEP 2 | 운영 | 편성 → 이수체계\n↓\n- STEP 3 | 환류 | 재구성 → 정착")
    sec = sp["sections"][0]
    assert sp["title"]["head"] == "운영 단계" and sec["lead"]
    assert sec["rows"][0] == ["STEP 1 · 설계", "JD 분석", "모듈 설계", "모델 개발"] and sec["rows"][1] == ["STEP 2 · 운영", "편성", "이수체계"]
    assert dg.render(sp)[:4] == b"\x89PNG"


def test_template_only_steps_uses_template_and_title_line():
    """「틀: 단계」 만 적고 갈래 줄이 없는 도식 — 틀 그림(단계)으로, 기호 없는 머리 줄은 제목 띠, 「가 → 나」 는 할 일 나열.
    틀 줄을 갈래로 세지 않아 「틀: 단계」 가 제목으로 찍히거나 옛 표로 남았다(12-22 v4)."""
    from zzaimy.app import diagram as dg, diagram_svg as ds
    src = "틀: 단계\n연계 구조 | P1 → P2\n↓\n- STEP 1 | 설계 | JD 분석 → 모듈 설계\n↓\n- STEP 2 | 운영 | 공동개설·수강 → 이수체계"
    sp = dg.parse(src)
    assert sp["template"] == "단계" and sp["title"]["head"] == "연계 구조"
    sp2 = dg.parse("틀: 단계\n제목: 정착 전략\n- STEP 1 | 구축 | 위원회 구성\n- STEP 2 | 정례화 | 교육 운영")   # 제목 줄이 있어도 단계가 버려지지 않는다
    assert sp2["template"] == "단계" and sp2["title"]["head"] == "정착 전략" and len(sp2["sections"][0]["items"]) == 2
    assert [s["kind"] for s in sp["sections"]] == ["roadmap"] and len(sp["sections"][0]["items"]) == 2
    assert ds._todo_split("공동개설·수강 · 이수체계") == ["공동개설·수강", "이수체계"]
    assert ds._todo_split("자율성과지표(코어·파트너기업 성과율, MD 지수) 달성") == ["자율성과지표(코어·파트너기업 성과율, MD 지수) 달성"]
    assert ds._todo_split("교과 설계, 현장 실습") == ["교과 설계", "현장 실습"]
    assert ds._todo_split("분과위원회 구성·운영 착수") == ["분과위원회 구성·운영 착수"]
    plain = dg.parse("틀: 단계\n첫 줄\n↓\n둘째 → 셋째")      # 단계 항목이 없으면 틀 줄을 뺀 추론 — 「틀: 단계」 가 제목이 되지 않는다
    assert not plain or (plain.get("title") or {}).get("head") != "틀: 단계"


def test_peer_chain_becomes_layers():
    """「총장 ↓ 위원회 · 사업단 ↓ …」 — 띄어 쓴 「 · 」 로 나란한 줄은 같은 층, 이름은 하나도 버리지 않는다(12-22 v4 표28)."""
    from zzaimy.app import diagram as dg
    sp = dg.parse("총장\n↓\n위원회 · 사업단 · 기획처\n↓\n가처 · 나처 · 다처 · 라처 · 마처 · 바처 · 사처\n↓\n참여학과")
    sec = sp["sections"][0]
    assert sec["layers"] and sec["rows"][0] == ["총장"] and len(sec["rows"][2]) == 7 and sp["title"] is None
    assert dg.render(sp)[:4] == b"\x89PNG"


def test_titled_bar_chart_renders_and_keeps_source():
    """제목 + 막대 도식이 원문 되살리기(_unparse)에서 KeyError 로 죽어 도식 글이 본문에 남았다(12-23 v4 재회차 요청 16)."""
    src = "제목: 연도별 정원 감축 | 추진 차트\n막대: 연도별 입학정원\n- '26년 | 2,161 | 26.7\n- '27년 | 2,140 | 28.4"
    png = dg.render(dg.parse(src))
    assert png.startswith(b"\x89PNG")
    sp = dg.parse(src)
    assert "막대:" in dg._unparse(sp)


def test_unfenced_diagram_label_title_keeps_only_gist():
    from zzaimy.app import webhwp_agent as wa
    t = "도식: 연도별 정원 감축 차트\n막대: 입학정원\n- '26년 | 2,161\n- '27년 | 2,140"
    out = wa.tidy_lines(t)
    assert "제목: 연도별 정원 감축 차트" in out and "제목: 도식" not in out


def test_diagram_fail_notes_stay_in_own_context():
    """못 그린 도식 알림은 실행 맥락마다 따로 — 다른 사용자의 쓰기 결과에 섞이지 않는다."""
    import threading
    from zzaimy.app import webhwp_style as ws
    ws._DIAGRAM_FAILS.set(("남의 도식 — 오류",))
    seen = []
    th = threading.Thread(target=lambda: seen.append(ws.diagram_fails()))
    th.start(); th.join()
    assert seen == [()] and ws.diagram_fails() == ("남의 도식 — 오류",)
    ws.diagram_fails_reset()
    assert ws.diagram_fails() == ()


def test_column_lines_with_pipe_and_no_items_become_columns_and_fence():
    """「열: S(반도체) | 코어기업…」 갈래 줄만 넷 — 빈 묶음으로 버려지고 울타리도 안 쳐져 글로 남았다(12-23 v4 재회차 2.1 트랙 도식)."""
    from zzaimy.app import webhwp_agent as wa
    src = ("제목: 채용직결 교육모델\n열: S(반도체) | 코어 A·B\n열: R(AI제조로봇) | 코어 C\n"
           "열: M(미래모빌리티) | 코어 D\n열: D(산업AI) | 코어 E")
    sp = dg.parse(src)
    assert [s["title"] for s in sp["sections"]] == ["S(반도체)", "R(AI제조로봇)", "M(미래모빌리티)", "D(산업AI)"]
    assert sp["sections"][0]["items"][0]["parts"] == ["코어 A·B"]
    out = wa.tidy_lines("나) 트랙 구성\n" + src + "\n다) 다음 줄")
    assert "```도식\n제목: 채용직결 교육모델\n열: S(반도체)" in out and out.rstrip().endswith("다) 다음 줄")


def test_bar_series_ten_times_smaller_draws_as_line_not_flat_bar():
    """입학정원(2,161)과 비율(26.7)을 한 눈금 막대로 그려 비율이 바닥에 눌렸다(12-23 v4 재회차) — 작은 계열은 꺾은선.
    꺾은선 계열 색은 그림에 있고, 그 값 높이의 막대(바닥에 붙은 납작한 상자)는 없어야 한다."""
    from io import BytesIO
    from PIL import Image
    src = ("막대: 정원과 비율\n- 구분 | 정원 | 비율\n- '26 | 2,161 | 26.7\n- '27 | 2,140 | 28.4\n- '28 | 2,070 | 30.3")
    im = Image.open(BytesIO(dg.render(src))).convert("RGB")
    w, h = im.size
    accent = (230, 140, 60)
    near = lambda c: sum(abs(a - b) for a, b in zip(c, accent)) < 40
    rows = [y for y in range(h) for x in range(0, w, 3) if near(im.getpixel((x, y)))]
    assert rows, "비율 계열이 안 그려졌다"
    ys = sorted(set(rows))
    assert ys[len(ys) // 2] < h * 0.6, "비율 계열이 바닥 막대로 눌렸다"
    assert not [y for y in ys if y > h * 0.7], "바닥 쪽에 비율 막대가 남았다"


def test_column_single_arrow_line_splits_into_boxes():
    """「열:」 아래 한 줄을 「→」 로 이어 쓰면 화살표마다 상자(12-23 v4 재회차 요청 38). 화살표 없는 한 줄은 상자 하나 그대로."""
    from zzaimy.app import diagram as d
    sp = d.parse("제목: 영역별 예산 투자 비중\n열:\n정원 감축 1.04% → 교육혁신 64.36% → 진로·취업 9.44% → 운영·관리 25.16%")
    items = sp["sections"][0]["items"]
    assert len(items) == 4 and items[1]["parts"][0].startswith("교육혁신")
    one = d.parse("열:\n정원 감축 1.04%\n교육혁신 64.36%")
    assert len(one["sections"][0]["items"]) == 2


def test_donut_section_draws_composition_with_legend():
    """「도넛: 제목」 + 「- 이름 | 값」 은 구성 비율 도넛으로 그린다(12-26 정답 도식 비교: 학과 수·입학정원 구성)."""
    from zzaimy.app import diagram as dg
    spec = "도넛: 입학정원 구성\n- 공학·ICT 계열 | 917명\n- 보건·의료 계열 | 383명\n- 인문·사회·서비스 계열 | 680명"
    sp = dg.parse(spec)
    assert sp and sp["sections"][0]["kind"] == "donut" and len(sp["sections"][0]["items"]) == 3
    assert "도넛" in dg.describe(sp)
    png = dg.render(spec)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 5000
    assert "도넛" in dg.GUIDE


def test_stat_section_draws_big_number_cards():
    """「숫자:」 + 「- 이름 | 큰 수치 | 설명」 은 숫자 강조 카드로 그린다(12-26 정답 도식 비교: 입시·교육·취업 목표 카드)."""
    from zzaimy.app import diagram as dg
    spec = "숫자: 2030 목표\n- 입시 | 100% | 신입생 충원율\n- 교육 | 627명 | MD 이수\n- 취업 | 90% | 자체 취업률"
    sp = dg.parse(spec)
    assert sp and sp["sections"][0]["kind"] == "stat" and len(sp["sections"][0]["items"]) == 3
    png = dg.render(spec)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 3000
    assert "숫자:" in dg.GUIDE


def test_three_part_item_uses_label_and_name_as_title():
    """「- 세부프로그램① | 이름 | 설명」 은 머리표+이름이 제목, 나머지가 설명(12-25 v4 1225 요청 20: 이름과 설명이 한 문장처럼 붙음)."""
    from zzaimy.app import diagram as dg, diagram_svg as ds
    it = {"parts": ["세부프로그램①", "I²TDA 교육모델 개발·운영", "트랙·직무모듈 전환"], "points": []}
    assert dg._desc(it) == ("세부프로그램① I²TDA 교육모델 개발·운영", "트랙·직무모듈 전환")
    assert ds._desc(it)[0] == "세부프로그램① I²TDA 교육모델 개발·운영"
    long_head = {"parts": ["코어기업 JD 기반 직무모듈화", "설명 하나", "설명 둘"], "points": []}
    assert dg._desc(long_head) == ("코어기업 JD 기반 직무모듈화", "설명 하나 · 설명 둘")


def test_beforeafter_rows_and_multi_name_columns_are_normalized():
    """「틀: 전후」 + 「- 항목 | 현재 | 바뀐 모습」 은 AS-IS·TO-BE 열 둘로, 「열: 이름1 | 이름2」 + 상자 둘(「A → B → C」)은
    열 둘에 단계마다 상자로(12-25 v4 1225 요청 21 도식 비교)."""
    from zzaimy.app import diagram as dg
    sp = dg.parse("틀: 전후\n- 산학협력 | 학과별 개별 연계 | 거버넌스 상시 운영\n- 직무교육 | 분절적 운영 | 기업연계 PBL")
    cols = [s for s in sp["sections"] if s["kind"] == "column"]
    assert [c["title"] for c in cols] == ["AS-IS", "TO-BE"]
    assert cols[0]["items"][0]["parts"] == ["산학협력", "학과별 개별 연계"]
    assert cols[1]["items"][1]["parts"] == ["직무교육", "기업연계 PBL"]
    sp = dg.parse("제목: 추진전략\n열: 프로그램 1(거버넌스) | 프로그램 2(교육)\n- 프로그램 1 | 분과위 운영 → PBL → 평가\n- 프로그램 2 | 설계 → 운영")
    cols = [s for s in sp["sections"] if s["kind"] == "column"]
    assert [c["title"] for c in cols] == ["프로그램 1(거버넌스)", "프로그램 2(교육)"]
    assert [i["parts"][0] for i in cols[0]["items"]] == ["분과위 운영", "PBL", "평가"]
    # 머리표가 번호가 아니면 이름과 붙이지 않는다
    assert dg._desc({"parts": ["직무교육", "가", "나"], "points": []}) == ("직무교육", "가 · 나")


def test_orphan_items_under_title_and_labeled_flow_rows_are_kept():
    """「제목:」 아래 갈래 줄 없는 항목들은 열로(첫 줄만 요지가 되고 나머지 버림), 「- 이름 | A → B」 흐름 줄은 이름을 왼쪽 머리로
    (12-26 v4 1225 요청 23)."""
    from zzaimy.app import diagram as dg
    sp = dg.parse("틀: 추진전략\n제목: 모집 추진전략\n- 1차년도 | 기반 구축\n- 2차년도 | 정례화\n- 3차년도 | 고도화\n열: 개편 연계\n- 1차 | 개발")
    cols = [s for s in sp["sections"] if s["kind"] == "column"]
    assert [len(c["items"]) for c in cols] == [3, 1] and sp["title"]["text"] == ""
    sp = dg.parse("제목: 추진전략\n- 모집 전략 | 캠프 → 고교 → 등록\n- 지속 전략 | 진단 → 보완")
    fl = sp["sections"][0]
    assert fl["kind"] == "flow" and fl.get("lead") and fl["rows"][0] == ["모집 전략", "캠프", "고교", "등록"]
    # 제목 다음 맨 글 줄은 여전히 요지
    assert dg.parse("제목: 추진전략\n요지 한 줄\n열: 가\n- 나")["title"]["text"] == "요지 한 줄"


def test_matrix_section_keeps_empty_cells_and_draws():
    """「매핑:」 은 머리 줄 + 행 줄의 대응표 — 빈 칸을 버리면 뒤 ●·○ 가 앞 열로 밀린다(12-26 v4 1225 요청 20 트랙·기업 매핑 계획)."""
    from zzaimy.app import diagram as dg
    sp = dg.parse("매핑: 트랙별 기업\n- 트랙 | 기업A | 기업B | 기업C\n- S 반도체 | ● |  | ○\n- R 로봇 |  | ● |")
    sec = sp["sections"][0]
    assert sec["kind"] == "matrix"
    assert sec["items"][1]["parts"] == ["S 반도체", "●", "", "○"]
    assert sec["items"][2]["parts"] == ["R 로봇", "", "●", ""]
    png = dg.render("매핑: 트랙별 기업\n- 트랙 | 기업A | 기업B | 기업C\n- S 반도체 | ● |  | ○\n- R 로봇 |  | ● |")
    assert png[:4] == b"\x89PNG"
    assert "매핑:" in dg.GUIDE


def test_nested_items_under_title_become_one_column_per_top_item():
    """「- 프로그램 1 | 이름」 아래 들여 쓴 「  - 추진방향 | …」 은 위 항목마다 열, 화살표 줄도 「|」 머리를 살린다
    (12-26 v4 1225 요청 26: 열 개 상자가 한 격자로 뒤섞임)."""
    from zzaimy.app import diagram as dg
    sp = dg.parse("제목: 추진전략\n- 프로그램 1 | 공간 혁신\n  - 추진방향 | 특화공간 구축\n  - 5개년 목표 | 1차 → 2차 → 3차\n"
                  "- 프로그램 2 | 기자재 확충\n  - 추진방향 | 계측 기자재\n  - 기대성과 | 17건")
    cols = [s for s in sp["sections"] if s["kind"] == "column"]
    assert [c["title"] for c in cols] == ["프로그램 1 공간 혁신", "프로그램 2 기자재 확충"]
    assert cols[0]["items"][1]["parts"] == ["5개년 목표", "1차 → 2차 → 3차"]
    assert [i["parts"][0] for i in cols[1]["items"]] == ["추진방향", "기대성과"]


def test_line_chart_with_far_apart_scales_is_split():
    """선 차트 계열 크기가 여덟 배 넘게 다르면 크기 무리마다 나눈다(12-26 v4 1225 요청 27: 480 과 4 가 한 눈금)."""
    from zzaimy.app import diagram as dg
    sp = dg.parse("선: 목표 추이\n- 구분 | 이용학생 | 특강 | 상담 | 비교과\n- 1차 | 0 | 4 | 0 | 7\n- 2차 | 100 | 8 | 120 | 17\n- 3차 | 200 | 12 | 240 | 25")
    lines = [s for s in sp["sections"] if s["kind"] == "line"]
    assert len(lines) == 2
    assert lines[0]["items"][0]["parts"] == ["구분", "이용학생", "상담"]
    assert lines[1]["items"][0]["parts"] == ["구분", "특강", "비교과"]
    assert lines[1]["items"][2]["parts"] == ["2차", "8", "17"]
    # 비슷한 크기는 그대로 하나
    sp = dg.parse("선: 추이\n- 구분 | 가 | 나\n- 1차 | 10 | 20\n- 2차 | 30 | 40")
    assert len([s for s in sp["sections"] if s["kind"] == "line"]) == 1
    assert dg.render("선: 목표 추이\n- 구분 | 이용학생 | 특강\n- 1차 | 0 | 4\n- 2차 | 100 | 8\n- 3차 | 200 | 12")[:4] == b"\x89PNG"


def test_arrow_split_keeps_value_changes_and_pairs_columns():
    """숫자 사이·괄호 안 화살표는 값 변화라 상자를 나누지 않고, 「열: A | B」 아래 「x → y」 줄은 열마다 한 칸, 전후 틀의 쌍점 머리·덧말 줄
    (12-26 v4 1225 요청 29)."""
    from zzaimy.app import diagram as dg
    assert dg._arrow_split("수요조사 → DB 구축(15 → 50개사)") == ["수요조사", "DB 구축(15 → 50개사)"]
    assert dg._arrow_split("반영, 15→30개사 등록 → 운영") == ["반영, 15→30개사 등록", "운영"]
    sp = dg.parse("추진전략\n열: 프로그램1 | 프로그램2\n수요조사 → DB 구축\n정착 → 매칭데이\n확대 → 1차 코어 → 2차 파트너")
    cols = [s for s in sp["sections"] if s["kind"] == "column"]
    assert [c["title"] for c in cols] == ["프로그램1", "프로그램2"]
    assert cols[1]["items"][2]["parts"] == ["1차 코어 → 2차 파트너"]
    sp = dg.parse("틀: 전후\n- 산학협력: 미스매치 | 듀얼패스웨이\n- 직무교육: 분절 | 직무역량 강화\n- 전환동력: CDMP 매칭")
    cols = [s for s in sp["sections"] if s["kind"] == "column"]
    assert [c["title"] for c in cols] == ["AS-IS", "TO-BE"] and len(cols[0]["items"]) == 2
    assert "전환동력" in sp["footer"]


def test_labeled_arrow_lines_in_column_become_lead_flow():
    """「열:」 아래 「P1 이름: 가 → 나 → 다」 줄들은 이름을 왼쪽 머리로 둔 흐름 줄로(12-26 v4 1225 요청 30)."""
    from zzaimy.app import diagram as dg
    sp = dg.parse("열:\nP1 협력고교 연계: 체험캠프 → 상담 → 등록\nP2 기초역량: 진단 → 보완교육 → 튜터링")
    fl = sp["sections"][0]
    assert fl["kind"] == "flow" and fl.get("lead")
    assert fl["rows"][0] == ["P1 협력고교 연계", "체험캠프", "상담", "등록"]


def test_bare_name_line_inside_section_starts_new_column():
    """순환 단계 뒤 「주체:」 같은 이름만 쓴 줄은 새 열 묶음 제목(12-26 v4 1225 요청 36: 8단계 순환이 됨)."""
    from zzaimy.app import diagram as dg
    sp = dg.parse("순환:\n계획: 수립\n집행: 관리\n점검: 성과\n환류: 개선\n주체:\n사업단: 총괄\n위원회: 의결")
    assert dg.describe(sp) == "순환 4개 + 열「주체」 2개"


def test_numbered_share_lines_under_title_become_donut():
    """제목 아래 머리표 없이 「① 이름 | 값」 으로 쓴 비중 줄은 도넛으로(12-26 v4 1225 요청 38: 제목 띠만 남음)."""
    from zzaimy.app import diagram as dg
    sp = dg.parse("틀: 추진전략\n제목: 영역별 예산 비중\n① 구조개편 | 104백만원(1.04%) — 기반\n② 교육혁신 | 6,436백만원(64.36%)\n③ 진로취업 | 944백만원(9.44%)")
    assert dg.describe(sp) == "제목 띠 「영역별 예산 비중」 + 도넛 3개"
    assert dg.render("제목: 영역별 예산 비중\n① 구조개편 | 104백만원(1.04%) — 기반\n② 교육혁신 | 6,436백만원\n③ 진로 | 944백만원")[:4] == b"\x89PNG"


def test_long_single_line_flow_wraps_without_losing_boxes():
    """상자 일곱인 한 줄 흐름은 잘리지 않고 고르게 접힌다(12-26 v4 1225 요청 39: 「사후 환류」 가 사라짐)."""
    from zzaimy.app import diagram as dg
    t = "중복 투자 방지 7단계 절차\n계획 대조 → 적격성 검토 → 역할 확정 → 예산 심의 → 집행 분리 → 증빙 검증 → 사후 환류"
    sp = dg.parse(dg.chain_spec(t))
    rows = sp["sections"][0]["rows"]
    assert [len(r) for r in rows] == [4, 3] and rows[-1][-1] == "사후 환류"


def test_pipe_table_in_column_becomes_bar_chart_without_total():
    """열 안 「|」 표(머리 + 수치 줄)는 막대 — 상자에 「+127,000 · +15,000」 이 붙어 보였다(12-26 v4 1226 요청 8)."""
    sp = dg.parse("인력 수급\n\n열:\n- 구분 | 반도체 | 피지컬AI | AI데이터센터 | 합계\n- 전국 수요(명) | +127,000 | +15,000 | +31,600 | 173,600\n"
                  "- 본교 공급(’27, 명) | 184 | - | - | 607\n- 주 | 본교 공급은 반도체 184")
    sec = sp["sections"][0]
    assert sec["kind"] == "bar" and sec.get("head")
    rows = [it["parts"] for it in sec["items"]]
    assert rows[0] == ["구분", "전국 수요(명)", "본교 공급(’27, 명)"]
    assert [r[0] for r in rows[1:]] == ["반도체", "피지컬AI", "AI데이터센터"]      # 합계 칸은 막대에서 뺀다
    assert "주: 본교 공급은 반도체 184" in sp["footer"]
    assert dg.render(sp)


def test_before_after_header_pair_splits_into_two_columns():
    """「틀: 전후」 첫 줄 머리 쌍 아래 「왼쪽 | 오른쪽」 — 열 둘로(12-26 v4 1226 요청 8: 수요·공급이 한 상자에 섞임)."""
    sp = dg.parse("틀: 전후\n- 국가 인력 수요 | 본교 공급('27)\n- 반도체 +127,000명 | 반도체 184명\n- 피지컬AI +15,000명 | 모빌리티 139명\n"
                  "- 합계 142,000명 | 로봇 189명\n- 합계 512명\n- 대경권 기업 고용 증가분 합계 6,983명(반도체 +3,300, 모빌리티 +1,383)")
    cols = [s for s in sp["sections"] if s["kind"] == "column"]
    assert [c["title"] for c in cols] == ["국가 인력 수요", "본교 공급('27)"]
    assert [it["parts"][0] for it in cols[1]["items"]][-1] == "합계 512명" and len(cols[0]["items"]) == 3
    assert "대경권" in sp["footer"]
    assert dg.render(sp)


def test_share_lines_with_two_values_become_side_by_side_donuts():
    """「학과 구성 차트」 아래 「- 계열: 10개 학과, 917명」 — 값 자리마다 도넛(12-26 v4 1226 요청 9). 맨 첫 줄은 뜻으로만 남긴다."""
    sp = dg.parse("학과 구성 차트\n열:\n- 공학계열: 10개 학과, 917명\n- 인문계열: 13개 학과, 680명\n- 보건계열: 4개 학과, 383명")
    assert sp.get("caption") == "학과 구성 차트"
    ks = [(s["kind"], s["title"]) for s in sp["sections"]]
    assert ks == [("donut", "학과 수"), ("donut", "인원(명)")]
    assert [it["parts"][1] for it in sp["sections"][1]["items"]] == ["917명", "680명", "383명"]
    assert dg.render(sp)
    # 구성 뜻이 없거나 단위가 섞이면 그대로 열
    assert dg.parse("열:\n- 가: 10개 학과, 917명\n- 나: 13개 학과, 680명\n- 다: 4개 학과, 383명")["sections"][0]["kind"] == "column"
    assert dg.parse("구성\n열:\n- 가: 10개, 917명\n- 나: 13명, 680개\n- 다: 4개, 383명")["sections"][0]["kind"] == "column"


def test_spaced_em_dash_splits_long_heads():
    """띄운 긴 줄표는 앞이 길어도 머리·밑글로 나눈다(12-26 v4 1226 요청 10 연혁 도식)."""
    assert dg._parts("2013~2025년 NCSI 13년 연속 1위 — 교육역량 신뢰도 입증") == ["2013~2025년 NCSI 13년 연속 1위", "교육역량 신뢰도 입증"]
    assert dg._parts("1968년 개교 — 산업인력 양성 시작") == ["1968년 개교", "산업인력 양성 시작"]
    assert len(dg._parts("매우 긴 머리 글이 마흔 자를 훌쩍 넘어서 이어지는 경우에는 나누지 않는다 — 덧말")) == 1


def test_level_lines_with_arrows_become_tree_not_flow():
    """「위계:」 아래 「→ 」 단계 줄 — 한 상자 단계는 위계, 여러 상자 단계 뒤는 열로(12-26 v4 1226 요청 12 추진체계)."""
    src = ("제목: 추진체계\n위계:\n추진위원회\n→ 사업단\n→ 기계계열 | 전자계열 | 자동차계열\n→ 목표: 협력기업 | 지자체")
    out = dg.chain_spec(src)
    assert out and "흐름" not in out
    assert "  - 사업단" in out and "    - 전자계열" in out
    assert "열: 목표" in out and "- 지자체" in out
    assert dg.parse(out)


def test_column_with_paired_header_splits_cells_into_columns():
    """「열: 대외 | 대내」 아래 「- a | b」 — 칸마다 열로 나눈다(12-26 v4 1226 요청 12 비전 체계)."""
    spec = dg.parse("열: 대외 여건 | 대내 역량\n- 수요 173,600명 | 연혁 58년\n- 고용증가 6,983명 | 공급 607명\n- 학령인구 감소 | 충원율 100%\n열: 비전\n- 메가프로젝트 시대를 잇다")
    titles = [s.get("title") for s in spec["sections"] if s["kind"] == "column"]
    assert titles[:2] == ["대외 여건", "대내 역량"]


def test_strategy_template_declines_more_than_two_columns():
    """열이 셋 넘으면 추진전략 틀이 앞 두 열만 그리고 나머지를 버렸다 — 보통 배치로 넘긴다."""
    from zzaimy.app import diagram_svg as ds
    spec = dg.parse("틀: 추진전략\n열: 가\n- a\n열: 나\n- b\n열: 다\n- c\n순환: 환류\n- P 계획\n- D 집행\n- C 점검\n- A 환류")
    assert ds._strategy(spec, ds._theme() if hasattr(ds, "_theme") else {}, 1600) is None


def test_fence_glued_kind_line_is_kept():
    """「```흐름:」「```단계: 제목」 — 울타리에 붙은 갈래 줄을 떼지 않는다(12-26 v4 1226 요청 13)."""
    assert dg.parse("```흐름:\nA → B → C\n```")
    sp = dg.parse("```단계: 수립 흐름\n- 1단계 | 여건 분석 | 대외\n- 2단계 | 의견수렴 | 3주체\n```")
    assert sp["sections"][0]["kind"] == "roadmap" and sp["sections"][0]["title"] == "수립 흐름"
    assert dg.parse("```도식\n열: a\n- x\n```")


def test_stage_period_cell_must_be_mostly_period():
    """「VISION2030 4대 전략방향 정렬」 은 시기 칸이 아니다(12-26 v4 1226 요청 13)."""
    assert dg._stage_parts({"parts": ["4단계", "발전계획 연계", "VISION2030 4대 전략방향 정렬"]})[:2] == ("4단계 발전계획 연계", "")
    assert dg._stage_parts({"parts": ["준비", "2026~2027", "내용"]})[1] == "2026~2027"
    assert dg._stage_parts({"parts": ["준비", "1차년도(2026)", "내용"]})[1] == "1차년도(2026)"


def test_column_with_trailing_numbered_label_run_splits_in_two():
    """앞 상자 넷 + 「전략 1:」「전략 2:」「전략 3:」 — 두 열로, 제목 「A × B」 가 열 제목(12-26 v4 1226 요청 13)."""
    sp = dg.parse("제목: 발전계획(4대 방향) × 특성화 사업(3대 전략) 연계 구조\n열: 기여\n- 가 혁신 | a\n- 나 혁신 | b\n- 다 협력 | c\n- 라 경영 | d\n"
                  "- 전략 1: 학사구조 | e\n- 전략 2: 교육모델 | f\n- 전략 3: 취업경로 | g")
    cols = [s for s in sp["sections"] if s["kind"] == "column"]
    assert [c["title"] for c in cols] == ["발전계획(4대 방향)", "특성화 사업(3대 전략)"]
    assert [len(c["items"]) for c in cols] == [4, 3]


def test_stage_headers_over_labeled_chains_become_stage_flows():
    """「1단계: … (기간)」 머리 아래 「갈래: 가 → 나」 줄 — 단계마다 흐름 묶음(옛 칸 표가 한 칸씩 밀림, 12-26 v4 1226 요청 14)."""
    sp = dg.parse("1단계: 기반 구축 (2026~2027)\n학사구조: TF 구성 → 규정 정비\n교육모델: 모듈 개발 → 시범 운영\n"
                  "2단계: 확산 (2028~2030)\n학사구조: 안정화 → 집중도 달성\n교육모델: 전면 확산 → 이수 627명")
    assert sp and [x["kind"] for x in sp["sections"]] == ["flow", "flow"]
    assert sp["sections"][0]["title"].startswith("1단계") and sp["sections"][0]["rows"][0] == ["학사구조", "TF 구성", "규정 정비"]
    assert sp["sections"][0]["tracks"]
    dg.render(sp)


def test_parent_child_arrow_lines_become_tree():
    """「총장 → 위원회 / 사업단」「사업단 → 학과 / 부서」 — 위계로(12-26 v4 1226 요청 14 전사 지원체계)."""
    out = dg.chain_spec("지원체계\n총장(이재용) → 위원회 / 사업단 / 기획처\n사업단 → 참여학과 6개(교원 42명) / 지원 부서\n참여학과 6개 → 기업 / 지자체")
    assert out and out.startswith("제목: 지원체계\n위계:")
    assert "    - 참여학과 6개(교원 42명)" in out and "      - 지자체" in out
    assert dg.chain_spec("가 → 나 → 다\n라 → 마") is None or "위계" not in dg.chain_spec("가 → 나 → 다\n라 → 마")


def test_inner_fence_starts_new_section_and_pipe_names_become_boxes():
    """도식 글 가운데 「```도식」 울타리 — 「도식」 상자·열마다 흩어진 흐름 상자가 되었다(12-26 v4 1226 요청 17)."""
    sp = dg.parse("제목: 추진 전략\n열: 정원 확대 | 비특성화 감축 | 표준절차 | 전담조직\n```도식\n위원회 → 이사회 → 학칙 개정\n```")
    kinds = [(s["kind"], len(s["items"]), len(s["rows"])) for s in sp["sections"]]
    assert kinds == [("column", 4, 0), ("flow", 0, 1)]
    assert sp["sections"][1]["rows"][0] == ["위원회", "이사회", "학칙 개정"]


def test_repeated_title_keyword_and_text_rows_in_chart():
    """「제목: 제목: …」 은 한 번, 차트의 글 줄(「'27 | 개편 5건 시행」)은 막대가 아니라 아랫글(12-26 v4 1226 요청 17)."""
    assert dg.parse("제목: 제목: 5단계 절차\n흐름:\nA → B")["title"]["head"] == "5단계 절차"
    sp = dg.parse("막대: 정원 추이\n- 연도 | 전체 | 특성화\n- '26 | 2,161 | 576\n- '27 | 2,140 | 607\n- '27 | 개편 5건 시행 |\n- '28 | 감축 70명 확정 |")
    bar = sp["sections"][0]
    assert [it["parts"][0] for it in bar["items"]] == ["연도", "'26", "'27"]
    assert "개편 5건 시행" in sp["footer"] and "감축 70명 확정" in sp["footer"]
    dg.render(sp)


def test_tree_glyphs_and_multi_block_spec_and_arrow_stage_lines():
    """나무 글자 위계·한 부름 두 도식·「→ 전환: …」 단계 줄(12-26 v4 1226 요청 19)."""
    sp = dg.parse("위계:\n의견수렴 체계\n├─ 교원 채널: 교수회\n├─ 직원 채널: 직원회\n│  └─ 하위: x\n└─ 심의: 위원회")
    deps = [it["depth"] for it in sp["sections"][0]["items"]]
    assert deps[0] < deps[1] == deps[2] < deps[3] and deps[4] == deps[1]
    parts = dg.split_specs("의견수렴 체계\n```도식\n위계:\n가\n├─ 나\n└─ 다\n```\n추진전략\n```\\도식\n단계:\nAS-IS: a\n→ 전환: b\n→ TO-BE: c\n```")
    assert len(parts) == 2 and parts[0].startswith("제목: 의견수렴 체계") and parts[1].startswith("제목: 추진전략")
    st = dg.parse(parts[1])["sections"][0]
    assert [it["parts"][0] for it in st["items"]] == ["AS-IS", "전환", "TO-BE"]
    assert dg.split_specs("단계:\n- a\n- b") == ["단계:\n- a\n- b"]


def test_org_indent_before_after_stage_rows_and_caption_line():
    """「틀: 조직」 들여쓰기는 위계, 줄 머리가 현재·전환·목표인 「틀: 전후」 는 단계, 괄호 속 화살표 맨 글 줄은 그림 뜻(12-26 v4 1226 요청 20)."""
    sp = dg.parse("틀: 조직\n제목: 추진체계\n- 사업단 | 총괄\n  - 학사운영처 | 주관\n    - 참여학과 | 전환\n    - 코어기업 | 검증")
    assert sp["sections"][0]["kind"] == "tree"
    sp = dg.parse("틀: 전후\n- 현재(As-Is): 기존 | 나열\n- 전환동력: 역산설계 | LXP\n- 목표(To-Be): 채용직결 | 12MD")
    sec = sp["sections"][0]
    assert sec["kind"] == "roadmap" and [it["parts"][0] for it in sec["items"]] == ["현재(As-Is)", "전환동력", "목표(To-Be)"]
    assert sec["items"][0]["parts"][1] == "기존 · 나열"
    sp = dg.parse("전환 구조 (As-Is → To-Be)\n제목: 역산설계\n- 영역: 교육모델 | As-Is: 기존 → To-Be: 채용")
    assert sp.get("caption") == "전환 구조 (As-Is → To-Be)" and all(x.get("items") for x in sp["sections"])


def test_pipe_title_head_desc_rows_split_in_order_and_dup_names_dropped():
    """「열: 프로그램 1 | 프로그램 2」 아래 머리·설명 줄 여섯은 차례로 셋씩, 다른 갈래 제목을 되풀이한 열 이름은 뺀다(12-26 v4 1226 요청 21)."""
    t = ("열: 프로그램 1 | 프로그램 2\n- 거버넌스 | 거버넌스 1개 및 분과위원회 구성·운영\n- 수요검증 | 코어기업 매칭과 현장적합성 검증\n"
         "- 성과공유 | 분과위원회 8회 이상 운영과 성과공유회\n- PBL | 기업연계 PBL 6건 운영과 참여학생 200명\n"
         "- X+AI | 전공 기반 X+AI 직무역량 강화 운영\n- 공동평가 | 기업 공동지도·평가와 경진대회\n"
         "순환: 성과관리\n- P 계획 | a\n- D 집행 | b\n- C 점검 | c\n- A 환류 | d\n열: 운영주체 | 성과관리\n- 코어기업 | 수요 제공\n- 지자체 | 확산 지원")
    sp = dg.parse(t)
    cols = [(s["title"], [it["parts"][0] for it in s["items"]]) for s in sp["sections"] if s["kind"] == "column"]
    assert cols[0] == ("프로그램 1", ["거버넌스", "수요검증", "성과공유"])
    assert cols[1] == ("프로그램 2", ["PBL", "X+AI", "공동평가"])
    assert cols[2] == ("운영주체", ["코어기업", "지자체"])


def test_stage_group_name_lines_flow_row_names_and_before_after_headers():
    """단계 뒤 「P2 …·… 전략:」 은 새 단계 묶음, 「P1 전략: a → b → c」 는 줄 이름, 전후 머리 줄은 묶음(12-26 v4 1226 요청 23)."""
    sp = dg.parse("단계:\n- STEP 1 | 가 | a\n- STEP 2 | 나 | b\nP2 전공적응·기초역량 전략:\n- STEP 1 | 다 | c\n- STEP 2 | 라 | d")
    assert [(s["kind"], len(s["items"])) for s in sp["sections"]] == [("roadmap", 2), ("roadmap", 2)]
    assert sp["sections"][1]["title"] == "P2 전공적응·기초역량 전략"
    sp = dg.parse("흐름:\nP1 모집 전략: 체험 → 전환 → 정착\nP2 학습 전략: 진단 → 보완 → 개입")
    assert sp["sections"][0]["rows"][0][:2] == ["P1 모집 전략", "체험"] and sp["sections"][0].get("lead")
    sp = dg.parse("흐름:\nAs-Is: 기존 → 전환: 역산 → To-Be: 채용")
    assert sp["sections"][0]["rows"][0][0].startswith("As-Is")
    sp = dg.parse("틀: 전후\n- 현재 (As-Is)\n- 모집 | 체계 미비\n- 지속 | 8.1%\n- 전환동력\n- 공통 | 진로정보\n- 바뀐 모습 (To-Be)\n- 모집 | 전환관리\n- 지속 | 전주기")
    assert [(s["title"], len(s["items"])) for s in sp["sections"]] == [("현재 (As-Is)", 2), ("바뀐 모습 (To-Be)", 2)]
    assert "공통" in sp["footer"]


def test_pipe_title_long_second_part_is_subtitle_and_kindless_arrows_chain():
    """「열: 이름 | 긴 요지 문장」 은 이름 하나 + 밑줄 글, 갈래 줄 없는 「이름: a → b → c」 는 흐름으로 읽힌다(12-26 v4 1226 요청 24)."""
    sp = dg.parse("열: 성과관리·환류 | 연수 성과 및 인력 운영 성과의 지속적 환류\n- P 계획 | 연차별 목표 설정 및 연수계획 수립\n"
                  "- D 시행 | 전담인력 배치 및 프로그램 시행\n- C 점검 | 학기별 점검 및 성과관리 CQI\n- A 환류 | 교과목 환류와 표준화·확산")
    assert [(s["title"], len(s["items"])) for s in sp["sections"]] == [("성과관리·환류", 4)]
    assert sp["sections"][0]["note"].startswith("연수 성과")
    t = "인력 전환: 부족 → 확보 → 확립\n역량 전환: 미흡 → 강화 → 정착"
    sp = dg.parse(dg.chain_spec(t))
    assert [r[0] for r in sp["sections"][0]["rows"]] == ["인력 전환", "역량 전환"]


def test_pipes_inside_later_flow_boxes_become_middle_dots():
    """흐름 둘째 상자부터의 「a | b | c」 나열은 가운뎃점으로, 첫 상자의 「|」 는 줄 이름 머리(12-26 v4 1226 비전 흐름)."""
    sp = dg.parse("흐름:\n비전 → 3대 전략: 혁신 | 교육모델 | 취업경로 → 목표: 충원 100% | 취업 90%")
    assert sp["sections"][0]["rows"][0][1:] == ["3대 전략: 혁신 · 교육모델 · 취업경로", "목표: 충원 100% · 취업 90%"]
    sp = dg.parse("흐름:\n- 모집 전략 | 체험캠프 → 협력고교 → 등록")
    assert sp["sections"][0]["rows"][0] == ["모집 전략", "체험캠프", "협력고교", "등록"]


def test_bare_head_lines_split_columns_and_two_row_before_after():
    """「열:」 아래 글머리 없는 머리 줄마다 「- 항목」 이 딸리면 열마다 나누고, 「틀: 전후」 두 줄(현재 | …, 바뀐 모습 | …)은
    두 칸의 상자로(12-26 v4 1226 요청 29)."""
    sp = dg.parse("열:\nP1 수요 DB\n- 기업 발굴\n- 수요 분석\nP2 매칭\n- 매칭데이\n- 유지취업 추적")
    assert [(s["title"], len(s["items"])) for s in sp["sections"]] == [("P1 수요 DB", 2), ("P2 매칭", 2)]
    sp = dg.parse("열:\n- 가\n- 나\n- 다")
    assert len(sp["sections"]) == 1 and len(sp["sections"][0]["items"]) == 3
    sp = dg.parse("틀: 전후\n제목: 전환\n- 현재: As-Is | 미스매치, 경로 부족\n- 바뀐 모습: To-Be | 매칭체계 구축, 연결 고도화")
    cols = [s for s in sp["sections"] if s["kind"] == "column"]
    assert [c["title"] for c in cols] == ["현재 As-Is", "바뀐 모습 To-Be"]
    assert [i["parts"] for i in cols[1]["items"]] == [["매칭체계 구축"], ["연결 고도화"]]


def test_step_template_with_axis_rows_becomes_axis_by_stage_grid():
    """「틀: 단계」 STEP 뒤의 「축: 학사구조 | 교육모델」 + 축마다 단계별 칸 — STEP 4~6 도, 따로 떨어진 표도 아니라 축×단계 한 그림으로,
    STEP 줄은 단계 머리(이름·설명), 항목 없는 「목표 도달: …」 은 아래 줄로(12-27 v4 1227 요청 14)."""
    from zzaimy.app import diagram
    t = ("틀: 단계\n5개년 로드맵\n- STEP 1 | 1단계 기반 구축 | JD 분석\n- STEP 2 | 2단계 확산 | LXP 확대\n- STEP 3 | 사업 후 | 자립화\n"
         "축: 학사구조 | 교육모델\n- 학사구조 | 1단계: 교과 재구성 | 2단계: 참여 확대 | 사업 후: 정착\n"
         "- 교육모델 | 1단계: 모듈 설계 | 2단계: 고도화 | 사업 후: 자립\n목표 도달: 충원율 100% | 취업률 90%")
    sp = diagram.parse(t)
    assert [x["kind"] for x in sp["sections"]] == ["grid"]
    g = sp["sections"][0]
    assert [h["name"] for h in g["stages"]] == ["1단계 기반 구축", "2단계 확산", "사업 후"]
    assert [h["desc"] for h in g["stages"]] == ["JD 분석", "LXP 확대", "자립화"]
    assert [a["name"] for a in g["axes"]] == ["학사구조", "교육모델"] and g["corner"] == "축"
    assert g["cells"][1] == [["모듈 설계"], ["고도화"], ["자립"]]
    assert "목표 도달" in sp["footer"] and sp["title"]["head"] == "5개년 로드맵"
    png = diagram.render(t)
    assert diagram.spec_of_png(png) == t


GRID_FORMS = {
    "axis_heads": ("단계: 추진 로드맵\n- 1단계 | '26~'27 | 기반 구축\n- 2단계 | '28~'30 | 확산\n"
                   "축: 가 혁신\n- 1단계: 가1\n- 2단계: 가2\n  · 가2 덧\n축: 나 모델\n- 1단계: 나1\n- 2단계: 나2\n"
                   "축: 다 경로\n- 1단계: 다1\n- 2단계: 다2"),
    "nested": ("로드맵: 단계별 추진\n- 가 혁신\n  - 1단계('26~'27): 가1\n  - 2단계('28~'30): 가2\n  · 가2 덧\n"
               "- 나 모델\n  - 1단계('26~'27): 나1\n  - 2단계('28~'30): 나2\n- 다 경로\n  - 1단계('26~'27): 다1\n  - 2단계('28~'30): 다2"),
    "table": ("틀: 단계\n단계별 추진 로드맵\n| 구분 | 1단계('26~'27) | 2단계('28~'30) |\n|---|---|---|\n"
              "| 가 혁신 | 가1 | 가2 · 가2 덧 |\n| 나 모델 | 나1 | 나2 |\n| 다 경로 | 다1 | 다2 |"),
    "transposed": ("단계: 로드맵\n1단계: 기반 구축 ('26~'27)\n- 가 혁신: 가1\n- 나 모델: 나1\n- 다 경로: 다1\n"
                   "2단계: 확산 ('28~'30)\n- 가 혁신: 가2\n  · 가2 덧\n- 나 모델: 나2\n- 다 경로: 다2"),
}


@pytest.mark.parametrize("name", sorted(GRID_FORMS))
def test_axis_by_stage_forms_become_grid(name):
    """축×단계 로드맵을 모델이 흔히 쓰는 네 꼴(축 머리 줄 + 단계 이름표, 들여 쓴 나열, 표, 단계 머리 줄 + 축 이름표) — 모두
    축 셋 × 단계 둘 한 그림으로. 단계가 축으로, 축이 단계로 읽히지 않는다."""
    t = GRID_FORMS[name]
    sp = dg.parse(t)
    assert [x["kind"] for x in sp["sections"]] == ["grid"], name
    g = sp["sections"][0]
    assert [a["name"] for a in g["axes"]] == ["가 혁신", "나 모델", "다 경로"]
    assert len(g["stages"]) == 2 and all(re.match(r"[12]단계", (h["mark"] + h["name"]).strip()) for h in g["stages"])
    assert g["cells"][2] == [["다1"], ["다2"]] and "가2" in " ".join(g["cells"][0][1])
    assert g["expect"] == {"stages": 2, "axes": 3, "cells": 6}
    png = dg.render(t)
    assert dg.spec_of_png(png) == t
    sp2 = dg.parse(dg._unparse(sp))                     # 글로 되돌려 다시 읽어도 같은 꼴
    assert sp2["sections"][0]["kind"] == "grid" and sp2["sections"][0]["expect"] == g["expect"]


def test_single_axis_roadmaps_stay_roadmaps():
    """한 겹 단계 나열(「- STEP 1 | 이름 | 할 일」, 「- 1단계 | 2026 | 내용」)은 그대로 단계 그림 — 축×단계로 오인하지 않는다."""
    for t in ("단계: 로드맵\n- 1단계 | 2026 | 기반 구축\n- 2단계 | 2027 | 확산\n- 3단계 | 2028 | 고도화",
              "틀: 단계\n제목: 정착 전략\n- STEP 1 | 구축 | 위원회 구성\n- STEP 2 | 정례화 | 교육 운영",
              "단계: 로드맵\n- 1단계(2026) | 기반 구축\n- 2단계 | 운영 고도화 | 2027 | 현장실습 확대\n  · 협약 10곳",
              # 줄마다 시기 칸이 있는 단계 나열 위에 두 칸 머리 줄 — 머리 줄 칸을 단계로 읽지 않는다
              "추진전략: 가 전략 | 나 흐름\n- 단계: 5개년\n- 1단계 | 1차년도('26) | 진단\n- 2단계 | 2차년도('27) | 정착\n- 3단계 | 3차년도('28) | 확산",
              "제목: 가\n- 현재 | 미스매치\n- 동력 | 매칭\n- 단계: 추진단계\n  - 1차 | '26 | 설계\n  - 2차 | '27 | 정착\n  - 3차 | '28 | 확산",
              # 묶음마다 제 이름을 단 「STEP n | 이름 | 할 일」 — 한 겹 로드맵 둘
              "틀: 단계\n가 전략:\n- STEP 1 | 체험 | a\n- STEP 2 | 상담 | b\n- STEP 3 | 전환 | c\n나 전략:\n- STEP 1 | 진단 | d\n- STEP 2 | 보완 | e\n- STEP 3 | 정착 | f"):
        sp = dg.parse(t)
        assert sp and all(x["kind"] != "grid" for x in sp["sections"]), t
    sp = dg.parse("단계: 로드맵\n- 1단계 | 2026 | 기반 구축\n- 2단계 | 2027 | 확산\n- 3단계 | 2028 | 고도화")
    assert [(x["kind"], len(x["items"])) for x in sp["sections"]] == [("roadmap", 3)]


def test_grid_draw_count_mismatch_falls_back_to_table_grid():
    """그림에 담을 수 있는 단계(6) 넘는 로드맵 — 단계를 버리지 않고 표 격자(매트릭스)로 나눠 그린다. 그린 수 점검이 그 길을 연다."""
    t = "단계: 8단계 로드맵\n" + "\n".join(f"축: 축{a}\n" + "\n".join(f"- {k}단계: 칸{a}-{k}" for k in range(1, 9)) for a in range(1, 4))
    sp = dg.parse(t)
    g = sp["sections"][0]
    assert g["kind"] == "grid" and g["expect"] == {"stages": 8, "axes": 3, "cells": 24}
    from PIL import Image, ImageDraw
    pen = dg._Pen(ImageDraw.Draw(Image.new("RGB", (8, 8))), 1.0, dg.theme([]))
    dg._sec_grid(pen, g, 0, 0, 1500, 0, True)
    assert g["_drawn"]["stages"] == 6 and not dg._grid_check(g)
    mats = dg._grid_as_matrix(g)
    assert [m["kind"] for m in mats] == ["matrix", "matrix"]
    cells = [c for m in mats for it in m["items"][1:] for c in it["parts"][1:]]
    assert sorted(cells) == sorted(f"칸{a}-{k}" for a in range(1, 4) for k in range(1, 9))   # 하나도 빠지지 않는다
    assert dg.render(t)[:4] == b"\x89PNG"
    ok = dg.parse(GRID_FORMS["axis_heads"])["sections"][0]
    dg._sec_grid(pen, ok, 0, 0, 1500, 0, True)
    assert dg._grid_check(ok)
