"""실행: python -m zzaimy.webhwp_standalone --data <저장 폴더> [--editor-url http://기안기서버:8090] [--host 127.0.0.1] [--port 7870]"""
from __future__ import annotations

import argparse
import sys


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m zzaimy.webhwp_standalone", description="웹 기안기 단독 앱")
    p.add_argument("--data", required=True, help="저장 폴더(문서·설정·계정·DB)")
    p.add_argument("--editor-url", default=None, help="한컴 웹기안기 서버 주소(설치 기관이 사용 허가를 받은 서버)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=7870)
    a = p.parse_args(argv)
    from zzaimy.webhwp_standalone.app import create_app
    app = create_app(a.data, editor_url=a.editor_url)
    if app.state.first_admin_password:
        # 처음 한 번 — 관리자 계정 admin 의 임시 비밀번호. 로그인한 뒤 설정에서 바꾼다
        print(f"관리자 계정 admin 을 만들었습니다. 임시 비밀번호: {app.state.first_admin_password}", file=sys.stderr)
    import uvicorn
    uvicorn.run(app, host=a.host, port=a.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
