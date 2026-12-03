#!/usr/bin/env python3
"""triage.py — Double-harness de triagem de e-mails caixa-projetos.
Estagio 1: lfm3-omni:2b-q8_0 (rapido) -> validador deterministico -> 1 retry com feedback.
Estagio 2 (fallback): granite4.2:8b -> validador -> 1 retry.
Fallback final: rota segura padrao (cto_automacao)."""
import json, urllib.request, time

OLLAMA = "http://127.0.0.1:11434"

AGENTES = {
    "dev_senior": "8d9f3cc1-6f9a-48a2-8827-b6ca8852b723",
    "integracoes": "d2b3f080-c6f0-4be0-afb8-12635695c993",
    "analista": "4a173ff1-4c9f-4534-b332-f34e617cc77a",
    "cto_automacao": "fcaff867-dcf0-455b-b065-ab75297521d5",
}
TIPOS = {"demanda_real", "aviso_automatico", "spam", "esclarecimento", "duplicata_provavel"}
URGENCIAS = {"alta", "normal", "baixa"}

PROMPT_TMPL = """Classifique o e-mail abaixo para uma fabrica de software Protheus/TOTVS.

E-MAIL:
De: {sender}
Assunto: {subject}
Corpo: {body}

Responda SOMENTE com JSON neste formato exato:
{{"tipo":"demanda_real","agente":"dev_senior","urgencia":"normal","projeto":"ortobom","resumo":"uma frase"}}

Regras:
- tipo: demanda_real (pedido de trabalho), aviso_automatico (notificacao de sistema), spam, esclarecimento (falta info), duplicata_provavel
- agente: dev_senior (desenvolvimento/correcao Protheus/fontes), integracoes (iPaaS/APIs/layouts bancarios/EDI), analista (levantamento/processos/especificacao), cto_automacao (infra/licencas/ambiente/indeciso)
- urgencia: alta SOMENTE se houver prazo explicito hoje/amanha ou sistema parado mencionado; na duvida use normal
- desempate: layouts/arquivos de bancos/operadoras/EDI/iPaaS => integracoes, MESMO se citar fonte Protheus; correcao/criacao de fonte .prw/.tlpp => dev_senior
- projeto: slug curto do cliente (ex.: ortobom) ou "geral"
- resumo: 1 frase objetiva em portugues"""

def ask(model, prompt, num_predict=300):
    body = json.dumps({"model": model, "prompt": prompt, "stream": False,
                       "options": {"num_predict": num_predict, "temperature": 0.1}}).encode()
    r = urllib.request.urlopen(urllib.request.Request(f"{OLLAMA}/api/generate", data=body), timeout=240)
    return json.load(r)

def extract_json(text):
    s, e = text.find("{"), text.rfind("}")
    if s == -1 or e == -1: return None
    try: return json.loads(text[s:e+1])
    except Exception: return None

def validate(d):
    if not isinstance(d, dict): return ["nao e objeto JSON"]
    errs = []
    if d.get("tipo") not in TIPOS: errs.append(f"tipo '{d.get('tipo')}' invalido")
    if d.get("agente") not in AGENTES: errs.append(f"agente '{d.get('agente')}' invalido")
    if d.get("urgencia") not in URGENCIAS: errs.append(f"urgencia '{d.get('urgencia')}' invalida")
    if not d.get("resumo") or len(str(d.get("resumo"))) < 8: errs.append("resumo ausente/curto")
    if not d.get("projeto"): errs.append("projeto ausente")
    return errs

def classify(sender, subject, body, log=print):
    base = PROMPT_TMPL.format(sender=sender[:120], subject=subject[:200], body=(body or "")[:2500])
    for model in ("lfm3-omni:2b-q8_0", "granite4.2:8b"):
        prompt = base
        for attempt in (1, 2):
            t0 = time.time()
            try:
                resp = ask(model, prompt)
            except Exception as ex:
                log(f"  [{model}] erro de inferencia: {type(ex).__name__}")
                break
            dt = time.time() - t0
            d = extract_json(resp.get("response", ""))
            errs = validate(d)
            if not errs:
                d["_model"] = model; d["_attempt"] = attempt; d["_secs"] = round(dt, 1)
                log(f"  [{model}] VALIDO tentativa {attempt} em {dt:.1f}s")
                return d
            log(f"  [{model}] invalido t{attempt} ({'; '.join(errs)[:70]})")
            prompt = base + "\n\nTENTATIVA ANTERIOR ERRADA: " + "; ".join(errs) + ". Corrija e responda so o JSON."
        log(f"  [{model}] esgotado - fallback")
    safe = {"tipo": "demanda_real", "agente": "cto_automacao", "urgencia": "normal",
            "projeto": "geral", "resumo": f"Triagem automatica falhou: {subject[:80]}",
            "_model": "fallback-deterministico", "_attempt": 0, "_secs": 0}
    return safe

if __name__ == "__main__":
    import sys, os
    # teste: classifica mails reais da inbox
    files = sys.argv[1:]
    for f in files:
        txt = open(f, encoding="utf-8", errors="replace").read()
        sender = subject = ""
        for line in txt.splitlines()[:6]:
            if line.startswith("From:"): sender = line[5:].strip()
            if line.startswith("Subject:"): subject = line[8:].strip()
        body = txt.split("\n\n", 1)[1] if "\n\n" in txt else txt
        print(f"\n== {os.path.basename(f)[:60]} ==")
        r = classify(sender, subject, body)
        print("  ->", json.dumps({k: v for k, v in r.items() if not k.startswith("_")}, ensure_ascii=False))
        print(f"     [{r['_model']} t{r['_attempt']} {r['_secs']}s] agente_id={AGENTES.get(r['agente'])}")
