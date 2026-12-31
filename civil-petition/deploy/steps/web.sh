# Apache httpd 2.4 event MPM, mod_proxy_balancer(설계 §2-3 웹).
place_files web
a2enmod -q proxy proxy_http proxy_balancer lbmethod_byrequests slotmem_shm headers >/dev/null
a2dissite -q 000-default >/dev/null || true
a2ensite -q petition >/dev/null
apache2ctl configtest
# 작업자 상한 틀(mods-available/mpm_event.conf)은 event MPM 이 켜져 있을 때만 읽힌다. grep -q 를 쓰지 않는다(pipefail 에서 앞 명령이 SIGPIPE 로 끝날 수 있다).
apache2ctl -M 2>/dev/null | grep -w mpm_event_module >/dev/null || fail "apache2 MPM 이 event 가 아님"
restart_enabled apache2
# 막 다시 띄운 apache2 가 답할 때까지 다시 읽는다(settle, lib.sh).
settle "$SETTLE_SEC" "$SETTLE_EVERY" "정적 첫 화면 응답 없음" curl -fsS -m 5 -o /dev/null "http://127.0.0.1:${WEB_PORT}/"
log "web ok"
