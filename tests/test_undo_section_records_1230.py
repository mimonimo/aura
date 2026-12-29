"""12-29 v4 1230 요청 10 — 절 쓰기가 되돌리기 목록에 판을 올리지 않아 hwp_undo 가 그 앞 표 고침 판까지 돌아갔고,
파일만 돌아가고 절 기록(written·body)은 그대로라 다음 덧붙이기에서 표가 한 벌 더 생겼다."""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

from tests.test_delegate import _work
from zzaimy.app import webhwp
from zzaimy.app import webhwp_agent as wa
from zzaimy.app import webhwp_edit_ops as eo

A_ = "지역 산업 인력 수요가 늘어 실무 인재 양성이 시급하다고 분석함."
B_ = "충원율이 꾸준히 높게 유지되어 안정적인 모집 기반을 갖춤."
C_ = "졸업생 취업률이 전국 평균을 웃돌아 현장 맞춤 교육의 성과를 보여 줌."
D_ = "산학 협력으로 기업 맞춤 교육과정을 함께 만들어 운영해 옴."
TBL = "| 구분 | 2024 | 2025 |\n|---|---|---|\n| 충원율 | 98.1 | 99.0 |"


def _ntables(hw) -> int:
    raw = Path(webhwp.get(hw.db, hw.fid())["path"]).read_bytes()
    z = zipfile.ZipFile(io.BytesIO(raw))
    return sum(len(re.findall(r"<hp:tbl\b", z.read(n).decode())) for n in z.namelist() if n.startswith("Contents/section"))


def test_undo_after_section_write_goes_back_one_write_and_keeps_records(tmp_path, monkeypatch):
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=230)
    monkeypatch.setattr(wa.HwpTools, "_watched", lambda self, fid: False)
    assert hw.write({"field": secs[0], "text": f"{A_}\n\n<표> 충원율 추이\n\n{TBL}\n\n{B_}"}).startswith("「")
    n0 = _ntables(hw)
    body1 = hw.current_body(secs[0])
    # 앞서 쓴 글을 고친 판(첫 쓰기 뒤 두 번째 쓰기)
    assert hw.write({"field": secs[0], "append": True, "text": C_}).startswith("「")
    body2 = hw.current_body(secs[0])
    assert C_ in body2 and _ntables(hw) == n0
    # 세 번째 쓰기를 되돌리면 두 번째 쓰기 뒤로(첫 쓰기 전까지 가지 않는다)
    assert hw.write({"field": secs[0], "append": True, "text": D_}).startswith("「")
    assert "AURA 가 고치기 전" in eo.EditTools(hw).run("hwp_undo", {})
    assert hw.current_body(secs[0]) == body2 and D_ not in hw.current_body(secs[0])
    # 되돌린 뒤 덧붙여도 표가 한 벌 더 생기지 않는다(절 기록이 파일과 같은 때로 돌아갔다)
    assert hw.write({"field": secs[0], "append": True, "text": D_}).startswith("「")
    assert _ntables(hw) == n0, hw.current_body(secs[0])
    body = hw.current_body(secs[0])
    assert body.count("충원율 추이") == 1 and A_ in body and C_ in body and D_ in body
    assert body1.split("\n")[0] in body


def test_undo_of_old_snapshot_without_records_drops_missing_pids(tmp_path, monkeypatch):
    """기록 없이 남은 옛 판으로 되돌리면 파일에 없는 쓴 문단 번호는 빼고 본문 기록은 지운다(작업본 글을 읽게)."""
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=231)
    monkeypatch.setattr(wa.HwpTools, "_watched", lambda self, fid: False)
    assert hw.write({"field": secs[0], "text": f"{A_}\n\n<표> 충원율 추이\n\n{TBL}"}).startswith("「")
    fid = hw.fid()
    m = webhwp.meta(db, fid)
    m.pop("aura_undo_meta", None)
    m["written"] = {secs[0]: list(m["written"][secs[0]]) + ["987654321"]}
    db.set_setting(f"webhwp_meta:{fid}", __import__("json").dumps(m, ensure_ascii=False))
    assert "되돌렸다" in eo.undo(db, hw.base, fid)
    m = webhwp.meta(db, fid)
    assert "987654321" not in sum((list(v) for v in (m.get("written") or {}).values()), [])
    assert "body" not in m


def test_titled_before_after_without_fence_becomes_diagram():
    """12-29 v4 1230 요청 20·26 — 「제목:」 + 「- 현재: …|…」「- 바뀐 모습: …|…」 만 쓴 전후 도식이 본문 글로 남았다."""
    from zzaimy.app import diagram
    lines = ["(3) 전환 구조는 다음과 같음.", "", "제목: 교육모델 전환 구조",
             "- 현재: 기존 교육과정 | 학과 단위 운영", "- 바뀐 모습: 직무모듈 | 이중 학습경로", "라) 세부프로그램"]
    out = wa._fence_diagrams(lines)
    k = out.index("```도식")
    assert out[k + 1] == "틀: 전후" and out[k + 2] == "제목: 교육모델 전환 구조" and out[k + 5] == "```" and out[-1] == "라) 세부프로그램"
    spec = diagram.parse("\n".join(out[k + 1:k + 5]))
    assert spec and spec.get("template") == "전후" and len(spec["sections"]) == 2
    # 「|」 항목이 없거나 하나뿐이면 본문 글 그대로
    keep = ["제목: 사업 개요", "- 대상: 6개 학과", "- 기간: 2년", "본문"]
    assert wa._fence_diagrams(keep) == keep
    one = ["제목: 사업 개요", "- 대상: 6개 학과 | 576명", "- 기간: 2년"]
    assert wa._fence_diagrams(one) == one
