#!/bin/bash
# Watcher evento-driven: dispara Dev Senior no instante em que RDDUPRT_FIM aparecer no container rdd-205146
CONT=rdd-205146
KEY=/var/lib/paperclip/.ssh/lxc109-root_ed25519
while true; do
  FIN=
  if [ "" != "" ] && [ "" -gt 0 ] 2>/dev/null; then
    curl -s -X POST http://127.0.0.1:3100/api/agents/8d9f3cc1-6f9a-48a2-8827-b6ca8852b723/wakeup       -H "Authorization: Bearer pcp_board_REDACTED"       -H "Content-Type: application/json"       -d "{\"reason\":\"monitor_event\",\"payload\":{\"issueId\":\"0b1e5f94-5b58-4458-8abc-82a675168784\",\"event\":\"RDDUPRT_FIM detectado - batch concluido, prosseguir para validacao final e entrega\"}}" > /tmp/watch-rdduprt-fired.log 2>&1
    echo "2026-12-03T22:29:55Z FIRED" >> /tmp/watch-rdduprt.log
    exit 0
  fi
  # container morreu sem FIM? dispara tambem (falha precisa de acao)
  RUNNING=
  if [ "" = "false" ]; then
    curl -s -X POST http://127.0.0.1:3100/api/agents/8d9f3cc1-6f9a-48a2-8827-b6ca8852b723/wakeup       -H "Authorization: Bearer pcp_board_REDACTED"       -H "Content-Type: application/json"       -d "{\"reason\":\"monitor_event\",\"payload\":{\"issueId\":\"0b1e5f94-5b58-4458-8abc-82a675168784\",\"event\":\"container  PAROU sem RDDUPRT_FIM - investigar exit\"}}" > /tmp/watch-rdduprt-fired.log 2>&1
    echo "2026-12-03T22:29:55Z FIRED-STOPPED" >> /tmp/watch-rdduprt.log
    exit 0
  fi
  sleep 60
done
