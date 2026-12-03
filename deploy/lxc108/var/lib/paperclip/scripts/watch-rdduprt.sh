#!/bin/bash
# Watcher evento-driven: dispara Dev Senior quando o batch RDDUPRT terminar (FIM no log ou container parar).
# ponytail: vigia qualquer container rdd-*; se houver mais de um, olha o mais recente.
KEY=/var/lib/paperclip/.ssh/lxc109-root_ed25519
SSH="ssh -i $KEY -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=no root@192.168.2.109"
fire() {
  curl -s -X POST http://127.0.0.1:3100/api/agents/8d9f3cc1-6f9a-48a2-8827-b6ca8852b723/wakeup \
    -H "Authorization: Bearer pcp_board_REDACTED" \
    -H "Content-Type: application/json" \
    -d "{\"reason\":\"monitor_event\",\"payload\":{\"issueId\":\"0b1e5f94-5b58-4458-8abc-82a675168784\",\"event\":\"$1\"}}" > /tmp/watch-rdduprt-fired.log 2>&1
  echo "$(date -u +%FT%TZ) FIRED $1" >> /tmp/watch-rdduprt.log
  exit 0
}
while true; do
  CONT=$($SSH "docker ps --format '{{.Names}}' | grep '^rdd-' | head -1" 2>/dev/null)
  if [ -z "$CONT" ]; then
    fire "nenhum container rdd-* ativo no LXC109 - batch encerrado (completou ou morreu); validar artefatos persistentes e concluir"
  fi
  FIN=$($SSH "docker logs $CONT 2>&1 | grep -c RDDUPRT_FIM" 2>/dev/null)
  if [ -n "$FIN" ] && [ "$FIN" -gt 0 ] 2>/dev/null; then
    fire "RDDUPRT_FIM detectado em $CONT - batch concluido; validar erro=0/duplicidade=0 e prosseguir para entrega"
  fi
  sleep 60
done
