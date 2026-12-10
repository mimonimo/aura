"""구글 드라이브 원천 — 읽기 전용으로 폴더의 문서를 가져와 공유 폴더(NAS)와 같은 반입 경로를 태운다.

1단계(ADR-0028): 드라이브에는 아무것도 쓰지 않는다. 목록·내려받기·내보내기(구글 독스 → docx,
시트 → xlsx, 프레젠테이션 → pdf)만 한다. 가져온 파일은 로컬 inbox 로 들어가 업로드와 같은 처리(마스킹 → 조각 → 색인)를 받는다.

인증은 담당자가 자기 구글 계정으로 한 번 허용하는 OAuth 2.0 이다. 클라이언트 ID·비밀은 관리자가 화면에서 넣고
`data/platform/gdrive_oauth.json`(0600)에, 계정별 갱신 토큰은 `gdrive_tokens.json`(0600)에 둔다. 값은 화면에 되돌려 보이지 않는다.
허용 범위(SCOPES)는 지금 읽기 전용 하나다. 2단계(독스 편집·댓글)는 범위를 넓히고 다시 허용받는다.

구글 클라이언트 라이브러리 없이 httpx 로 REST 를 직접 부른다 — 의존성을 늘리지 않고 오프라인 VM 에 설치할 것이 없다.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlencode

# drive.readonly: 폴더 목록·내려받기(1단계). documents: 문서 작업 화면에서 같은 문서를 읽고 고치기(2단계, ADR-0029).
# drive.file: 이 앱이 만든 폴더·문서만 만들고 고친다(에이전트가 작업 문서를 자동으로 준비, gdrive_files).
SCOPES = ["https://www.googleapis.com/auth/drive.readonly", "https://www.googleapis.com/auth/documents",
          "https://www.googleapis.com/auth/drive.file"]
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3"
USERINFO = "https://www.googleapis.com/oauth2/v2/userinfo"
FOLDER = "application/vnd.google-apps.folder"
# 구글 고유 형식 → 내보내기 형식과 확장자. 그 밖의 구글 형식(그림·폼·사이트)은 건너뛴다.
EXPORTS = {
    "application/vnd.google-apps.document": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    "application/vnd.google-apps.spreadsheet": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
    "application/vnd.google-apps.presentation": ("application/pdf", ".pdf"),
}
FIELDS = "nextPageToken,files(id,name,mimeType,size,modifiedTime)"
_lock = threading.Lock()
_pending_states: dict[str, float] = {}


def _data_dir() -> Path:
    return Path(os.environ.get("ZZAIMY_DATA_DIR", "data/platform"))


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, path)
    path.chmod(0o600)


# ---------------- 클라이언트(앱) 설정 ----------------

def client_config() -> dict:
    return _read(_data_dir() / "gdrive_oauth.json", {})


def set_client(client_id: str, client_secret: str) -> None:
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id.endswith(".apps.googleusercontent.com"):
        raise ValueError("클라이언트 ID 는 '….apps.googleusercontent.com' 이어야 합니다")
    if not client_secret:
        raise ValueError("클라이언트 비밀을 적어 주세요")
    with _lock:
        keep = {k: v for k, v in client_config().items() if k == "domain"}      # 앱을 바꿔도 허용 도메인은 유지
        _write(_data_dir() / "gdrive_oauth.json", {"client_id": client_id, "client_secret": client_secret,
                                                   "set_at": time.strftime("%Y-%m-%d %H:%M"), **keep})


def configured() -> bool:
    c = client_config()
    return bool(c.get("client_id") and c.get("client_secret"))


def public_status() -> dict:
    """화면에 보여 줄 상태 — 비밀값 없이."""
    c = client_config()
    cid = c.get("client_id", "")
    return {"configured": configured(), "client_id_hint": (cid[:12] + "…") if cid else "",
            "set_at": c.get("set_at", ""), "accounts": list_accounts(), "scopes": SCOPES, "domain": allowed_domain()}


# ---------------- 계정 토큰 ----------------

def _tokens() -> dict:
    return _read(_data_dir() / "gdrive_tokens.json", {})


_ACCOUNTS_SEEN: list = [(None, ())]          # [(파일 열쇠, 줄들)] — 한 칸을 통째로 바꿔 스레드가 열쇠·값을 엇갈려 읽지 않게


def list_accounts() -> list[dict]:
    """허용된 계정 목록 — 토큰 파일이 그대로(경로·inode·수정 시각·크기)면 앞서 읽은 것을 쓴다. 계정 화면은 사람마다
    account_for·has_docs_scope 를 불러 이 목록을 수천 번 읽었다(사용자 120·계정 40 에서 파일 읽기 5천 번, 0.5초). 저장(_write)은
    os.replace 라 바뀌면 열쇠가 달라진다. 돌려주는 줄은 늘 새 dict 라 받은 쪽이 고쳐도 기억한 값은 그대로."""
    p = _data_dir() / "gdrive_tokens.json"
    try:
        s = p.stat()
        key = (os.path.abspath(p), s.st_ino, s.st_mtime_ns, s.st_size)
    except OSError:
        key = None
    seen_key, rows = _ACCOUNTS_SEEN[0]
    if key is None or seen_key != key:
        rows = tuple((k, v.get("granted_at", ""), tuple(v.get("scopes", []) or ())) for k, v in sorted(_tokens().items()))
        _ACCOUNTS_SEEN[0] = (key, rows)
    return [{"email": k, "granted_at": g, "scopes": list(sc)} for k, g, sc in rows]


def revoke(email: str) -> None:
    with _lock:
        t = _tokens()
        t.pop(email, None)
        _write(_data_dir() / "gdrive_tokens.json", t)


_DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def allowed_domain() -> str:
    """허용할 구글 계정 도메인 — 교내 워크스페이스 계정(ync.ac.kr)만 쓴다.
    화면(원천 관리 → Google 앱 설정)에서 저장한 값이 먼저, 없으면 ZZAIMY_GOOGLE_DOMAIN, 그것도 없으면 ync.ac.kr. 빈 값으로 저장하면 제한 없음."""
    c = client_config()
    if "domain" in c:
        return str(c["domain"]).strip().lower()
    return os.environ.get("ZZAIMY_GOOGLE_DOMAIN", "ync.ac.kr").strip().lower()


def set_domain(domain: str) -> str:
    """허용 도메인을 저장한다('@' 뒤 부분만, 빈 값은 제한 해제). 이미 연결된 다른 도메인 계정은 그대로 두고 화면에 표시만 한다."""
    d = domain.strip().lower().lstrip("@")
    if d and not _DOMAIN_RE.match(d):
        raise ValueError("도메인은 'ync.ac.kr' 처럼 적어 주세요")
    with _lock:
        c = client_config()
        c["domain"] = d
        _write(_data_dir() / "gdrive_oauth.json", c)
    return d


def auth_url(redirect_uri: str, user: str = "", purpose: str = "", select_account: bool = False) -> str:
    """담당자를 구글 허용 화면으로 보낸다. state 는 되돌아올 때 대조한다(10분) — 허용을 시작한 플랫폼 계정(user)과 함께 적어,
    다른 사람이 시작한 허용의 되돌아오는 주소를 내 브라우저가 열어도 내 계정에 남의 구글 계정이 묶이지 않게 한다.
    purpose: 무엇을 위한 허용인지(빈 값 = 본인 계정, 「dept:<부서>」 = 부서 드라이브 계정) — state 와 함께 서버에만 둔다.
    select_account: 구글 계정 고르기 화면을 꼭 띄운다(브라우저에 로그인된 본인 계정이 저절로 쓰이지 않게)."""
    c = client_config()
    if not configured():
        raise ValueError("구글 클라이언트 ID·비밀이 아직 없습니다")
    state = secrets.token_urlsafe(24)
    with _lock:
        now = time.time()
        for k in [k for k, v in _pending_states.items() if now - (v[0] if isinstance(v, tuple) else v) > 600]:
            _pending_states.pop(k, None)
        _pending_states[state] = (now, user or "", purpose or "")
    q = {"client_id": c["client_id"], "redirect_uri": redirect_uri, "response_type": "code",
         "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "select_account consent" if select_account else "consent",
         "state": state,
         "include_granted_scopes": "true"}
    if allowed_domain():
        q["hd"] = allowed_domain()                   # 구글 계정 고르기 화면에 이 도메인 계정만 보인다(안내일 뿐, 검사는 exchange_code)
    return f"{AUTH_URL}?{urlencode(q)}"


def state_purpose(state: str) -> str:
    """되돌아온 state 가 무엇을 위한 허용이었는지(소비하지 않고 본다) — 모르는 state 는 빈 값. 대조는 exchange_code 가 한다."""
    with _lock:
        got = _pending_states.get(state or "")
    return got[2] if isinstance(got, tuple) and len(got) > 2 else ""


def _http():
    import httpx

    # 큰 독스(95쪽·표 120여 개 급)는 documents.get 에 30초가 넘게 걸린다 — 읽기 제한을 넉넉히
    return httpx.Client(timeout=httpx.Timeout(180, connect=30))


def exchange_code(code: str, state: str, redirect_uri: str, http=None, user: str = "", purpose: str | None = None) -> str:
    """허용 화면에서 돌아온 코드를 토큰으로 바꾸고 계정(이메일) 아래에 보관한다. 돌려주는 것은 이메일.
    state 는 허용을 시작한 그 플랫폼 계정(user)이 돌아왔을 때만 받는다."""
    with _lock:
        got = _pending_states.pop(state, None)
    if got is None:
        raise ValueError("허용 요청이 만료됐거나 일치하지 않습니다. 다시 시도해 주세요")
    started_by = got[1] if isinstance(got, tuple) else ""
    if started_by != (user or ""):
        raise ValueError("허용을 시작한 계정과 지금 로그인한 계정이 다릅니다. 본인 계정으로 로그인한 채 다시 연결해 주세요")
    if purpose is not None and (got[2] if isinstance(got, tuple) and len(got) > 2 else "") != purpose:
        raise ValueError("허용 요청이 일치하지 않습니다. 다시 시도해 주세요")
    c = client_config()
    http = http or _http()
    r = http.post(TOKEN_URL, data={"code": code, "client_id": c["client_id"], "client_secret": c["client_secret"],
                                   "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
    if r.status_code != 200:
        raise ValueError(f"토큰 교환 실패({r.status_code}): {r.text[:160]}")
    tok = r.json()
    if not tok.get("refresh_token"):
        raise ValueError("갱신 토큰이 오지 않았습니다. 구글 계정 설정에서 이 앱의 접근 권한을 지우고 다시 허용해 주세요")
    email = _whoami(tok["access_token"], http) or f"account-{secrets.token_hex(3)}"
    dom = allowed_domain()
    if dom and not email.lower().endswith("@" + dom):
        # 받은 토큰은 보관하지 않고 구글 쪽 허용도 거둔다 — 교외 계정으로 문서가 만들어지지 않게
        http.post("https://oauth2.googleapis.com/revoke", params={"token": tok["refresh_token"]})
        raise ValueError(f"{dom} 계정만 씁니다. 학교 구글 계정으로 다시 허용해 주세요 (받은 계정: {email})")
    with _lock:
        t = _tokens()
        t[email] = {"refresh_token": tok["refresh_token"], "access_token": tok.get("access_token", ""),
                    "expires_at": time.time() + int(tok.get("expires_in", 0)) - 60,
                    "scopes": (tok.get("scope") or " ".join(SCOPES)).split(),
                    "granted_at": time.strftime("%Y-%m-%d %H:%M")}
        _write(_data_dir() / "gdrive_tokens.json", t)
    return email


def _whoami(token: str, http) -> str:
    """토큰 주인의 이메일 — 허용 범위에 이메일 조회가 없어도 드라이브 계정 정보(about.user)로 안다."""
    h = {"Authorization": f"Bearer {token}"}
    try:
        r = http.get(f"{API}/about", headers=h, params={"fields": "user(emailAddress)"})
        if r.status_code == 200 and (r.json().get("user") or {}).get("emailAddress"):
            return r.json()["user"]["emailAddress"]
        u = http.get(USERINFO, headers=h)
        if u.status_code == 200 and u.json().get("email"):
            return u.json()["email"]
    except Exception:
        pass
    return ""


def relabel_accounts(http=None) -> list[tuple[str, str]]:
    """'account-…' 로 저장된 계정을 실제 이메일로 바꾼다(허용 직후 이메일을 못 받았던 것). 돌려주는 것은 (전, 후) 목록."""
    http = http or _http()
    changed: list[tuple[str, str]] = []
    for key in [k for k in _tokens() if k.startswith("account-")]:
        try:
            email = _whoami(access_token(key, http), http)
        except ValueError:
            continue
        if email and email != key:
            with _lock:
                t = _tokens()
                t[email] = t.pop(key)
                _write(_data_dir() / "gdrive_tokens.json", t)
            changed.append((key, email))
    return changed


def access_token(email: str, http=None) -> str:
    """계정의 접근 토큰 — 만료됐으면 갱신 토큰으로 새로 받는다."""
    t = _tokens()
    acc = t.get(email)
    if not acc:
        raise ValueError(f"허용된 구글 계정이 아닙니다: {email or '(없음)'}. 먼저 계정 허용을 해 주세요")
    if acc.get("access_token") and time.time() < float(acc.get("expires_at", 0)):
        return acc["access_token"]
    c = client_config()
    http = http or _http()
    r = http.post(TOKEN_URL, data={"refresh_token": acc["refresh_token"], "client_id": c.get("client_id", ""),
                                   "client_secret": c.get("client_secret", ""), "grant_type": "refresh_token"})
    if r.status_code != 200:
        raise ValueError(f"토큰 갱신 실패({r.status_code}). 계정 허용을 다시 해 주세요")
    tok = r.json()
    with _lock:
        t = _tokens()
        t.setdefault(email, acc).update(access_token=tok["access_token"],
                                        expires_at=time.time() + int(tok.get("expires_in", 3600)) - 60)
        _write(_data_dir() / "gdrive_tokens.json", t)
    return tok["access_token"]


# ---------------- 드라이브 읽기 (check · walk · read · listdir) ----------------

_FOLDER_URL = re.compile(r"folders/([A-Za-z0-9_-]{4,})")
_FILE_URL = re.compile(r"/d/([A-Za-z0-9_-]{4,})")


def folder_id(root: str) -> str:
    """폴더 ID 또는 드라이브 URL → 폴더 ID. 'root' 는 내 드라이브 최상위."""
    s = (root or "").strip()
    m = _FOLDER_URL.search(s) or _FILE_URL.search(s)
    if m:
        return m.group(1)
    if "?" in s or "/" in s:
        raise ValueError("드라이브 폴더 주소(…/folders/ID) 또는 폴더 ID 를 적어 주세요")
    return s or "root"


def _mtime(iso: str) -> float:
    try:
        return time.mktime(time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except (ValueError, TypeError):
        return 0.0


class GDriveBackend:
    """드라이브 폴더 하나 — 읽기 전용. 상대 경로는 폴더 이름 경로이고 구글 형식 파일은 내보내기 확장자를 붙여 이름 짓는다."""

    def __init__(self, root: str, account: str = "", http=None):
        self.folder = folder_id(root)
        self.account = (account or "").strip()
        self._http = http
        self._ids: dict[str, tuple[str, str]] = {}      # 상대 경로 → (파일 id, 구글 형식)

    def _client(self):
        if self._http is None:
            self._http = _http()
        return self._http

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {access_token(self.account, self._client())}"}

    def _get(self, url: str, **params):
        r = self._client().get(url, headers=self._headers(), params=params)
        if r.status_code == 401:
            raise PermissionError("구글 접근 권한이 없습니다. 계정 허용을 다시 해 주세요")
        if r.status_code == 404:
            raise FileNotFoundError("드라이브에서 폴더나 파일을 찾지 못했습니다. 공유 여부와 ID 를 확인해 주세요")
        if r.status_code != 200:
            raise RuntimeError(f"드라이브 응답 {r.status_code}: {r.text[:120]}")
        return r

    def check(self) -> None:
        if not self.account:
            raise ValueError("허용한 구글 계정을 골라 주세요")
        self._get(f"{API}/files/{self.folder}", fields="id,name,mimeType", supportsAllDrives="true")

    def _children(self, fid: str) -> list[dict]:
        out: list[dict] = []
        token = None
        while True:
            params = {"q": f"'{fid}' in parents and trashed = false", "fields": FIELDS, "pageSize": 200,
                      "supportsAllDrives": "true", "includeItemsFromAllDrives": "true", "orderBy": "name"}
            if token:
                params["pageToken"] = token
            data = self._get(f"{API}/files", **params).json()
            out.extend(data.get("files", []))
            token = data.get("nextPageToken")
            if not token:
                return out

    @staticmethod
    def _entry_name(f: dict) -> str | None:
        mime = f.get("mimeType", "")
        if mime == FOLDER:
            return None
        if mime.startswith("application/vnd.google-apps."):
            exp = EXPORTS.get(mime)
            if not exp:
                return None            # 그림·폼·사이트 같은 것은 문서가 아니다
            name = f["name"]
            return name if name.lower().endswith(exp[1]) else name + exp[1]
        return f["name"]

    def walk(self, recursive: bool = True) -> Iterator[tuple[str, int, float]]:
        stack = [(self.folder, "")]
        while stack:
            fid, prefix = stack.pop()
            for f in self._children(fid):
                if f.get("name", "").startswith((".", "~$")):
                    continue
                if f.get("mimeType") == FOLDER:
                    if recursive:
                        stack.append((f["id"], f"{prefix}{f['name']}/"))
                    continue
                name = self._entry_name(f)
                if not name:
                    continue
                rel = prefix + name
                self._ids[rel] = (f["id"], f.get("mimeType", ""))
                yield rel, int(f.get("size") or 0), _mtime(f.get("modifiedTime", ""))

    def listdir(self, rel: str = "") -> tuple[list[dict], list[tuple[str, int, float]]]:
        fid = self._resolve_folder(rel)
        dirs, files = [], []
        for f in self._children(fid):
            if f.get("name", "").startswith((".", "~$")):
                continue
            if f.get("mimeType") == FOLDER:
                dirs.append({"name": f["name"]})
                continue
            name = self._entry_name(f)
            if name:
                self._ids[(rel + "/" if rel else "") + name] = (f["id"], f.get("mimeType", ""))
                files.append((name, int(f.get("size") or 0), _mtime(f.get("modifiedTime", ""))))
        return dirs, files

    def _resolve_folder(self, rel: str) -> str:
        fid = self.folder
        for part in [p for p in (rel or "").split("/") if p]:
            hit = next((f for f in self._children(fid) if f.get("mimeType") == FOLDER and f.get("name") == part), None)
            if not hit:
                raise FileNotFoundError(f"폴더가 없습니다: {rel}")
            fid = hit["id"]
        return fid

    def read(self, rel: str) -> bytes:
        if rel not in self._ids:
            folder, _, name = rel.rpartition("/")
            self.listdir(folder)
        if rel not in self._ids:
            raise FileNotFoundError(f"파일이 없습니다: {rel}")
        fid, mime = self._ids[rel]
        if mime.startswith("application/vnd.google-apps."):
            exp = EXPORTS[mime]
            return self._get(f"{API}/files/{fid}/export", mimeType=exp[0]).content
        return self._get(f"{API}/files/{fid}", alt="media", supportsAllDrives="true").content
