#!/bin/bash
# homelab-sentinela — devolve o homelab ao normal sozinho, sem depender do que conserta.
# Roda a cada 2 min (homelab-sentinela.timer). Receita em ordem, C1..C8; ver LEIA-ME.md.
# Detecta sem pmxcfs/pct (systemctl, ip, lxc-ls); pct só depois de C2 ok.
# Pausa: existir $ETC/pausa -> só observa e registra. $ETC/ignorar: um CT ou "CT:servico" por linha.

ETC=${SENTINELA_ETC:-/etc/homelab-sentinela}
STATE=${SENTINELA_STATE:-/var/lib/homelab-sentinela}
HOSTS=${SENTINELA_HOSTS:-/etc/hosts}
PVE_LXC=${SENTINELA_PVE_LXC:-/etc/pve/lxc}
LOG=${SENTINELA_LOG:-/var/log/homelab-sentinela.log}
LOCK=${SENTINELA_LOCK:-/run/homelab-sentinela.lock}
UPTIME_FILE=${SENTINELA_UPTIME:-/proc/uptime}
LOCKS_BACKUP=${SENTINELA_LOCKS_BACKUP:-/run/vzdump.lock /run/backup-blu-snapshot.lock /run/backup-geban-gescon.lock}
SIMULAR=${SENTINELA_SIMULAR:-0}
ESPERA=${SENTINELA_ESPERA:-10}          # segundos após restart antes de reconferir
LINHA_HOMELAB="192.168.2.194 homelab homelab.local"
# CT:servico:porta[:https] (porta vazia = só systemctl; https = TLS, sem validar certificado)
CRITICOS="104:blu:8501 104:blu-api: 105:gescon:8080:https 106:geban: 106:gebweb: 106:postgresql@15-main:"
CICLOS_REBOOT=3; UPTIME_MIN=1200; INTERVALO_REBOOT=21600; DISCO_MAX=85; TEMP_MAX=95

mkdir -p "$STATE"
exec 9>"$LOCK"; flock -n 9 || exit 0

log()      { echo "$(date '+%F %T') $*" >> "$LOG"; }
pausado()  { [ -e "$ETC/pausa" ]; }
ignorado() { grep -qxF "$1" "$ETC/ignorar" 2>/dev/null; }
avisar()   { pausado && return 0; telegram-notify "🛡️ [sentinela] $*" >/dev/null 2>&1 || log "aviso: telegram falhou"; }
agir() {
    if [ "$SIMULAR" = 1 ] || pausado; then log "SIMULADO: $*"; return 0; fi
    log "acao: $*"; "$@" >> "$LOG" 2>&1
}
falhas() { cat "$STATE/$1.falhas" 2>/dev/null || echo 0; }

# estado <chave> <limiar_alerta> ok|falha [msg] — alerta só ao cruzar o limiar e ao normalizar
estado() {
    local k=$1 lim=$2 s=$3; shift 3
    local n; n=$(falhas "$k")
    if [ "$s" = ok ]; then
        [ "$n" -gt 0 ] && log "$k: normal após $n falha(s)"
        [ -e "$STATE/$k.avisado" ] && avisar "✅ $k normalizado"
        rm -f "$STATE/$k.falhas" "$STATE/$k.avisado" "$STATE/$k.preciso"
        return 0
    fi
    n=$((n + 1)); echo "$n" > "$STATE/$k.falhas"; log "$k: falha #$n $*"
    if [ "$n" -ge "$lim" ] && [ ! -e "$STATE/$k.avisado" ]; then
        touch "$STATE/$k.avisado"; avisar "⚠️ $k: $*"
    fi
    return 1
}

# --- C1: linha homelab no /etc/hosts (sem ela o pmxcfs não sobe) ---
tem_homelab() { grep -qE '^[^#]*[[:space:]]homelab([[:space:]]|$)' "$HOSTS"; }
c1() {
    tem_homelab || agir sh -c "echo '$LINHA_HOMELAB' >> '$HOSTS'"
    tem_homelab && estado c1_hosts 1 ok || estado c1_hosts 1 falha "linha homelab ausente em $HOSTS"
}

# --- C2: pve-cluster (pmxcfs) ---
c2_ok() { systemctl is-active -q pve-cluster && ls "$PVE_LXC/" >/dev/null 2>&1; }
c2() {
    c2_ok || { agir systemctl restart pve-cluster; sleep "$ESPERA"; }
    c2_ok && estado c2_cluster 1 ok || estado c2_cluster 1 falha "pve-cluster fora ($PVE_LXC inacessível)"
}

# --- C3: serviços do Proxmox (não bloqueia) ---
c3() {
    local s
    for s in pveproxy pvedaemon pvestatd; do
        systemctl is-active -q "$s" || { agir systemctl restart "$s"; sleep "$ESPERA"; }
        systemctl is-active -q "$s" && estado "c3_$s" 1 ok || estado "c3_$s" 1 falha "$s inativo"
    done
    return 0
}

# --- C4: rede (receitas do antigo homelab-recovery.sh; não bloqueia) ---
c4() {
    ip -4 -o addr show vmbr0 2>/dev/null | grep -q '192.168.2.194/' || agir ifup vmbr0
    ip -4 -o addr show vmbr0 2>/dev/null | grep -q '192.168.2.194/' && estado c4_vmbr0 1 ok || estado c4_vmbr0 1 falha "vmbr0 sem 192.168.2.194"

    ip route show default | grep -q '192.168.1.254.*wlp2s0' ||
        agir sh -c 'ip route del default via 192.168.2.1 2>/dev/null; ip route replace default via 192.168.1.254 dev wlp2s0 metric 50'
    ip route show default | grep -q '192.168.1.254.*wlp2s0' && estado c4_rota 1 ok || estado c4_rota 1 falha "rota default não é 192.168.1.254 via wlp2s0"

    # ponytail: NetBird depende de internet; restart no máximo a cada 30 min para não brigar com queda do provedor
    if systemctl is-active -q netbird && netbird status 2>/dev/null | grep -q 'Management: Connected'; then
        estado c4_netbird 3 ok
    else
        local ult; ult=$(cat "$STATE/netbird.restart" 2>/dev/null || echo 0)
        if [ $(( $(date +%s) - ult )) -ge 1800 ]; then date +%s > "$STATE/netbird.restart"; agir systemctl restart netbird; fi
        estado c4_netbird 3 falha "NetBird desconectado"
    fi

    if ! lsattr /etc/resolv.conf 2>/dev/null | awk '{print $1}' | grep -q i; then
        agir sh -c 'chattr -i /etc/resolv.conf 2>/dev/null; printf "nameserver 100.121.53.28\nnameserver 8.8.8.8\nnameserver 186.211.32.186\nnameserver 186.211.32.187\n" > /etc/resolv.conf; chattr +i /etc/resolv.conf'
    fi
    return 0
}

# --- C5: containers com onboot: 1 (lista em cache: com pmxcfs fora, /etc/pve fica vazio) ---
atualiza_onboot() {
    local f out=""
    for f in "$PVE_LXC"/*.conf; do
        [ -e "$f" ] || continue
        # só a seção principal: snapshots ([nome]) podem ter outro onboot
        awk '/^\[/{exit} /^onboot:[[:space:]]*1/{found=1} END{exit !found}' "$f" && out="$out $(basename "$f" .conf)"
    done
    [ -n "$out" ] && echo $out > "$STATE/onboot"
}
c5() {
    atualiza_onboot
    local id rodando parados="" total=0
    rodando=" $(lxc-ls --running 2>/dev/null | tr -s ' \n' '  ') "
    for id in $(cat "$STATE/onboot" 2>/dev/null); do
        ignorado "$id" && continue
        total=$((total + 1))
        case "$rodando" in *" $id "*) ;; *) agir pct start "$id" ;; esac
    done
    rodando=" $(lxc-ls --running 2>/dev/null | tr -s ' \n' '  ') "
    for id in $(cat "$STATE/onboot" 2>/dev/null); do
        ignorado "$id" && continue
        case "$rodando" in *" $id "*) ;; *) parados="$parados $id" ;; esac
    done
    echo "$total" > "$STATE/c5.total"; echo $parados > "$STATE/c5.parados"
    [ -z "$parados" ] && estado c5_containers 1 ok || estado c5_containers 1 falha "parados:$parados"
}

# --- C6: serviços críticos (age na 2ª falha seguida; não bloqueia) ---
c6() {
    local item id svc porta esq k cod rodando
    rodando=" $(lxc-ls --running 2>/dev/null | tr -s ' \n' '  ') "
    for item in $CRITICOS; do
        IFS=: read -r id svc porta esq <<< "$item"
        k="c6_${id}_${svc}"
        ignorado "$id" || ignorado "$id:$svc" && continue
        case "$rodando" in *" $id "*) ;; *) continue ;; esac   # CT parado é assunto do C5
        cod=ok
        timeout 30 pct exec "$id" -- systemctl is-active -q "$svc" || cod="inativo"
        if [ "$cod" = ok ] && [ -n "$porta" ]; then
            local h; h=$(timeout 30 pct exec "$id" -- curl -sk -o /dev/null -m 15 -w '%{http_code}' "${esq:-http}://127.0.0.1:$porta/")
            [ "$h" = 200 ] || cod="HTTP $porta=$h"
        fi
        if [ "$cod" = ok ]; then estado "$k" 2 ok; continue; fi
        [ "$(falhas "$k")" -ge 1 ] && agir timeout 120 pct exec "$id" -- systemctl restart "$svc"
        estado "$k" 2 falha "CT$id $svc: $cod"
    done
    return 0
}

# --- C7: disco do host e thin pool (age uma vez por episódio; não bloqueia) ---
c7() {
    local raiz pool id
    raiz=$(df --output=pcent / | tail -1 | tr -dc 0-9)
    pool=$(lvs --noheadings -o data_percent pve/data 2>/dev/null | tr -d ' ' | cut -d. -f1)
    if [ "${raiz:-0}" -ge "$DISCO_MAX" ] || [ "${pool:-0}" -ge "$DISCO_MAX" ]; then
        if [ "$(falhas c7_disco)" = 0 ]; then
            for id in $(lxc-ls --running 2>/dev/null); do agir pct fstrim "$id"; done
            agir journalctl --vacuum-size=200M
            raiz=$(df --output=pcent / | tail -1 | tr -dc 0-9)
            pool=$(lvs --noheadings -o data_percent pve/data 2>/dev/null | tr -d ' ' | cut -d. -f1)
        fi
        if [ "${raiz:-0}" -ge "$DISCO_MAX" ] || [ "${pool:-0}" -ge "$DISCO_MAX" ]; then
            estado c7_disco 1 falha "disco / ${raiz}%, thin pool ${pool}%"; return 0
        fi
    fi
    estado c7_disco 1 ok
}

# --- C8: temperatura (só alerta) ---
c8() {
    local t; t=$(sensors 2>/dev/null | awk '/Tctl/ {gsub(/[^0-9.]/, "", $2); print int($2); exit}')
    [ "${t:-0}" -ge "$TEMP_MAX" ] && estado c8_temp 3 falha "Tctl ${t} °C" || estado c8_temp 3 ok
    return 0
}

# --- C9: discos USB montados (nofail no fstab: sem isto, falha de montagem passaria em silêncio) ---
MONTAGENS=${SENTINELA_MONTAGENS:-/mnt/sdc2 /mnt/pbs-datastore /mnt/ernesto-data}
c9() {
    local m
    for m in $MONTAGENS; do
        mountpoint -q "$m" || agir mount "$m"
        mountpoint -q "$m" && estado "c9_$(basename "$m")" 1 ok || estado "c9_$(basename "$m")" 1 falha "$m não montado (disco USB?)$(c9_presos)"
    done
    return 0
}

# Disco USB reconectado com outra letra: CTs seguram a montagem do device antigo e o kernel recusa a nova
# ("duplicate UUID"). Só diagnostica; parar CTs é decisão humana. Correção: pct stop dos CTs listados, mount, pct start.
c9_presos() {
    local f pid dev d cts=""
    for f in /proc/[0-9]*/mountinfo; do
        dev=$(awk '$0 ~ / - / {split($0,a," - "); split(a[2],b," "); print b[2]}' "$f" 2>/dev/null | grep -E '^/dev/sd' | sort -u)
        for d in $dev; do
            [ -b "$d" ] && continue
            pid=${f#/proc/}; pid=${pid%%/*}
            case "$(cat /proc/$pid/comm 2>/dev/null)" in lxc-start) cts="$cts $(tr '\0' ' ' < /proc/$pid/cmdline | grep -oE -- '-n [0-9]+' | cut -d' ' -f2):$d" ;; esac
        done
    done
    [ -n "$cts" ] && echo " — device antigo preso em CT(s):$(echo $cts | tr ' ' '\n' | sort -u | tr '\n' ' ')(pct stop, mount, pct start)"
}

# --- último recurso: reiniciar o host, com travas ---
talvez_reboot() {
    local k=$1 n motivo="" up ult l
    n=$(falhas "$k")
    [ "$n" -ge "$CICLOS_REBOOT" ] || return 0
    up=$(cut -d. -f1 "$UPTIME_FILE")
    ult=$(cat "$STATE/ultimo_reboot" 2>/dev/null || echo 0)
    [ "$up" -lt "$UPTIME_MIN" ] && motivo="host ligado há só $((up / 60)) min"
    [ $(( $(date +%s) - ult )) -lt "$INTERVALO_REBOOT" ] && motivo="já reiniciei há menos de 6 h"
    for l in $LOCKS_BACKUP; do
        [ -e "$l" ] && ! flock -n "$l" true 2>/dev/null && motivo="backup em andamento ($l)"
    done
    pausado && motivo="sentinela em pausa"
    if [ -n "$motivo" ]; then
        if [ ! -e "$STATE/$k.preciso" ]; then
            touch "$STATE/$k.preciso"; log "$k: PRECISO DE VOCÊ — reboot bloqueado: $motivo"
            avisar "🆘 preciso de você: $k sem solução há $n ciclos; não reiniciei porque $motivo. Últimas linhas:
$(tail -5 "$LOG")"
        fi
        return 0
    fi
    log "$k: sem solução há $n ciclos -> reiniciando o host"
    avisar "🔄 reiniciando o host: $k sem solução há $n ciclos"
    [ "$SIMULAR" = 1 ] || date +%s > "$STATE/ultimo_reboot"
    agir systemctl reboot
}

# --- ciclo ---
if c1 && c2; then
    c3; c4
    if ! c5; then
        # ponytail: reboot só se metade ou mais dos CTs estiver parada (falha sistêmica); CT isolado quebrado -> humano
        total=$(cat "$STATE/c5.total"); parados=$(wc -w < "$STATE/c5.parados")
        if [ $((parados * 2)) -ge "$total" ]; then talvez_reboot c5_containers
        elif [ "$(falhas c5_containers)" -ge "$CICLOS_REBOOT" ] && [ ! -e "$STATE/c5_containers.preciso" ]; then
            touch "$STATE/c5_containers.preciso"; avisar "🆘 preciso de você: container(s)$(sed 's/^/ /' "$STATE/c5.parados") não sobem"
        fi
    fi
    c6; c7; c8; c9
else
    [ -e "$STATE/c2_cluster.falhas" ] && talvez_reboot c2_cluster
fi
[ "$SIMULAR" = 1 ] && log "ciclo concluído (simulado)"
date +%s > "$STATE/vivo"
exit 0
