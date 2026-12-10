"""웹 기안기 단독 설치본 — AURA 의 문서함·기안기 편집·칸 단위 공동 편집·에이전트 편집 도구·MCP 만 따로 띄운다.

한컴 웹기안기(webhwpctrl) 파일은 담지 않는다. 설치하는 기관이 사용 허가를 받은 한컴 웹기안기 서버 주소를 설정에 적는다.
설계: docs/design/webhwp-standalone.md. 실행: python -m zzaimy.webhwp_standalone --data <저장 폴더>
"""
from zzaimy.webhwp_standalone.app import create_app

__all__ = ["create_app"]
