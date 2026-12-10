"""앞 판 남기기 규칙 — 최근 N 개와 기간 안의 판은 남기고, 그보다 오래된 판은 부서 휴지통(.휴지통/.판/<폴더>)으로 옮긴다(지우지 않음).
되돌리기 목록이 가리키는 판은 남기고, 이름이 앞부분만 같은 다른 문서의 판은 건드리지 않으며, 파일 장부의 그 판 줄도 함께 뺀다."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from tests.test_webhwp import _hwpx
from zzaimy.app import webhwp
from zzaimy.app.db import Database


@pytest.fixture
def doc(tmp_path, monkeypatch):
    monkeypatch.delenv("ZZAIMY_WEBHWP_VERSION_KEEP", raising=False)
    monkeypatch.delenv("ZZAIMY_WEBHWP_VERSION_DAYS", raising=False)
    monkeypatch.setattr(webhwp, "VERSION_GAP", 0)
    db = Database(tmp_path / "t.db")
    fid = webhwp.add(db, tmp_path, "기획처", "계획.hwpx", _hwpx(), owner="kim", folder="2026/공문")
    return db, tmp_path, fid, Path(webhwp.get(db, fid)["path"])


def _age(paths, days):
    t = time.time() - days * 86400
    for p in paths:
        os.utime(p, (t, t))


def _trash(base: Path) -> Path:
    return webhwp.root(base) / "기획처" / ".휴지통" / ".판" / "2026" / "공문"


def test_old_versions_move_to_dept_trash_not_deleted(doc, monkeypatch):
    db, base, fid, p = doc
    monkeypatch.setattr(webhwp, "VERSION_KEEP", 3)
    monkeypatch.setattr(webhwp, "VERSION_KEEP_DAYS", 0)
    for i in range(6):
        webhwp.save(db, base, fid, _hwpx() + bytes([i]), user="kim")
    vdir = p.parent / ".판"
    kept, moved = sorted(vdir.iterdir()), sorted(_trash(base).iterdir())
    assert len(kept) == 3 and len(moved) == 3                         # 판 6개 = 남긴 3 + 휴지통 3, 지운 것 없음
    assert max(x.stat().st_mtime for x in moved) <= min(x.stat().st_mtime for x in kept)
    page = webhwp.browse(db, base, "기획처", "2026/공문")
    assert [f["name"] for f in page["files"]] == ["계획.hwpx"]          # 휴지통·판은 목록에 안 보인다
    assert webhwp.browse(db, base, "기획처")["folders"][0]["count"] == 1


def test_recent_versions_stay_even_past_count(doc, monkeypatch):
    db, base, fid, p = doc
    monkeypatch.setattr(webhwp, "VERSION_KEEP", 2)
    monkeypatch.setattr(webhwp, "VERSION_KEEP_DAYS", 7)
    for i in range(4):
        webhwp.save(db, base, fid, _hwpx() + bytes([i]), user="kim")
    vdir = p.parent / ".판"
    olds = webhwp._versions(vdir, p)
    _age(olds[:2], 30)                                                # 오래된 둘
    _age(olds[2:3], 1)                                                # 하루 전 — 기간 안이라 남는다
    webhwp.save(db, base, fid, _hwpx() + b"new", user="kim")
    left = webhwp._versions(vdir, p)
    assert len(left) == 3 and olds[2] in left                          # 최근 2개 + 기간 안 1개
    assert sorted(x.name for x in _trash(base).iterdir()) == sorted(x.name for x in olds[:2])


def test_undo_targets_and_other_documents_are_kept(doc, monkeypatch):
    db, base, fid, p = doc
    other = webhwp.add(db, base, "기획처", "계획 2.hwpx", _hwpx(), owner="kim", folder="2026/공문")
    monkeypatch.setattr(webhwp, "VERSION_KEEP", 1)
    monkeypatch.setattr(webhwp, "VERSION_KEEP_DAYS", 0)
    for i in range(2):
        webhwp.save(db, base, other, _hwpx() + bytes([i]), user="kim")
    vdir = p.parent / ".판"
    theirs = sorted(x.name for x in vdir.iterdir() if x.name.startswith("계획 2 "))
    webhwp.save(db, base, fid, _hwpx() + b"a", user="kim")
    first = webhwp._versions(vdir, p)[0]
    m = webhwp.meta(db, fid)
    m["aura_undo"] = [str(first)]                                     # AURA 되돌리기가 가리키는 판
    db.set_setting(f"webhwp_meta:{fid}", json.dumps(m, ensure_ascii=False))
    for i in range(3):
        webhwp.save(db, base, fid, _hwpx() + bytes([10 + i]), user="kim")
    assert first.exists()
    assert sorted(x.name for x in vdir.iterdir() if x.name.startswith("계획 2 ")) == theirs


def test_policy_from_environment(monkeypatch):
    monkeypatch.setenv("ZZAIMY_WEBHWP_VERSION_KEEP", "5")
    monkeypatch.setenv("ZZAIMY_WEBHWP_VERSION_DAYS", "2.5")
    assert webhwp.version_policy() == (5, 2.5)
    monkeypatch.setenv("ZZAIMY_WEBHWP_VERSION_KEEP", "0")
    assert webhwp.version_policy()[0] == 1                            # 바로 앞 판은 늘 남는다
    monkeypatch.setenv("ZZAIMY_WEBHWP_VERSION_KEEP", "많이")
    monkeypatch.setenv("ZZAIMY_WEBHWP_VERSION_DAYS", "")
    assert webhwp.version_policy() == (webhwp.VERSION_KEEP, webhwp.VERSION_KEEP_DAYS)


def test_sweep_clears_backlog_and_ledger(doc, monkeypatch):
    """저장이 다시 없던 문서에 쌓인 판(규칙 전부터 남은 것)도 sweep_versions 한 번으로 — 장부에 그 판 줄이 있으면 함께 뺀다."""
    db, base, fid, p = doc
    vdir = p.parent / ".판"
    vdir.mkdir()
    olds = []
    for i in range(6):
        v = vdir / f"계획 2026110{i}-120000.hwpx"
        v.write_bytes(_hwpx() + bytes([i]))
        olds.append(v)
    _age(olds, 40)
    (vdir / "메모.txt").write_text("판 이름 꼴이 아님", encoding="utf-8")
    db.add_file("webhwp", str(olds[0]), name=olds[0].name)
    monkeypatch.setattr(webhwp, "VERSION_KEEP", 4)
    assert sorted(webhwp.sweep_versions(db, base, dry_run=True)) == olds[:2] and all(x.exists() for x in olds)   # 볼 것만
    moved = webhwp.sweep_versions(db, base)
    assert len(moved) == 2 and (vdir / "메모.txt").exists()
    assert sorted(x.name for x in _trash(base).iterdir()) == sorted(x.name for x in olds[:2])
    assert all(r["path"] != str(olds[0]) for r in db.list_files(limit=500))           # 장부 줄도 함께 뺐다
    assert webhwp.sweep_versions(db, base) == []                       # 두 번째는 할 일 없음


def test_snapshot_path_also_retires(doc, monkeypatch):
    """AURA 가 고치기 전 판만 남기는 길(remember — 저장 없음)도 규칙을 따른다."""
    from zzaimy.app import webhwp_edit_ops
    db, base, fid, p = doc
    monkeypatch.setattr(webhwp, "VERSION_KEEP", 2)
    monkeypatch.setattr(webhwp, "VERSION_KEEP_DAYS", 0)
    vdir = p.parent / ".판"
    for i in range(4):
        webhwp.save(db, base, fid, _hwpx() + bytes([i]), user="kim")
    _age(webhwp._versions(vdir, p), 3)
    webhwp_edit_ops.remember(db, base, fid)
    assert len(webhwp._versions(vdir, p)) <= 2 + 1                    # 남길 2개 + 되돌리기 목록이 가리키는 방금 판
    assert len(list(_trash(base).iterdir())) >= 2
