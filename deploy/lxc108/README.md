# Operação do Paperclip na LXC 108

Cópia dos scripts, crons e drop-ins de systemd que mantêm a instância da LXC 108
em ciclo contínuo. A árvore espelha os caminhos absolutos no container
(`usr/local/bin/…` → `/usr/local/bin/…`).

| Item | Função | Agenda |
|---|---|---|
| `paperclip-healthcheck` | 3 falhas seguidas de `/api/health` → `systemctl restart paperclip` + aviso; disco ≥90% | `*/5` (`etc/cron.d/paperclip-healthcheck`) |
| `paperclip-verify` | auditoria de serviços, agentes, issues, quota e d1 | `*/15` |
| `paperclip-manager` | desbloqueio validado pelo d1 (com motivo do último comentário), órfãs a cada 72h | `7,22,37,52` |
| `paperclip-deliver` | entrega de resultados | `3,18,33,48` |
| `paperclip-supervisor.sh` | supervisão geral, avisos via `paperclip-notify` | `*/10` |
| `paperclip-routine-dedupe.sh`, `paperclip-bridge-guard.sh`, `imap-watchdog.sh` | deduplicação de rotinas, ponte Telegram, IMAP | ver `crontab-root.txt` |
| `paperclip.service.d/10-resilience.conf` | `Restart=always`, sem limite de reinícios, depois do PostgreSQL | systemd |
| `var/lib/paperclip/mail-digest/jmp30_fetch.py` | resumo dos e-mails da caixa de projetos para o CTO | rodado só pela rotina do Paperclip (`0 */2`); a linha do crontab do usuário paperclip foi removida em 02/12/2026 |

## Envio de entregas (uma única vez por issue)

- `paperclip-send-mail` registra todo envio bem-sucedido em `/var/lib/paperclip-mail/sent.log`
  (`data<TAB>JMP-NNN<TAB>destinatário<TAB>anexos`), com os `[JMP-NNN]` do assunto.
- `var/lib/paperclip/tools/telegram-bridge/bridge.py` envia a entrega ao operador quando o issue
  vira `done`, mas pula o issue se o ledger já tem envio com anexo; o lote é esvaziado antes do
  envio, então falha avisa no Telegram e não reenvia em loop; nomes de projeto viram nomes de
  arquivo seguros.
- `paperclip-deliver` respeita o mesmo ledger.
- O bridge chama `paperclip-send-mail` direto, sem `sudo`: a unit roda com `NoNewPrivileges=true`,
  que bloqueia `sudo`. Requisitos: `/etc/paperclip-mail.env` root:paperclip 0640 e
  `/var/lib/paperclip-mail/` root:paperclip 2775 (ledger 0664).
- Execuções de rotina (`origin_kind = routine_execution`, ex.: triagem de e-mails) nunca geram
  entrega (regra do operador de 29/10).
- `paperclip-verify` consulta no banco issues abertos ocultos ou com dono encerrado, que a
  listagem da API não retorna.
- `paperclip-send-mail` recusa envio com anexo sem `JMP-NNN` no assunto: toda entrega fica no ledger.
- O bridge só envia entrega automática quando o issue cita arquivos reais; o `.md` gerado a partir
  do comentário não conta como pacote. Sem pacote, avisa no Telegram e não envia nada.
- `paperclip-verify` devolve a `paperclip` todo arquivo da instância com outro dono (arquivo root
  na pasta de instruções derruba o run com EACCES) e alerta erros do bridge (`BRIDGE-ERRO`).
- As instruções dos agentes (`AGENTS.md` de cada agente, fora deste repositório) dizem: fechar
  `done` após envio autorizado é seguro; envio manual leva `[JMP-NNN]` no assunto; `in_review` só
  com caminho de revisão real (interação, approval, usuário do board, participante ou monitor),
  senão `done` ou `blocked` com `unblockDescriptor`.

## E-mails da caixa de projetos

- Só a rotina "Resumo a cada 2h" roda `jmp30_fetch.py`. Um cron no mesmo minuto consumia os
  e-mails antes da rotina, que via lista vazia: e-mail novo sumia sem virar issue.
- O script trava (`flock`) contra execuções paralelas e deduplica por Message-ID, além do UID:
  quando o bridge ressincroniza, o UIDVALIDITY muda e a caixa inteira voltava como "nova".
- `mail-ingest-projetos` (oneshot, timer `*:05/15`) tem timeout de 60 s no IMAP e `TimeoutStartSec=5min`:
  em 26/11 ficou horas pendurado segurando a única sessão do bridge, e o fetch da rotina travava atrás dele.
- O restart periódico do Proton Bridge roda no minuto 30, longe do fetch do minuto 0.
- Desde 01/12 o e-mail vira issue só pelo `mail-ingest-projetos`, atribuída direto ao CTO, com o
  remetente registrado como solicitante. A rotina "Resumo a cada 2h" e a Secretina estão pausadas.
  O script usa a chave do board de `/etc/paperclip-telegram.env`: o token do CLI em `auth.json`
  expirou e dava 401, e o e-mail chegava sem virar issue. Avisos de `mailer-daemon`/`postmaster`
  não viram issue.

## Conteúdo da entrega e assuntos encadeados (operador, 01/12/2026)

`paperclip-send-mail` confere o pacote antes de enviar. Ele abre os `.zip` anexados e:
- recusa entrega só com `.diff`/`.patch`: o fonte completo corrigido vai sempre, e o diff é complemento;
- recusa envio que toque um fonte de cadeia (`etc/paperclip-cadeias.json`) sem levar **todos** os
  fontes dessa cadeia **idênticos** a `origin/<branch da cadeia>`. A comparação ignora só CRLF/LF.
  O `git fetch`/`git show` roda como `paperclip`, mesmo quando o script é chamado por sudo.

Motivo: cada issue abria branch a partir de onde estava e nada voltava para uma linha única. Em
01/12 havia três versões do `orta023d.prw`, e dois pacotes do mesmo dia levaram versões diferentes
do `painel_dados.prw`. A cadeia `recebimentos` (painel + orta023d + ORTP004) passa a viver em
`cadeia/recebimentos`; a consolidação das linhas divergentes ficou como issue de desenvolvimento.

## Script no lugar de modelo (decisão do operador, 01/12/2026)

O que é só consulta e regra não gasta token. `paperclip-zelador` (sem modelo) substitui:
- `vigia` (a cada 15 min): faz o papel da Sentinela Junior, agora pausada. Acorda o dono de issue
  `todo`/`in_progress` sem atividade há 30 min, um wake por agente. Dono desligado: a issue vai ao CTO;
- `higiene` (07:00): faz o papel da rotina "Higiene diária" do CTO, agora pausada. Projeto com
  todas as issues done/cancelled e ao menos uma done vira `completed`, pela API (fica no log de atividade);
- `faxina` (minuto 30): remove worktree limpo de issue fechada há mais de 1 dia. A branch fica.
  Cada worktree do my-advpl-project tem cerca de 3 GB, e eles enchiam o disco.

## Trava de entrega (regra do operador, 01/12/2026)

Nada cujo resultado seja fonte ou entregável fica `done` sem dois envios com anexo: para o
e-mail do operador e para o e-mail do solicitante (remetente do pedido; sem outro, o endereço
do cliente). `paperclip-delivery-gate` (cron a cada 5 min) confere o ledger `sent.log`:
- a unidade é o issue principal; as filhas vão no pacote dele. Um envio de qualquer JMP da
  árvore, ou de um `[JMP-NNN]` citado no título, cobre a unidade;
- depois de 20 min de carência (envio automático do bridge), o issue volta para `todo` com o dono
  e a instrução exata de envio; na 3ª reabertura o operador é avisado no Telegram;
- não reabre: execuções de rotina, issues sem fonte/entregável, avisos de `mailer-daemon` e
  issues concluídos pelo próprio operador;
- placeholders: `OPERADOR_EMAIL`, `SOLICITANTE_PADRAO_EMAIL` e `CAIXA_PROJETOS_EMAIL`.
As instruções dos agentes (`AGENTS.md`) trazem a mesma regra, com o comando de envio.

## Memória dos runs de agente (opencode)

- Em 01/12/2026 runs da Sentinela (`opencode` + lfm3-omni) chegaram a 5 GB cada, esgotaram os 6 GB
  da LXC 108 e o swap, e pararam postgres, cron e ssh por I/O (pressão de I/O em 99%). O host ficou
  com load 72.
- Causa: a config do opencode fixava `@opencode-ai/plugin` 1.14.25, mas o binário é 1.18.32. A cada
  run o opencode reinstalava o plugin do npm numa home descartável. `var/lib/paperclip/.config/opencode/package.json`
  agora fixa a mesma versão do binário. Depois de atualizar o opencode, alinhe a versão e rode
  `npm install` nessa pasta como `paperclip`.
- `paperclip.service.d/20-memory.conf`: teto de 5 GB e swap zero no serviço. Com 4 GB, seis runs
  em paralelo (cerca de 700 MB por run Claude) levaram o serviço a reiniciar em ciclo em 01/12.
- Cada agente ativo tem `runtimeConfig.heartbeat.maxConcurrentRuns = 1` (o padrão era 4). O CTO
  chegou a ter 4 runs ao mesmo tempo; agora o excedente espera na fila.
- `opencode-memguard` (cron a cada minuto) encerra qualquer `opencode run` acima de 3 GB e avisa no Telegram.
- A Sentinela tem `timeoutSec` 900 no adapter.
- Pausar um agente fica preso em `pausing` se um run antigo `cancelled` não tiver prova de parada
  (`result_json.executionCancellation.state = acknowledged`). Em 01/12 havia 4 desses, de 30/10 a
  12/11, no CTO, na Sentinela e no Dev Sênior; foram marcados depois de conferido que os processos
  não existiam mais.

Também espelhados: as units systemd (`paperclip`, `paperclip-{manager,watchdog,autofallback}` com timers,
`paperclip-telegram`, `cloudflared-paperclip`, `protonmail-bridge`, `ollama-tunnel`, `socat-ollama`), os scripts
`d1-ask`, `jmp-process-inbox` e `pdf2md-chunk`, a config do opencode
(`var/lib/paperclip/.config/opencode/opencode.json`, provedores e modelos), o crontab do usuário paperclip
(`crontab-paperclip.txt`) e `agentes.json`, o modelo, adapter, timeout e heartbeat de cada agente ativo
(referência: a fonte de verdade é o banco do Paperclip).

## Sincronizar com a LXC 108

```sh
python3 deploy/lxc108/sincronizar.py   # no notebook, na raiz do repositório
git diff deploy/lxc108                 # conferir antes do commit
```

O script puxa o estado em produção por SSH e o anonimiza com o mapa local
`~/.config/paperclip/redacao-lxc108.json` (fora do repositório). Se sobrar um valor real ou uma `apiKey` literal,
ele aborta sem gravar.

## Segredos

Nenhum segredo está no repositório. A chave do board é lida em tempo de execução de
`/etc/paperclip-telegram.env` (`PAPERCLIP_BOARD_API_KEY`, root 0600); credenciais
IMAP vêm de `/etc/paperclip-mail.env`. No `opencode.json`, as chaves de API estão como `{env:AGNES_API_KEY}`
e `{env:OLLAMA_API_KEY}`: ao reinstalar, defina essas variáveis no ambiente do serviço ou volte a colocar a chave no arquivo (0600).

## Placeholders

Endereços de e-mail reais foram trocados antes do commit. Ao reinstalar, substitua:

- `operador@example.invalid` → usuário IMAP do Proton Bridge
- `operador-cliente@example.invalid` → endereço do operador no cliente
- `caixa-projetos@example.invalid` / `caixa-projetos` → caixa de projetos monitorada

## Instalar

```sh
cp -a usr etc var /            # como root na LXC 108, após trocar os placeholders
chmod 700 /usr/local/bin/paperclip-{manager,verify,watchdog,deliver,autofallback,healthcheck,notify} \
          /usr/local/bin/opencode-memguard /usr/local/bin/paperclip-{delivery-gate,zelador} \
          /usr/local/bin/{revert-fallback,d1-ask,jmp-process-inbox,pdf2md-chunk}
crontab crontab-root.txt
crontab -u paperclip crontab-paperclip.txt
systemctl daemon-reload
```

## Organização ponytail (03/12/2026) — quem faz o quê, sem sobreposição

Regra da casa: **script determinístico para o que é mecânico, LLM frontier só para julgamento
aberto, modelo local só em harness validado (single-shot estruturado)**. Nada de LLM grande
fazendo polling, resumindo para outro LLM ou vigiando relógio.

### Agentes (6 vivos)

| Agente | Implementação | Quando roda |
|---|---|---|
| Chief Technology Officer | `var/lib/paperclip/scripts/cto-agent.py` (process adapter, zero LLM frontier) — roteia via d1:3b single-shot | sob demanda (assignment/menção) |
| Desenvolvedor Protheus Sênior | claude `sonnet` | trabalho de desenvolvimento |
| Especialista em Integrações | claude `haiku` | iPaaS/EDI/layouts |
| Analista Funcional | `agnes/agnes-2.5-flash` | levantamento/especificação |
| Secretina, Sentinela Junior | pausados | — |

### Scripts de esteira (cron)

- **Infra dura**: `paperclip-healthcheck` (restart se API morta/disco cheio), `paperclip-verify` (serviços systemd)
- **Vida de agente**: `paperclip-zelador vigia` (reacorda parado 30min), `paperclip-supervisor.sh` (recovery/nudges), `paperclip-manager` (desbloqueio validado por d1)
- **Entrega**: `paperclip-deliver` + `paperclip-delivery-gate` + `paperclip-send-mail` (ledger anti-duplicata)
- **E-mail**: `mail-ingest-projetos` (timer) com triagem double-harness local (`scripts/triage.py`: lfm3-omni 2b -> validador determinístico -> fallback granite 8b; spam/aviso nem vira issue)

### Mortos em 03/12 (desperdício comprovado — não recriar)

- `guardian-watch`/`guardian-check`: varriam comentários com granite4.1-guardian:8b a cada 15min.
  `flags.log` com ZERO flags na vida — 8b na iGPU disputando GPU com modelos de trabalho para produzir nada.
  Arquivados em `/var/lib/paperclip/arquivo-morto/` (fora do sync de propósito).
- cron do usuário paperclip (monitor JMP-261): ticket done, órfão.
- CTO-LLM (agente): substituído pelo script determinístico — LLM de fronteira como roteador era
  desperdício de tokens e fonte de teimosia.

### Anti-padrões proibidos (aprendidos em 03/12)

1. LLM em loop de polling esperando batch externo — usar watcher evento-driven (`scripts/watch-rdduprt.sh`)
2. Modelo local <=2b em loop agentivo opencode (system prompt ~12k tokens inviabiliza na iGPU a ~20 t/s de prompt) — local só single-shot estruturado com validador
3. Harness Protheus com `docker --rm` — apaga a evidência; log sempre em volume
4. Rotina nova via LLM quando um script de 50 linhas resolve
