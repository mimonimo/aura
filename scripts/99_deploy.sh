#!/bin/bash
# 운영 VM 배포 — 정본은 깃허브 하나다. VM 은 원격에서 받아 그 상태 그대로 돌린다.
#
# 왜 바꿨나(2026-09-20): 예전에는 맥 → VM rsync 로 파일만 밀고, 깃 이력은 VM 에만 쌓았다.
# 정본이 두 곳으로 갈라져 "무엇이 원본인지" 매번 확인해야 했고, 실행 중 스크립트를 덮어써
# 사고도 났다. VM 이 외부로 나갈 수 있게 되면서(9/17 개방) 깃 기반으로 통일한다.
#
# 흐름:  맥에서 고친다 → 커밋·푸시 → 이 스크립트가 VM 에서 받아 재시작한다.
# 데이터(`data/`)와 `.env.local` 은 원래 깃에 없다 — VM 것이 그대로 남는다.
#
# 사용:
#   bash scripts/99_deploy.sh              # 받아서 적용만
#   bash scripts/99_deploy.sh --restart    # 적용 후 서비스 재시작·확인
set -euo pipefail
cd "$(dirname "$0")/.."

. scripts/_hosts.sh; need_host ZZAIMY_VM_SSH; HOST=$ZZAIMY_VM_SSH   # 접속 정보는 configs/hosts.env
BRANCH="${BRANCH:-main}"

# 1) 배포는 '푸시한 커밋'만 나간다. 작업 트리에 미커밋 변경이 있어도 그건 나가지 않으므로
#    멈추지 않고 알리기만 한다 — 같은 트리에서 다른 사람(Codex)이 작업 중일 수 있다.
if [ -n "$(git status --porcelain)" ]; then
  echo "알림: 커밋하지 않은 변경이 있습니다(배포에는 포함되지 않습니다):" >&2
  git status --short | head -10 >&2
fi
LOCAL=$(git rev-parse HEAD)
if ! git merge-base --is-ancestor "$LOCAL" "origin/$BRANCH" 2>/dev/null; then
  echo "현재 커밋이 origin/$BRANCH 에 없습니다. 먼저 push 하십시오 (git push origin $BRANCH)." >&2
  exit 2
fi

# 2) VM 에서 받아 그 커밋으로 맞춘다. VM 에서 직접 고친 것이 있으면 멈춘다(덮어쓰지 않는다)
# 연결이 끊기면(맥 잠자기·VPN) 30분 넘게 매달리던 것(12-10) — 15초마다 확인, 4번 답이 없으면 끊는다
SSH_OPTS="-o BatchMode=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=4 -o ConnectTimeout=20"
ssh $SSH_OPTS "$HOST" "cd ~/zzaimy-capstone && \
  if [ -n \"\$(git status --porcelain)\" ]; then \
    echo 'VM 에 커밋하지 않은 변경이 있습니다 — 확인 후 다시 배포하십시오:' >&2; \
    git status --short | head -10 >&2; exit 3; \
  fi; \
  git fetch --prune -q origin && git checkout -q -B $BRANCH $LOCAL && \
  echo \"VM 적용: \$(git log --oneline -1)\""

if [ "${1:-}" = "--restart" ]; then
  # 담당자 요청(모델 호출)이 돌고 있으면 끝날 때까지 기다린다 — 재시작이 문서 작성 도중의 요청을 끊어 「서버가 죽은」 것처럼 보였다(11-10).
  # 앱이 3초마다 남기는 data/platform/.busy.json 을 읽는다. 마지막 호출 뒤 90초 조용하면 진행. 최대 DEPLOY_WAIT_MAX 초(기본 1800) — 넘으면 재시작하지 않고 멈춘다. FORCE=1 이면 기다리지 않는다
  ssh $SSH_OPTS "$HOST" "
    f=~/zzaimy-capstone/data/platform/.busy.json; max=${DEPLOY_WAIT_MAX:-1800}; t=0
    while [ \"${FORCE:-0}\" != 1 ] && [ -f \$f ] && [ \$t -lt \$max ]; do
      st=\$(python3 -c \"import json,time;d=json.load(open('\$f'));q=d['running']+d['waiting'];idle=time.time()-d['last_active'];fresh=time.time()-d['at']<30;print('busy' if fresh and (q or idle<90) else 'idle', q, int(idle))\" 2>/dev/null || echo idle)
      set -- \$st; [ \"\$1\" = idle ] && break
      echo \"진행 중인 요청이 있어 재시작을 기다립니다(모델 호출 \$2건, 마지막 호출 \$3초 전, \${t}초째)\"
      sleep 15; t=\$((t+15))
    done
    [ \$t -ge \$max ] && [ \"${FORCE:-0}\" != 1 ] && exit 3
    exit 0" || {
    # 기다리는 한도가 지나도 요청이 이어지면 재시작하지 않는다 — 한도가 지나면 그대로 재시작해 문서 작성 중인 요청을 끊었다(11-19 특성화 70번).
    # 코드는 이미 올라가 있으니 빈틈이 생길 때 다시 --restart 하거나, 끊어도 되면 FORCE=1 로
    echo "요청이 ${DEPLOY_WAIT_MAX:-1800}초 넘게 이어져 재시작하지 않았습니다. 코드는 VM 에 올라가 있습니다 — 빈틈에 다시 --restart 하세요."
    exit 1
  }
  ssh $SSH_OPTS "$HOST" '
    systemctl --user restart zzaimy.service
    # 시작이 길어질 때가 있다 — 배포 직후 첫 컴파일이 반입·그래프 재구축과 겹치면 90초 넘음(10/4 실측). 평소 8초. 120초까지 기다린다
    for i in $(seq 1 40); do
      code=$(curl -sk -o /dev/null -w "%{http_code}" https://localhost/login)
      [ "$code" = 200 ] && break
      sleep 3
    done
    echo "로그인 페이지: $code (약 $((i * 3))초)"
    [ "$code" = 200 ]'
fi
