#!/usr/bin/env python3
"""
CTO-Automacao — agente Paperclip do tipo `process`.

Substitui o CTO-LLM: nao ha modelo frontier aqui. O script:
  1. le o wake context via API do Paperclip (issue, comentarios, run)
  2. executa verificacoes mecanicas deterministicas (stack LXC109, DBAccess)
  3. usa d1:3b (microservico /decide no homelab) APENAS para classificar
     a issue em runbook/dev/integracoes/analista/board — respostas yes/no
  4. age via runbooks; quando precisa de analise/desenvolvimento real,
     delega por re-atribuicao da issue (Dev Senior / Esp. Integracoes /
     Analista Funcional)
  5. comenta no issue assinado como o agente, com evidencia

Nao existe caminho de "recusa": as unicas saidas sao executou / delegou /
escalou ao board com motivo tecnico objetivo.
"""

import json
import os
import subprocess
import sys
import urllib.request
import urllib.error

API = os.environ.get("PAPERCLIP_API_URL", "http://127.0.0.1:3100").rstrip("/")
KEY = os.environ.get("PAPERCLIP_API_KEY", "")
RUN_ID = os.environ.get("PAPERCLIP_RUN_ID", "")
TASK_ID = os.environ.get("PAPERCLIP_TASK_ID", "")
WAKE_REASON = os.environ.get("PAPERCLIP_WAKE_REASON", "")
AGENT_ID = os.environ.get("PAPERCLIP_AGENT_ID", "")
COMPANY_ID = os.environ.get("PAPERCLIP_COMPANY_ID", "")

LXC109_SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
              "-i", "/var/lib/paperclip/.ssh/lxc109-root_ed25519",
              "root@192.168.2.109"]
D1_DECIDE = "http://192.168.1.14:11435/decide"

DEV_SENIOR = "8d9f3cc1-6f9a-48a2-8827-b6ca8852b723"
ESP_INTEGRACOES = "d2b3f080-c6f0-4be0-afb8-12635695c993"
ANALISTA_FUNCIONAL = "4a173ff1-4c9f-4534-b332-f34e617cc77a"


def log(msg):
    print(f"[cto-agent] {msg}", flush=True)


def api(method, path, body=None, timeout=30):
    url = f"{API}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {KEY}")
    req.add_header("Content-Type", "application/json")
    if RUN_ID:
        req.add_header("X-Paperclip-Run-Id", RUN_ID)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"error": raw[:500]}
    except Exception as e:
        return 0, {"error": str(e)}


def comment(issue_id, body):
    st, resp = api("POST", f"/api/issues/{issue_id}/comments", {"body": body})
    log(f"comment -> {st}")
    return st in (200, 201)


def reassign(issue_id, agent_id, note):
    st, resp = api("PATCH", f"/api/issues/{issue_id}",
                   {"assigneeAgentId": agent_id, "assigneeUserId": None})
    log(f"reassign -> {st} {resp.get('error','') if isinstance(resp, dict) else ''}")
    return st == 200


def d1_decide(text, question, timeout=90):
    """d1:3b via microservico /decide — apenas yes/no com confianca."""
    body = json.dumps({"text": (text or "")[:12000],
                       "question": (question or "")[:500]}).encode()
    try:
        req = urllib.request.Request(D1_DECIDE, data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode())
            return d.get("verdict"), d.get("confidence")
    except Exception as e:
        log(f"d1:3b falhou: {e}")
        return None, None


def sh(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           timeout=timeout)
        return (p.stdout + p.stderr).strip()
    except Exception as e:
        return f"ERRO: {e}"


def check_stack_lxc109():
    """Foto mecanica da stack Protheus 2510 dentro do LXC109."""
    docker = " ".join(LXC109_SSH) + " 'docker ps --format \"{{.Names}} | {{.Status}}\"'"
    out = sh(docker, 40)
    lic = " ".join(LXC109_SSH) + (
        " 'docker logs --tail 60 dbaccess-2510 2>&1 | "
        "grep -iE \"license|DBAccess|error\" | tail -8'")
    return out, sh(lic, 50)


def fetch_issue(issue_id):
    st, issue = api("GET", f"/api/issues/{issue_id}")
    if st != 200:
        return None, []
    st, comments = api("GET", f"/api/issues/{issue_id}/comments?limit=15")
    clist = comments.get("comments", comments) if isinstance(comments, dict) else comments
    return issue, (clist or [])[-15:]


def build_context(issue, comments):
    lines = [f"ISSUE {issue.get('identifier','?')}: {issue.get('title','')}",
             f"status={issue.get('status')} wake={WAKE_REASON}"]
    desc = (issue.get("description") or "")[:1500]
    if desc:
        lines.append(f"DESC: {desc}")
    lines.append("ULTIMOS COMENTARIOS:")
    for c in comments:
        who = c.get("authorType") or c.get("author_type") or "?"
        body = (c.get("body") or "")[:400].replace("\n", " ")
        lines.append(f"- [{who}] {body}")
    return "\n".join(lines)


DECISION_QUESTIONS = [
    ("Esta tarefa requer desenvolvimento de codigo-fonte (AdvPL/TLPP/Protheus) "
     "ou depuracao tecnica profunda de programa?", "DEV_SENIOR"),
    ("Esta tarefa e predominantemente integracao entre sistemas, TOTVS iPaaS, "
     "APIs REST ou middleware?", "INTEGRACOES"),
    ("Esta tarefa requer analise funcional/negocio, levantamento de requisitos "
     "ou documentacao funcional?", "ANALISTA"),
    ("Esta tarefa esta bloqueada por decisao que somente o operador humano pode "
     "tomar (credencial nova, aprovacao de gasto, escopo contratual novo)?", "BOARD"),
]


def decide_with_d1(context):
    """Cascata de perguntas yes/no do d1:3b. Default RUNBOOK."""
    for question, klass in DECISION_QUESTIONS:
        verdict, conf = d1_decide(context, question)
        log(f"d1:3b [{klass}] -> {verdict} ({conf})")
        if verdict == "yes" and (conf or 0) >= 0.6:
            return klass
    return "RUNBOOK"


def runbook_mechanical(issue_id, issue, comments, decision):
    """Runbook padrao: foto da stack + decisao de roteamento + comentario."""
    stack, lic = check_stack_lxc109()
    body = (
        "CTO (run " + RUN_ID[:8] + ") — verificacao mecanica executada.\n\n"
        "**Stack LXC109 (docker ps):**\n```\n" + (stack or "(sem saida)")[:2000] + "\n```\n\n"
        "**DBAccess/license (ultimas linhas):**\n```\n" + (lic or "(sem saida)")[:800] + "\n```\n\n"
        "**Roteamento d1:3b:** " + decision + "\n\n"
        "Acao registrada. Proximo passo conforme roteamento."
    )
    return comment(issue_id, body)


def main():
    log(f"start run={RUN_ID[:8]} task={TASK_ID[:8] if TASK_ID else '-'} wake={WAKE_REASON}")
    if not KEY:
        log("sem PAPERCLIP_API_KEY — abort")
        return 1

    task_id = TASK_ID
    # PAPERCLIP_TASK_ID nem sempre e injetado no adapter process —
    # resolver o issueId a partir do contextSnapshot da propria run.
    if not task_id and RUN_ID:
        st, run = api("GET", f"/api/heartbeat-runs/{RUN_ID}")
        snap = (run.get("contextSnapshot") or {}) if isinstance(run, dict) else {}
        task_id = snap.get("issueId") or snap.get("taskId") or ""
        if task_id:
            log(f"issueId resolvido via run context: {task_id[:8]}")
    if not task_id:
        log("sem TASK_ID — nada a fazer")
        return 0

    api("POST", f"/api/issues/{task_id}/checkout", {})

    issue, comments = fetch_issue(task_id)
    if not issue:
        log("issue nao encontrada")
        return 1

    ctx = build_context(issue, comments)
    decision = decide_with_d1(ctx)
    log(f"decisao d1:3b = {decision}")

    if decision == "DEV_SENIOR":
        note = ("CTO delegou: issue requer desenvolvimento/analise "
                "tecnica. Escopo e restricoes nos comentarios anteriores; "
                "contrato/fonte de verdade ja aprovado pelo operador. "
                "Executar e entregar com evidencia.")
        if reassign(task_id, DEV_SENIOR, note):
            comment(task_id, "CTO: delegando ao Desenvolvedor Protheus "
                             "Senior (desenvolvimento/analise tecnica). " + note)
        else:
            runbook_mechanical(task_id, issue, comments, decision)
    elif decision == "INTEGRACOES":
        note = ("CTO delegou: issue requer integracao/TOTVS/iPaaS. "
                "Executar conforme descricao e entregar com evidencia.")
        if reassign(task_id, ESP_INTEGRACOES, note):
            comment(task_id, "CTO: delegando ao Especialista em "
                             "Integracoes TOTVS. " + note)
    elif decision == "ANALISTA":
        if reassign(task_id, ANALISTA_FUNCIONAL,
                    "CTO delegou: analise funcional/negocio."):
            comment(task_id, "CTO: delegando ao Analista Funcional "
                             "Protheus.")
    elif decision == "BOARD":
        comment(task_id, "CTO: classificacao d1:3b indica que esta "
                         "issue precisa de decisao do operador (credencial/"
                         "escopo/recurso). Aguardando board.")
    else:
        runbook_mechanical(task_id, issue, comments, decision)

    return 0


if __name__ == "__main__":
    sys.exit(main())
