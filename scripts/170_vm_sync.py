#!/usr/bin/env python3
"""VM 혼자 도는 원본 갱신 — DGX 학교 원본를 읽기 전용 rsync 로 보고(파일 내용은 고른 것만), 원본 목록 장부·사업 분류·뼈대 반입·그래프·양식을 갱신한다.

원본은 계속 새로 들어오므로 주기적으로 갱신한다. DGX 계정에 VM 전용 키를 「rrsync -ro ~/data」로 묶어 등록해
(명령 실행·쓰기 불가) 운영 PC 없이 VM 의 cron 으로 돈다.

순서: ① rsync --list-only 로 경로·크기·시각(+ DGX 파일 사실 장부로 내용 지문·실제 형식) ② 원본 목록 장부(app/archive) ③ 사업 분류·뼈대 고르기(scripts/161 규칙)
      ④ 아직 안 들인 뼈대만 rsync 로 받아 받은 편지함에 ⑤ 164(반입·그래프 --full·양식·docx)
겹쳐 돌지 않게 cron 에서 flock 으로 감싼다.

사용(VM): env PYTHONPATH=src .venv/bin/python scripts/170_vm_sync.py [--max 200] [--dry]
"""
from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from zzaimy import archive_dups, doc_formats  # noqa: E402
from zzaimy.app import archive, archive_state  # noqa: E402
from zzaimy.app.db import Database  # noqa: E402
from zzaimy.graph import programs  # noqa: E402
from zzaimy import hosts  # noqa: E402

KEY = str(Path.home() / ".ssh" / "id_ed25519_dgx_ro")
# DGX 가 응답 없이 굳으면(10-18 학습 중 메모리 꽉 참) 접속이 끝없이 매달려 잠금을 쥔 채 다음 회차를 모두 막았다 — 끊긴 연결은 1분 안에 놓는다
SSH_SAFE = "-o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
REMOTE = hosts.get("ZZAIMY_DGX_SSH") + ":"          # DGX 계정@주소 — .env.local·configs/hosts.env(공개 저장소에 주소를 두지 않는다)
DGX_PORT = " ".join(hosts.ssh_port_args("ZZAIMY_DGX_SSH_PORT"))


def _apply_screen_settings(db) -> None:
    """개발 화면 「서버 설정」 에서 정한 값(원본 서버 접속 등)을 이 배치에도 — 앱 밖에서 도는 프로세스라 시작할 때 한 번."""
    global REMOTE, DGX_PORT, RSH, UPRSH
    from zzaimy.app import sysconf
    sysconf.apply_all(db)
    REMOTE = hosts.get("ZZAIMY_DGX_SSH") + ":"
    DGX_PORT = " ".join(hosts.ssh_port_args("ZZAIMY_DGX_SSH_PORT"))
    RSH = f"ssh -i {KEY} {DGX_PORT} -o BatchMode=yes {SSH_SAFE}"
    UPRSH = f"ssh -i {UPKEY} {DGX_PORT} -o BatchMode=yes {SSH_SAFE}"
    src = os.environ.get("ZZAIMY_ARCHIVE_SOURCE", "").strip()
    if src:
        # 원본 폴더를 따로 정했으면 그곳 — 서버 안 폴더(NAS 를 붙인 자리 등)이거나 계정@주소:경로(SSH). 설치한 곳마다 다르다(11-15)
        REMOTE = src.rstrip("/") + "/"


def local_source() -> bool:
    """원본이 이 서버 안 폴더인가 — 그러면 DGX 쪽 일(처리 결과 받기·올린 원본 보내기·파일 사실 장부)은 없다."""
    return REMOTE.startswith("/")


def no_source() -> bool:
    """원본 폴더도 원본 서버도 정하지 않았다(새로 설치한 서버) — 원본 갱신·DGX 일은 건너뛰고, 올린 문서의 색인·그래프만 돈다."""
    return REMOTE in ("", ":")
RSH = f"ssh -i {KEY} {DGX_PORT} -o BatchMode=yes {SSH_SAFE}"
_LINE = re.compile(r"^-\S+\s+([\d,]+)\s+(\d{4}/\d{2}/\d{2})\s+(\d{2}:\d{2}:\d{2})\s+(.+)$")
PRI = {"evaluation": 0, "plan": 1, "report": 2, "basic_plan": 3, "announcement": 4, "criteria": 5, "guideline": 6}


def _sel():
    spec = importlib.util.spec_from_file_location("select_core", ROOT / "scripts" / "161_select_core.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def listing() -> list[dict]:
    out = subprocess.run(["rsync", "-e", RSH, "-r", "--list-only", REMOTE + "./"], capture_output=True, check=True).stdout.decode("utf-8", "replace")
    files = []
    for line in out.splitlines():
        m = _LINE.match(line)
        if not m:
            continue
        rel = m.group(4)
        name = rel.rsplit("/", 1)[-1]
        if name.startswith(".") or name.startswith("~$"):
            continue
        mt = int(time.mktime(time.strptime(m.group(2) + " " + m.group(3), "%Y/%m/%d %H:%M:%S")))
        files.append({"rel": rel, "filename": name, "size": int(m.group(1).replace(",", "")), "mtime": mt,
                      "ext": name.rsplit(".", 1)[-1].lower() if "." in name else "", "area": rel.split("/", 1)[0],
                      "path": rel.rsplit("/", 1)[0] if "/" in rel else ""})
    return files


UPKEY = str(Path.home() / ".ssh" / "id_ed25519_dgx_up")
UPRSH = f"ssh -i {UPKEY} {DGX_PORT} -o BatchMode=yes {SSH_SAFE}"


def push_uploads(db, origins: dict[str, int], cards=None) -> None:
    if local_source():
        return                                       # 올린 원본을 원본 폴더(NAS 등)에 써 넣지 않는다 — DGX 보관일 때만
    """플랫폼(문서함·에이전트 채팅)에 올라온 원본을 DGX ~/zzaimy_uploads 로 올리고 원본 목록 장부에 「플랫폼 업로드」로 넣는다 —
    들어온 길이 달라도 원본은 한 보관소·한 장부에 둔다. DGX 쪽 키는 그 폴더 쓰기 전용."""
    docs_root = ROOT / "data" / "platform" / "documents"
    from_dgx = set(origins.values())
    pushed_path = ROOT / "data" / "platform" / "uploads_pushed.jsonl"
    pushed = set()
    if pushed_path.is_file():
        for line in pushed_path.read_text(encoding="utf-8").splitlines():
            try:
                pushed.add(int(json.loads(line)["doc_id"]))
            except (ValueError, KeyError):
                continue
    with db._conn() as conn:
        rows = conn.execute("SELECT id, filename, stored_path, kind FROM documents WHERE status != 'failed'").fetchall()
    todo = []
    for did, name, sp, kind in rows:
        did = int(did)
        if did in from_dgx or did in pushed or not sp or sp.startswith("dgx://"):
            continue
        f = Path(sp)
        if not f.is_absolute():
            # 문서함은 저장 위치를 저장소 기준 상대 경로로 둔다 — 그대로 절대 경로(docs_root)와 견주면 늘 어긋나므로
            # 저장소 기준으로 푼다
            f = ROOT / f
        if not f.is_file():
            continue
        try:
            rel = str(f.resolve().relative_to(docs_root.resolve()))
        except ValueError:
            continue
        todo.append((did, name, rel, f, kind or ""))
    if not todo:
        return
    lst = docs_root / ".push-from"
    lst.write_text("\n".join(t[2] for t in todo) + "\n", encoding="utf-8")
    r = subprocess.run(["rsync", "-e", UPRSH, "-a", "--files-from", str(lst), str(docs_root) + "/", REMOTE + "./"],
                       capture_output=True)
    if r.returncode != 0:
        print("업로드 원본 DGX 올리기 실패:", r.stderr.decode("utf-8", "replace")[-200:], flush=True)
        return
    stamp = time.strftime("%Y-%m-%d %H:%M")
    # 반입 원본과 같은 분류 — 같은 사업 카드·같은 분류기에 파일 이름·접수 폴더 이름·문서 앞머리(조각)를 넣는다
    cls = {}
    if cards:
        pdocs = []
        for t in todo:
            head = "\n".join(str(c["content"]) for c in db.list_doc_chunks(t[0])[:30])
            pdocs.append({"id": t[0], "filename": t[1], "path": str(Path(t[2]).parent), "head": head})
        cls = {a.doc_id: a for a in programs.classify(pdocs, cards)}
    rows_ar = []
    for t in todo:
        a = cls.get(t[0])
        r = {"rel": archive.UPLOAD_PREFIX + t[2], "size": t[3].stat().st_size, "mtime": int(t[3].stat().st_mtime),
             "ext": t[3].suffix.lower().lstrip("."), "area": "플랫폼 업로드", "kind": t[4]}
        if a is not None:
            r.update({"program": a.program, "program_name": a.program_name, "status": a.status, "kind": a.kind or t[4],
                      "year": a.year, "round": a.round})
        rows_ar.append(r)
    archive.load(db, rows_ar, {archive.UPLOAD_PREFIX + t[2]: t[0] for t in todo})
    with pushed_path.open("a", encoding="utf-8") as fh:
        for t in todo:
            fh.write(json.dumps({"doc_id": t[0], "rel": t[2], "at": stamp}, ensure_ascii=False) + "\n")
    print(f"플랫폼 업로드 원본 {len(todo)}건 → DGX ~/zzaimy_uploads·원본 장부", flush=True)


PKEY = str(Path.home() / ".ssh" / "id_ed25519_dgx_parsed")


def import_parsed() -> None:
    if local_source():
        return                                       # 원본이 서버 안 폴더면 DGX 처리 결과가 없다
    """DGX 가 가볍게 처리한 원본(167 → ~/parsed, 읽기 전용 키)을 받아 'DGX 보관 문서'로 들인다(168, 이미 들인 원본은 건너뜀).

    5분 주기(--parsed)와 10분 주기 전체 동기화가 둘 다 부른다 — 둘이 같은 결과 파일을 동시에 읽으면 같은 원본을
    두 번 들이므로 들이기 전용 잠금으로 한 번에 하나만 돈다."""
    import fcntl
    lock = open("/tmp/zz_parsed_import.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("DGX 처리 결과 들이기: 다른 회차가 들이는 중 — 건너뜀", flush=True)
        return
    dest = ROOT / "data" / "inbox" / "parsed"
    dest.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["rsync", "-e", f"ssh -i {PKEY} {DGX_PORT} -o BatchMode=yes {SSH_SAFE}", "-a", "--include=parsed-*.jsonl", "--include=kind27b-*.jsonl", "--include=trainsets.json", "--include=inventory_stamp.json",
                        "--include=trainsets/", "--include=trainsets/*/", "--include=trainsets/*/*",
                        "--include=sft-live/", "--include=sft-live/*/", "--include=sft-live/*/*", "--exclude=*",
                        REMOTE + "./", str(dest) + "/"], capture_output=True)
    if r.returncode != 0:
        print("DGX 처리 결과 받기 실패:", r.stderr.decode("utf-8", "replace")[-160:], flush=True)
        return
    files = sorted(str(f) for f in dest.glob("parsed-*.jsonl"))
    if not files:
        return
    out = subprocess.run([sys.executable, str(ROOT / "scripts" / "168_import_parsed.py"), *files], cwd=ROOT, capture_output=True)
    last = (out.stdout.decode("utf-8", "replace").strip().splitlines() or ["출력 없음"])[-1]
    print("DGX 처리 결과:", last, flush=True)
    mark("parsed", last)
    if out.returncode != 0:
        print(out.stderr.decode("utf-8", "replace")[-400:], flush=True)
    m = re.match(r"들임 (\d+) · 새 판 갱신 (\d+)", last) or re.match(r"들임 (\d+)()", last)
    if m and (int(m.group(1)) or int(m.group(2) or 0)):
        (ROOT / "data" / "platform" / ".kg-dirty").touch()   # 1분 주기가 그래프·색인을 맞춘다
    _judge_kinds(dest)
    _apply_kind27b(dest)


def _judge_kinds(dest: Path, max_sec: int = 240) -> None:
    """새로 받은 문서의 서류 갈래를 27B 가 판정한다 — 반입 검토와 같은 연결(review, 토르 03). DGX 는 원본 처리·학습만 맡고
    상주 27B(Ollama)를 띄우지 않는다. 이미 판정한 판(DGX 일괄 판정 포함)·실패를 적어 둔 판은 건너뛰어 새 문서만 본다.
    ZZAIMY_KIND_READ=0 이면 끈다(규칙 갈래만)."""
    if os.environ.get("ZZAIMY_KIND_READ", "1") == "0":
        return
    try:      # 모델 호출 하나가 매달려도 1분 주기 받기를 막지 않게 — 문서 사이 시간 제한(--max-sec)에 더해 전체 상한
        out = subprocess.run([sys.executable, str(ROOT / "scripts" / "191_kind_read_all.py"), "--parsed", str(dest), "--role", "review",
                              "--out-name", "kind27b-vm.jsonl", "--max-sec", str(max_sec)], cwd=ROOT, capture_output=True, timeout=max_sec + 120)
    except subprocess.TimeoutExpired:
        print(f"27B 갈래 판정: {max_sec + 120}초 넘어 끊음 — 다음 회차에 이어 감", flush=True)
        return
    tail = [l for l in out.stdout.decode("utf-8", "replace").splitlines() if l.startswith(("KIND27B", "문서 ", "다른 판정"))]
    if tail:
        print("27B 갈래 판정:", " · ".join(tail[-2:])[:300], flush=True)
    if out.returncode != 0:
        print(out.stderr.decode("utf-8", "replace")[-300:], flush=True)


def _apply_kind27b(dest: Path) -> None:
    """DGX 의 27B 서류 갈래 판정(scripts/191 → kind27b-*.jsonl)이 늘었으면 문서 갈래에 반영한다(scripts/192, 백업 뒤).
    파일 크기를 표시 파일에 적어 같은 판정을 5분마다 다시 훑지 않는다."""
    files = sorted(str(f) for f in dest.glob("kind27b-*.jsonl"))
    if not files:
        return
    marker = ROOT / "data" / "platform" / "kind27b_marker.json"
    seen = sum(Path(f).stat().st_size for f in files)
    try:
        if json.loads(marker.read_text(encoding="utf-8")).get("bytes") == seen:
            return
    except (OSError, ValueError):
        pass
    out = subprocess.run([sys.executable, str(ROOT / "scripts" / "192_kind_apply.py"), *files, "--apply"], cwd=ROOT, capture_output=True)
    print("27B 갈래:", " ".join(out.stdout.decode("utf-8", "replace").split())[:300], flush=True)
    if out.returncode == 0:
        marker.write_text(json.dumps({"bytes": seen}), encoding="utf-8")
    else:
        print(out.stderr.decode("utf-8", "replace")[-300:], flush=True)


def mark_new_failures(db, added: list[str], failures_path: Path | None = None) -> int:
    """새로 장부에 들어온 원본 가운데 실패 장부(parse_failures.jsonl)에 이미 사유가 있는 것을 「처리 실패」로 적는다.

    DGX 처리 결과 들이기(168, 5분 주기)는 원본 목록 갱신(이 스크립트, 10분 주기)보다 먼저 돌 수 있다. 그때 168 의
    실패 표시(archive_state.mark_failures, UPDATE)는 장부에 아직 없는 줄이라 0행이 되고, 뒤에 여기서 빈 analysis 로 넣은
    줄은 실패가 빠져 「대기」로 보인다. 부산물 폴더는 처리 대상이 아니므로 적지 않는다."""
    if not added:
        return 0
    fails = archive_state.read_failures(failures_path or ROOT / "data" / "platform" / "parse_failures.jsonl")
    hit = {rel: fails[rel] for rel in added if rel in fails and not doc_formats.is_byproduct(rel)}
    return archive_state.mark_failures(db, hit) if hit else 0


FACTS = ROOT / "data" / "platform" / archive_dups.FACTS_NAME


def fetch_facts() -> dict[str, dict]:
    """DGX 파일 사실 장부(165 가 ~/parsed 에 쓴다: 내용 지문·실제 형식)를 처리 결과와 같은 읽기 전용 키로 받는다.
    VM 은 원본 목록을 이름·크기·시각으로만 보므로 같은 파일 판정(내용)과 확장자 없는 문서의 실제 형식은 이 장부로 한다.
    받기에 실패하면 지난번 받은 장부로(없으면 이름·크기 기준)."""
    FACTS.parent.mkdir(parents=True, exist_ok=True)
    if local_source():
        return archive_dups.load_facts(FACTS)        # 서버 안 폴더 — DGX 장부 없음(이름·크기 기준)
    r = subprocess.run(["rsync", "-e", f"ssh -i {PKEY} {DGX_PORT} -o BatchMode=yes {SSH_SAFE}", "-t", REMOTE + archive_dups.FACTS_NAME,
                        str(FACTS)], capture_output=True)
    if r.returncode != 0:
        print("DGX 파일 사실 장부 받기 실패 — 지난 장부로:", r.stderr.decode("utf-8", "replace")[-160:], flush=True)
    return archive_dups.load_facts(FACTS)


def mark_dups(files: list[dict], facts: dict[str, dict]) -> dict:
    """원본 목록의 형식·같은 파일 판정 — DGX 목록(165)과 같은 규칙(zzaimy/archive_dups)."""
    n_real = archive_dups.apply_real_ext(files, facts)
    got = archive_dups.assign_dups(files, facts)
    got["real_ext"] = n_real
    return got


def mark(kind: str, summary: str) -> None:
    """주기마다 마지막 실행 시각·결과 한 줄 — 개발 현황의 반입 현황 카드가 읽는다(app/intake_status)."""
    path = ROOT / "data" / "platform" / "sync_status.json"
    try:
        cur = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except ValueError:
        cur = {}
    cur[kind] = {"at": time.strftime("%Y-%m-%d %H:%M"), "summary": summary[:200]}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


class _IndexBusy(Exception):
    pass


def index_catchup(db, budget_s: int = 50 * 60) -> int:
    """사업 문서 색인을 밀린 만큼 따라잡는다(--index, 자기 잠금). 그래프 재구축이 몇십 분 걸려도 색인은 따로 는다."""
    import fcntl
    from zzaimy.app import grant_search
    lock = open("/tmp/zz_index.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0
    # 바뀐 것이 없으면 바로 끝낸다 — 1분마다 156만 조각 전체를 색인과 견주느라 파이썬·DB 가 20~30초씩 CPU 를 채워(코어 하나의 4할)
    # 편집 화면 요청이 2초를 넘겼다(12-07 점검). 그래프와 같은 입력 지문이 지난번 다 맞춘 때와 같고 한 시간이 안 지났으면 건너뛴다
    sig_path = ROOT / "data" / "platform" / ".index_sig"
    try:
        with db._conn() as conn:
            sig = graph_inputs(conn)
        old_sig = json.loads(sig_path.read_text(encoding="utf-8")) if sig_path.is_file() else {}
        if old_sig.get("sig") == sig and time.time() - float(old_sig.get("at", 0)) < 3600:
            return 0
    except Exception:
        sig = None
    t0 = time.time()
    done_all = True
    while time.time() - t0 < budget_s:
        t1 = time.time()
        try:
            got = grant_search.build_increment(db, limit=30000)
        except Exception as e:
            print("사업 문서 색인 갱신 실패:", type(e).__name__, str(e)[:120], flush=True)
            return 1
        if got["added"] or got["removed"]:
            print(f"사업 문서 색인: 더함 {got['added']} · 뺌 {got['removed']} · 전체 {got['total']} · 남음 {got['pending']}"
                  f" · {time.time() - t1:.0f}초", flush=True)
        mark("index", f"전체 {got['total']} · 남음 {got['pending']}")
        if not got["pending"]:
            break
    # 어휘 색인(grant_lex) — 같은 주기에서 남은 시간만큼 명사를 채운다(검색은 95% 넘게 차면 색인 경로로)
    from zzaimy.app import grant_lex
    while time.time() - t0 < budget_s:
        try:
            lx = grant_lex.sync(db, limit=20000)
        except Exception as e:
            print("어휘 색인 갱신 실패:", type(e).__name__, str(e)[:120], flush=True)
            return 1
        have, want = grant_lex.coverage(db)
        if lx["added"] or lx["removed"]:
            print(f"어휘 색인: 더함 {lx['added']} · 뺌 {lx['removed']} · {have}/{want}", flush=True)
        mark("lexical", f"{have}/{want}")
        if not lx["pending"]:
            break
    else:
        done_all = False
    if sig is not None and done_all and not got.get("pending"):
        sig_path.write_text(json.dumps({"sig": sig, "at": time.time()}), encoding="utf-8")
    return 0


def _prune_outscope(db) -> None:
    """새로 들어온 문서가 있을 때만 — 학교 원본에서 온 지출·계약 증빙(절대 규칙 11)을 정리함으로(scripts/187 와 같은 규칙).
    마지막으로 본 처리 완료 문서 수·번호를 표시 파일에 적어 1분 주기마다 다시 훑지 않는다."""
    import importlib.util
    marker = Path(db.path).parent / "prune_marker.json"
    with db._conn() as conn:
        n, hi = conn.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM documents WHERE status = 'reviewed'").fetchone()
    seen = f"{int(n)}:{int(hi)}"                         # 처리가 끝난 문서(갈래가 붙은 문서)가 늘면 다시 본다
    try:
        if json.loads(marker.read_text(encoding="utf-8")).get("seen") == seen:
            return
    except (OSError, ValueError):
        pass
    try:
        spec = importlib.util.spec_from_file_location("prune187", ROOT / "scripts" / "187_remove_outscope_docs.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.prune_new(db)
        marker.write_text(json.dumps({"seen": seen}), encoding="utf-8")
    except Exception as e:
        print("범위 밖 정리 실패:", type(e).__name__, str(e)[:120], flush=True)


def graph_inputs(conn) -> dict:
    """그래프 입력 지문 — 목록은 graph/inputs.py 한 곳(157 이 읽는 것 전부)."""
    from zzaimy.graph import inputs
    return inputs.fingerprint(conn, ROOT / "data" / "platform")


def post_if_changed(db, dirty: bool = True) -> int:
    """그래프 입력(graph_inputs)이 지난번 지은 때와 다르면 그래프·양식·색인을 다시 짓는다 — 1분마다 지문만 비교한다.
    dirty 는 「따로 남은 일이 있다」(업로드 원본·밀린 색인) — 지문이 같아도 색인 증분은 돈다.

    후속 잠금(/tmp/zz_post.lock)은 반입 잠금과 따로다 — 몇 시간 걸리는 반입 중에도 1분 주기가 그래프·색인을 따라 맞춘다."""
    # 반입 자료의 새 판·미등록 규정을 기준 문서로(후속 잠금 밖 — 그래프 재구축이 몇십 분 걸려도 기다리지 않게. 1분마다 — 후보 고르기 1초 안팎, 올릴 것이 없으면 아무것도 하지 않는다). 규정 색인은 조각 지문으로 저절로 다시 만든다
    try:
        from zzaimy.app import regulation_register
        got = regulation_register.auto_register(db, Path(db.path).parent)
        if got["registered"]:
            print(f"규정 자동 등록: {got['registered']}건(옛 판 대체 {got['replaced']}) · 조각 {got['chunks']}", flush=True)
    except Exception as e:
        print("규정 자동 등록 실패:", type(e).__name__, str(e)[:120], flush=True)
    import fcntl
    lockf = open("/tmp/zz_post.lock", "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        (Path(db.path).parent / ".kg-dirty").touch()     # 다른 후속 처리가 돌고 있다 — 다음 회차에
        return 0
    with db._conn() as conn:
        now = graph_inputs(conn)
    mpath = ROOT / "data" / "platform" / "kg_marker.json"
    old = json.loads(mpath.read_text(encoding="utf-8")) if mpath.is_file() else {}
    same = {k: v for k, v in old.items() if k not in ("at", "done")} == now
    if same and not dirty:
        return 0
    _prune_outscope(db)
    # 사업 문서 색인은 매번(새 조각만) — 색인 전용 주기(--index)가 돌고 있으면 그쪽에 맡긴다(npz 를 둘이 동시에 쓰지 않게)
    try:
        from zzaimy.app import grant_search
        idx_lock = open("/tmp/zz_index.lock", "w")
        try:
            fcntl.flock(idx_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise _IndexBusy()
        got = grant_search.build_increment(db)
        fcntl.flock(idx_lock, fcntl.LOCK_UN)
        if got["added"] or got["removed"] or got["pending"]:
            print(f"사업 문서 색인: 더함 {got['added']} · 뺌 {got['removed']} · 전체 {got['total']} · 남음 {got['pending']}", flush=True)
        if got["pending"]:
            (Path(db.path).parent / ".kg-dirty").touch()
    except _IndexBusy:
        pass
    except Exception as e:
        print("사업 문서 색인 갱신 실패:", type(e).__name__, str(e)[:120], flush=True)
        (Path(db.path).parent / ".kg-dirty").touch()     # 임베딩 서비스가 돌아오면 다음 회차에 다시
    if same:
        return 0
    # 그래프 전체 재구축은 지난 재구축이 「끝난」 뒤 ZZAIMY_KG_MIN_GAP_MIN 분(기본 60)이 지나야 — 한 번에 25분 남짓 걸려서
    # 「시작 뒤 15분」이면 문서가 바뀌는 동안 쉬지 않고 돌았다(12-07: 시험 자료를 올리는 내내 재구축·앱 캐시 다시 읽기로 화면이 느려짐).
    # 그 사이 바뀐 것은 지문이 계속 다르니 다음 회차가 모아서 짓는다
    gap = float(os.environ.get("ZZAIMY_KG_MIN_GAP_MIN", "60")) * 60
    if time.time() - float(old.get("done") or old.get("at") or 0) < gap:
        return 0
    now["at"] = time.time()
    print(f"문서함 바뀜 {old} → {now} — 그래프·양식 다시 짓기", flush=True)
    # 164 가 같은 후속 잠금을 스스로 잡는다(기다리며) — 넘기기 전에 놓아야 부모·자식이 서로 막지 않는다
    fcntl.flock(lockf, fcntl.LOCK_UN)
    lockf.close()
    rc = subprocess.call([sys.executable, str(ROOT / "scripts" / "164_sync_apply.py"), "--post-only"], cwd=ROOT)
    if rc == 0:
        now["done"] = time.time()
        mpath.write_text(json.dumps(now), encoding="utf-8")
        mark("graph", f"문서 {now['docs']} · 조각 {now['chunks']}")
        # 연동 점검(원본 → 문서함 → 색인 → 그래프 빈틈)도 같은 때로 — 화면의 연동 수치가 다음 장부 동기화까지 옛것으로 남지 않게
        subprocess.call([sys.executable, str(ROOT / "scripts" / "175_pipeline_audit.py")], cwd=ROOT)
    else:
        print(f"그래프·양식 다시 짓기 실패(종료 코드 {rc}) — 다음 회차에 다시", flush=True)
        (Path(db.path).parent / ".kg-dirty").touch()
    return rc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=200)
    ap.add_argument("--min-files", type=int, default=10)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--ledger-only", action="store_true", help="목록·분류·연도 보정·원본 장부·보관 묶음 맞춤까지만(반입 없음) — 분류 규칙을 고친 뒤 바로 반영할 때")
    ap.add_argument("--index", action="store_true", help="사업 문서 색인만 밀린 만큼 따라잡는다(자기 잠금, 그래프 재구축과 따로)")
    ap.add_argument("--parsed", action="store_true", help="DGX 가벼운 처리 결과만 받아 들인다(5분 주기, 긴 반입과 따로)")
    ap.add_argument("--quick", action="store_true", help="DGX 훑기 없이 업로드 원본 올리기·그래프·색인만(문서함이 바뀌었을 때 1분 주기)")
    args = ap.parse_args()
    t0 = time.time()
    db = Database(Path(os.environ.get("ZZAIMY_PLATFORM_SQLITE_PATH") or ROOT / "data/platform/platform.db"))
    _apply_screen_settings(db)
    if no_source() and not (args.index or args.quick):
        print("원본 폴더·원본 서버가 정해지지 않아 건너뜁니다 — 개발 화면 「서버 설정」 의 원본 폴더", flush=True)
        return 0
    if args.parsed:
        import_parsed()
        return 0
    if args.index:
        return index_catchup(db)
    if args.quick:
        dirty = Path(db.path).parent / ".kg-dirty"
        if not dirty.exists():
            return post_if_changed(db, dirty=False)        # 남은 일 없음 — 그래프 입력 지문만 본다
        dirty.unlink()
        origins = {}
        led = ROOT / "data" / "platform" / "origins.jsonl"
        if led.is_file():
            for line in led.read_text(encoding="utf-8").splitlines():
                try:
                    o = json.loads(line)
                    origins[o["origin"]] = int(o["doc_id"])
                except (ValueError, KeyError):
                    continue
        if not no_source():
            push_uploads(db, origins, None)
        return post_if_changed(db)
    files = listing()
    for i, f in enumerate(files):
        f["id"] = i
        f["head"] = ""
    # 같은 파일 = 이름·크기·내용 지문이 같은 것(지문은 DGX 장부) — 이름·크기만 같고 내용이 다른 문서를 중복으로 빼지 않는다
    dd = mark_dups(files, fetch_facts())
    print(f"같은 파일 판정: 내용이 달라 중복 아님 {dd['split_by_content']} · 지문 몰라 이름·크기로 {dd['unknown_digest']}"
          f" · 실제 형식으로 본 확장자 없는 문서 {dd['real_ext']}", flush=True)
    docs = [f for f in files if not f["dup_of"]]
    cards = programs.build_cards(docs)
    res = {a.doc_id: a for a in programs.classify(docs, cards)}
    programs.inherit_by_folder(docs, [res[d["id"]] for d in docs])
    # 규칙이 확정하지 못한 파일은 폴더 검토 장부(에이전트·사람 판정)로 — 그래프(157)와 같은 장부
    reviews = programs.load_reviews(ROOT / "data" / "platform" / "class_review.jsonl")
    n_rev = programs.apply_reviews(docs, [res[d["id"]] for d in docs], reviews, cards)
    if n_rev:
        print(f"폴더 검토 판정 반영 {n_rev}건(장부 {len(reviews)}줄)", flush=True)
    # 연차·연도: 폴더 경로로 채우고, 외부 확인 장부의 사업 기간으로 환산, 기간 밖이면 확정하지 않음(보관 묶음이 사업 × 연도라서)
    ext = ROOT / "data" / "platform" / "kg_external.json"
    ledger = json.loads(ext.read_text(encoding="utf-8")) if ext.is_file() else {}
    link = programs.ledger_link(cards, ledger)
    cards = programs.merge_aliases(cards, link)
    programs.apply_display(cards, link)
    n_np = programs.apply_not_programs([res[d["id"]] for d in docs], cards, ledger, link)
    if n_np:
        print(f"외부 확인 「사업 아님」 {n_np}건 — 기관 일반 업무로", flush=True)
    names = {c.node_id: c.name for c in cards}
    st = programs.fill_period(docs, [res[d["id"]] for d in docs], link["periods"], link["spans"], link["aliases"], names)
    # 파일 이름·폴더로도 연차·연도를 못 정한 원본은 문서함 본문 첫머리의 표기(「N차년도」「2023학년도」)로 — 적힌 표기만, 그 뒤 환산·기간 검사를 다시
    origin_doc = {}
    led0 = ROOT / "data" / "platform" / "origins.jsonl"
    if led0.is_file():
        for line in led0.read_text(encoding="utf-8").splitlines():
            try:
                o = json.loads(line)
                origin_doc[o["origin"]] = int(o["doc_id"])
            except (ValueError, KeyError, TypeError):
                continue
    need = {origin_doc[d["rel"]]: res[d["id"]] for d in docs
            if d["rel"] in origin_doc and res[d["id"]].program and not res[d["id"]].year and not res[d["id"]].round}
    n_head = 0
    ids = list(need)
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        with db._conn() as conn:
            heads = conn.execute(f"SELECT id, SUBSTR(masked_text, 1, 800) FROM documents WHERE id IN ({','.join('?' * len(part))})",
                                 part).fetchall()
        for did, head in heads:
            a = need[int(did)]
            m = programs._ROUND.search(head or "")
            y = programs.body_year(head or "")        # 연혁(「1968년 개교」)·2000년 앞 연도는 거른다
            if m:
                a.round = int(m.group(1))
            if y:
                a.year, a.year_src = y, "head"
            if m or y:
                a.evidence = list(a.evidence) + ["본문 첫머리의 연차·연도 표기"]
                n_head += 1
    if n_head:
        print(f"본문 첫머리로 연차·연도 {n_head}건", flush=True)
    if n_head:
        # 본문 첫머리는 연혁(「2014년 LINC 선정」)도 담는다 — 그 연도가 사업 기간 밖이면 사업은 두고 연도만 버린다(경로보다 약한 근거)
        for a in need.values():
            span = link["periods"].get(a.program)
            if span and a.year and not (span[0] <= a.year <= (span[1] or 9999)):
                a.year = a.round = None
        programs.fill_period(docs, [res[d["id"]] for d in docs], link["periods"], link["spans"], link["aliases"], names)
    print(f"연차·연도 보정 {st}(사업 기간 {len(link['periods'])}개 · 같은 사업 합침 {link['aliases']})", flush=True)
    by_rel = {d["rel"]: res[d["id"]] for d in docs}
    rows = []
    for f in files:
        a = by_rel.get(f["dup_of"] or f["rel"])
        r = {k: f[k] for k in ("rel", "size", "mtime", "ext", "area", "dup_of")}
        if a is not None:
            # 보일 사업 이름은 카드 이름(장부 정식 이름이 있으면 그것, apply_display) — 분류 때 붙은 이름은 문서에 가장 많이 나온
            # 표기라 부서 이름(「○○사업단」)일 수 있다. 보관 묶음 이름이 이 값을 따른다(archive.program_project)
            r.update({"program": a.program, "program_name": names.get(a.program) or a.program_name if a.program else a.program_name,
                      "status": a.status, "kind": a.kind, "year": a.year, "round": a.round})
        rows.append(r)
    origins = {}
    led = ROOT / "data" / "platform" / "origins.jsonl"
    if led.is_file():
        for line in led.read_text(encoding="utf-8").splitlines():
            try:
                o = json.loads(line)
                origins[o["origin"]] = int(o["doc_id"])
            except (ValueError, KeyError):
                continue
    diff = {"added": [], "changed": [], "moved": [], "removed": [], "reclassified": 0}
    if args.dry:
        # 미리 보기 — 분류 규칙을 고쳤을 때 원본 장부의 사업이 어떻게 바뀌는지(쓰지 않는다)
        archive.ensure(db)
        with db._conn() as conn:
            cur = dict(conn.execute("SELECT rel, program FROM archive_files WHERE removed_at = ''").fetchall())
        moves = Counter((cur.get(r["rel"]) or "", r.get("program") or "") for r in rows if r["rel"] in cur)
        moves = {k: n for k, n in moves.items() if k[0] != k[1]}
        print(f"미리 보기: 사업이 바뀔 원본 {sum(moves.values())}건", flush=True)
        for (a, b), n in sorted(moves.items(), key=lambda t: -t[1])[:20]:
            print(f"  {n:6}  {a or '(없음)'} → {b or '(없음)'}", flush=True)
        with db._conn() as conn:
            when = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT rel, year, round FROM archive_files WHERE removed_at = ''").fetchall()}
        ymoves = Counter((when[r["rel"]], (r.get("year"), r.get("round"))) for r in rows if r["rel"] in when)
        ymoves = {k: n for k, n in ymoves.items() if k[0] != k[1]}
        print(f"미리 보기: 연도·연차가 바뀔 원본 {sum(ymoves.values())}건", flush=True)
        for ((y0, r0), (y1, r1)), n in sorted(ymoves.items(), key=lambda t: -t[1])[:20]:
            print(f"  {n:6}  {y0 or '-'}년·{r0 or '-'}차 → {y1 or '-'}년·{r1 or '-'}차", flush=True)
    if not args.dry:
        diff = archive.sync(db, rows, origins)
        n_fail = mark_new_failures(db, diff["added"])
        if n_fail:
            print(f"새로 들어온 원본 가운데 처리 실패 표시 {n_fail}건(실패 장부에 먼저 적힌 것)", flush=True)
        stamp = time.strftime("%Y-%m-%d %H:%M")
        with led.open("a", encoding="utf-8") as fh:
            for old, new, did in diff["moved"]:          # 옮긴 원본 — 문서 번호를 새 경로로 잇는다
                if did:
                    fh.write(json.dumps({"doc_id": did, "origin": new, "at": stamp, "moved_from": old}, ensure_ascii=False) + "\n")
                    origins[new] = did
        for rel, did in diff["removed"]:                   # 없어진 원본 — 문서는 두고 표시만
            if did:
                d = db.get_document(did) or {}
                note = (d.get("parse_note") or "")
                if "원본 없음" not in note:
                    db.update_document(did, parse_note=(note + f" · 원본 없음(DGX 에서 {stamp} 사라짐: {rel})").strip(" ·"))
    if not args.dry:
        got = archive.align_archived_projects(db)         # 과거 사업 보관 묶음 — 분류가 고쳐지면 따라간다
        if got["moved"] or got["removed_projects"]:
            print(f"과거 사업 보관 묶음 맞춤: 옮김 {got['moved']} · 빈 묶음 지움 {got['removed_projects']}", flush=True)
    print(f"원본 {len(files)} · 중복 제외 {len(docs)} · 사업 카드 {len(cards)} · 목록 {time.time() - t0:.0f}초 — "
          f"새로 {len(diff['added'])} · 바뀜 {len(diff['changed'])} · 옮김 {len(diff['moved'])} · 없어짐 {len(diff['removed'])} · "
          f"분류 바뀜 {diff['reclassified']}", flush=True)
    if not args.dry:
        mark("full", f"원본 {len(files)} · 새로 {len(diff['added'])} · 바뀜 {len(diff['changed'])} · 옮김 {len(diff['moved'])} · 없어짐 {len(diff['removed'])}")
    if args.ledger_only:
        return 0
    # 뼈대 고르기 — 161 과 같은 규칙(사업마다 갈래·연차·줄기별 최신판)
    sel = _sel()
    per_prog = defaultdict(list)
    for d in docs:
        a = by_rel[d["rel"]]
        if a.program:
            per_prog[a.program].append((d, a))
    chosen = []
    for pid, items in per_prog.items():
        if len(items) < args.min_files:
            continue
        card = next((c for c in cards if c.node_id == pid), None)
        surfaces = card.surfaces() if card else set()
        groups = defaultdict(list)
        for d, a in items:
            ext = d["ext"]
            if doc_formats.is_byproduct(d["rel"]):           # 웹 페이지 저장 자료·변환기 출력 — 본문 문서의 부속
                continue
            if a.kind not in sel.CORE or ext not in sel.DOC_RANK or sel.EVIDENCE.search(d["rel"]) or not sel.is_core(d, a.kind, surfaces):
                continue
            when = a.round or a.year or (programs._PATH_YEAR.findall(d["path"]) or [""])[-1]
            groups[(a.kind, str(when), sel.stem(d["filename"]))].append((d, a))
        for cands in groups.values():
            best = max(cands, key=lambda t: (sel.latest_key(t[0]), -sel.DOC_RANK[t[0]["ext"]]))
            chosen.append({"program": pid, "name": best[1].program_name, "kind": best[1].kind, "rel": best[0]["rel"]})
    new = [c for c in chosen if c["rel"] not in origins]
    # 내용이 바뀐 원본 중 문서함에 있는 것 — 같은 문서 번호로 다시 처리(164 의 update 목록)
    updates = [{"rel": rel, "doc_id": did} for rel, did in diff["changed"] if did]
    new.sort(key=lambda c: (PRI.get(c["kind"], 9), c["program"], c["rel"]))
    backlog = ROOT / "data" / "platform" / ".sync_backlog"      # 이번 회차가 상한에 걸려 남은 반입이 있으면 zz_sync 가 다음 1분에 바로 잇는다
    if args.dry:
        pass
    elif len(new) > args.max:
        backlog.write_text(str(len(new) - args.max))
    else:
        backlog.unlink(missing_ok=True)
    new = new[: args.max]
    print(f"뼈대 {len(chosen)} · 새로 {len(new)}(최대 {args.max})", flush=True)
    if not args.dry:
        push_uploads(db, origins, cards)
        import_parsed()
    if args.dry:
        return 0                                          # 훑어보기만 — 장부·그래프·색인을 쓰지 않는다
    if not (new or updates):
        return post_if_changed(db)
    by_prog = defaultdict(list)
    for c in new:
        by_prog[c["program"]].append(c)
    manifest = []
    for pid, items in by_prog.items():
        inbox = f"data/inbox/core/{pid.split(':', 1)[1]}"
        (ROOT / inbox).mkdir(parents=True, exist_ok=True)
        lst = ROOT / inbox / ".files-from"
        lst.write_text("\n".join(i["rel"] for i in items) + "\n", encoding="utf-8")
        subprocess.run(["rsync", "-e", RSH, "-a", "--files-from", str(lst), REMOTE + "./", str(ROOT / inbox) + "/"], check=False)
        manifest.append({"program": pid, "project": items[0]["name"][:80], "inbox": inbox, "files": [i["rel"] for i in items]})
        print(f"  받음 {items[0]['name'][:30]}: {len(items)}건", flush=True)
    if updates:
        inbox = "data/inbox/core/_updates"
        (ROOT / inbox).mkdir(parents=True, exist_ok=True)
        lst = ROOT / inbox / ".files-from"
        lst.write_text("\n".join(u["rel"] for u in updates) + "\n", encoding="utf-8")
        subprocess.run(["rsync", "-e", RSH, "-a", "--files-from", str(lst), REMOTE + "./", str(ROOT / inbox) + "/"], check=False)
        manifest.append({"program": "", "project": "", "inbox": inbox, "files": [], "updates": updates})
        print(f"  바뀐 원본 다시 처리: {len(updates)}건", flush=True)
    (ROOT / "data" / "inbox" / "core" / "sync_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    rc = subprocess.call([sys.executable, str(ROOT / "scripts" / "164_sync_apply.py")], cwd=ROOT)
    post_if_changed(db)                                  # 164 가 이미 지었으면 표시만 맞춘다
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
