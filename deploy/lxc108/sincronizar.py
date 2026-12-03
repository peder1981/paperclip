#!/usr/bin/env python3
"""Copia para esta pasta o que está em funcionamento na LXC 108, já anonimizado.

Uso (no notebook, na raiz do repositório):  python3 deploy/lxc108/sincronizar.py
Depois: git diff deploy/lxc108 para conferir, commit e push.

- Puxa por SSH (host Proxmox -> pct exec 108) os scripts, crons, units systemd, config do opencode,
  crontabs de root e paperclip, e exporta a configuração de modelo dos agentes para agentes.json.
- Anonimiza com o mapa local REDACAO (fora do repositório: os valores reais não podem ser publicados):
  {"trocas": {"valor real": "placeholder", ...},
   "trocas_gate": {"valor real": "CONSTANTE", ...},       # só em paperclip-delivery-gate
   "chaves": {"host da baseURL": "VAR_DE_AMBIENTE", ...}}  # apiKey do opencode.json -> {env:VAR}
- Aborta sem gravar nada se sobrar valor real do mapa ou apiKey literal.
"""
import io, json, os, re, subprocess, sys, tarfile

AQUI = os.path.dirname(os.path.abspath(__file__))
PROXMOX = os.environ.get("PROXMOX", "root@192.168.1.14")
REDACAO = os.path.expanduser(os.environ.get("REDACAO", "~/.config/paperclip/redacao-lxc108.json"))
EMPRESA = "c9a85ff4-4643-4105-a6e5-0c6e54e3aea8"
ARQUIVOS = ("usr/local/bin/d1-ask usr/local/bin/guardian-check usr/local/bin/guardian-watch usr/local/bin/imap-watchdog.sh "
            "usr/local/bin/jmp-process-inbox usr/local/bin/mail-ingest-projetos usr/local/bin/opencode-memguard "
            "usr/local/bin/paperclip-* usr/local/bin/pdf2md-chunk usr/local/bin/revert-fallback "
            "etc/cron.d/opencode-memguard etc/cron.d/paperclip-* etc/paperclip-cadeias.json "
            "etc/systemd/system/cloudflared-paperclip.service etc/systemd/system/cloudflared-paperclip.service.d "
            "etc/systemd/system/mail-ingest-projetos.* etc/systemd/system/ollama-tunnel.service "
            "etc/systemd/system/paperclip* etc/systemd/system/protonmail-bridge.service "
            "etc/systemd/system/protonmail-bridge.service.d etc/systemd/system/socat-ollama.service "
            "var/lib/paperclip/.config/opencode/package.json var/lib/paperclip/.config/opencode/opencode.json "
            "var/lib/paperclip/mail-digest/jmp30_fetch.py var/lib/paperclip/tools/telegram-bridge/bridge.py "
            "var/lib/paperclip/scripts/*.py var/lib/paperclip/scripts/*.sh "
            "tmp/crontab-root.txt tmp/crontab-paperclip.txt")
RENOMEAR = {"tmp/crontab-root.txt": "crontab-root.txt", "tmp/crontab-paperclip.txt": "crontab-paperclip.txt"}
AGENTES_SQL = (
    "select json_agg(x order by x->>'nome') from (select json_build_object('nome', a.name, 'papel', a.role, "
    "'status', a.status, 'adapter', a.adapter_type, 'modelo', a.adapter_config->>'model', "
    "'timeoutSec', a.adapter_config->'timeoutSec', 'heartbeat', a.runtime_config->'heartbeat') x "
    f"from agents a where a.company_id='{EMPRESA}' and a.status<>'terminated') s")


def lxc(cmd, entrada=None):
    return subprocess.run(["ssh", PROXMOX, "pct exec 108 -- bash -s"], input=cmd.encode() if entrada is None else entrada,
                          capture_output=True, check=True, timeout=300).stdout


def anonimizar(rel, t, m):
    if rel.endswith("paperclip-delivery-gate"):
        for k, v in m.get("trocas_gate", {}).items():
            t = t.replace(k, v)
    for k, v in m["trocas"].items():
        t = t.replace(k, v)
    if rel.endswith("opencode.json"):
        for host, var in m.get("chaves", {}).items():
            t = re.sub(r'("baseURL":\s*"https://' + re.escape(host) + r'[^"]*",\s*"apiKey":\s*")[^"]+"',
                       r'\1{env:' + var + '}"', t)
        if re.search(r'"apiKey":\s*"(?!\{env:)', t):
            sys.exit(f"{rel}: apiKey literal sem regra em 'chaves'; nada gravado")
    sobra = [k for k in list(m["trocas"]) + list(m.get("trocas_gate", {})) if k in t]
    if sobra:
        sys.exit(f"{rel}: sobrou valor real {len(sobra)}x; nada gravado")
    return t


def main():
    m = json.load(open(REDACAO, encoding="utf-8"))
    tar = lxc("cd / && crontab -l > /tmp/crontab-root.txt && crontab -u paperclip -l > /tmp/crontab-paperclip.txt; "
              f"tar -cf - --exclude='*.bak*' --exclude=__pycache__ {ARQUIVOS} 2>/dev/null")
    saida = {}
    with tarfile.open(fileobj=io.BytesIO(tar)) as tf:
        for ti in tf.getmembers():
            if ti.isfile():
                rel = ti.name
                texto = tf.extractfile(ti).read().decode("utf-8", "surrogateescape")
                saida[RENOMEAR.get(rel, rel)] = (anonimizar(rel, texto, m), ti.mode)
    ag = lxc(f"sudo -u postgres psql -d paperclip -At <<'SQL'\n{AGENTES_SQL};\nSQL").decode()
    saida["agentes.json"] = (json.dumps(json.loads(ag), ensure_ascii=False, indent=2) + "\n", 0o644)
    for rel, (texto, modo) in saida.items():  # só grava depois que tudo passou na anonimização
        dst = os.path.join(AQUI, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(texto)
        os.chmod(dst, modo & 0o777)
    print(f"{len(saida)} arquivos sincronizados em {AQUI}")


if __name__ == "__main__":
    main()
