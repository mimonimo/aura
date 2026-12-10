# 앞단 nginx(HTTP/2) 적용 순서

앱 서버는 HTTP/1.1 뿐이라 브라우저가 한 출처에 연결 6개를 다 쓰면 화면 이동이 줄을 선다(12-10 측정: 접속자 둘 다 6개가 꽉 참, 탭 이동 5초 이상).
nginx 가 443 에서 TLS·HTTP/2 를 받고 앱은 127.0.0.1:7860 에서 평문으로 받게 바꾼다. sudo 가 필요한 단계는 관리자가 한다.

1. 설정 놓기(관리자, sudo)

       sudo cp deploy/nginx/aura-https.conf /etc/nginx/sites-available/aura-https
       sudo sed -i "s#@CERT@#<인증서 경로>#; s#@KEY@#<키 경로>#" /etc/nginx/sites-available/aura-https
       sudo ln -s /etc/nginx/sites-available/aura-https /etc/nginx/sites-enabled/aura-https
       sudo nginx -t

   인증서·키 경로는 지금 앱이 쓰는 것(.env.local 의 ZZAIMY_TLS_CERT·ZZAIMY_TLS_KEY)과 같다. nginx 가 읽을 수 있게 권한을 확인한다.
   80 번은 이 설정이 받아 모두 https 로 넘긴다(옛 도구 사이트 zzaimy-tools 는 지운다 — 아래 다시 읽히기 참고).

2. 앱을 내부 포트로(운영 계정)

   .env.local 을 백업한 뒤 ZZAIMY_HOST=127.0.0.1, ZZAIMY_PORT=7860, ZZAIMY_BEHIND_PROXY=1 로 바꾸고 `systemctl --user restart aura`.
   이 순간부터 443 이 비므로 바로 3 을 한다(그사이 잠깐 접속이 안 된다).

3. nginx 켜기(관리자, sudo)

       sudo systemctl reload nginx

4. 확인

       curl -sk -o /dev/null -w "%{http_version}\n" https://<서버>/login     # 2 가 나오면 HTTP/2

되돌리기: .env.local 백업으로 돌리고 앱 재시작, `sudo rm /etc/nginx/sites-enabled/aura-https && sudo systemctl reload nginx`.

## 설정 바꾼 뒤 다시 읽히기(12-10 압축·보안 헤더 더함)

    cd ~/aura && sudo bash -c '
    mkdir -p /root/nginx-bak && cp -a /etc/nginx/sites-available /root/nginx-bak/sites-available.$(date +%m%d%H%M) &&
    rm -f /etc/nginx/sites-enabled/zzaimy-tools &&
    sed "s#@CERT@#/home/aura/aura/data/platform/certs/cert.pem#; s#@KEY@#/home/aura/aura/data/platform/certs/key.pem#" deploy/nginx/aura-https.conf > /etc/nginx/sites-available/aura-https &&
    nginx -t && systemctl reload nginx && echo 다시 읽음'

reload 는 접속을 끊지 않는다. 12-10 부터 80 번은 https 로 넘기고, TensorBoard 는 https://서버/tb/ 에서 개발자 로그인 뒤에만 열린다. HSTS(Strict-Transport-Security)는 정식 인증서를 붙인 뒤에도 그대로 둔다.
