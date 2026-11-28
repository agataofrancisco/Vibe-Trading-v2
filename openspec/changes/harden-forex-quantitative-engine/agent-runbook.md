# Execução pelo agente local

## Início

Na raiz do repositório, com worktree limpo e sem credenciais expostas:

```powershell
git status --short
git pull --ff-only origin main
openspec validate harden-forex-quantitative-engine --strict
openspec status --change harden-forex-quantitative-engine
```

Se houver alterações locais, preservar o trabalho e resolver a situação sem reset destrutivo. Usar o workflow OpenSpec instalado no projecto (ver .opencode/commands/opsx-apply.md e skills correspondentes); em agentes com comando slash disponível:

```text
/opsx:apply harden-forex-quantitative-engine
```

Se o comando não estiver instalado, enviar o prompt abaixo. Não arquivar a change antes de revisão e provas.

## Prompt de execução

Actua como engenheiro sénior de software quantitativo. Implementa a change OpenSpec harden-forex-quantitative-engine em fases, começando pela fase 0. Lê integralmente proposal.md, design.md, audit.md, tasks.md, specs/forex-quantitative-hardening/spec.md e AGENTS.md. Confirma cada achado no HEAD actual com testes que falham antes da correcção; se já corrigido, apresenta evidência independente. Respeita changes existentes e não crie gates paralelos. Prioriza VT-FX-001, 002, 003, 004, 005, 008, 009 e 010. Não inventes resultados, não marques tarefas sem execução, não contornes testes, não relaxes thresholds. Preserva Forex/cTrader e compatibilidade. Não implementes Crypto ou Airflow, não uses APIs pagas, não armes Live nem executes ordens reais. Para dados e Demo, usa apenas acesso autorizado, sem divulgar segredos. Se uma fase depende de confirmação de custos ou política do operador, regista BLOCKED e prossegue apenas com tarefas independentes. Após cada fase entrega diff, comandos, testes, evidências, riscos, limitações e próximos passos; mantém alterações pequenas e reversíveis. O objectivo é validade e segurança, não melhorar números históricos à força.

## Comandos existentes de verificação

Confirmar flags e pré-requisitos no HEAD antes de correr. Usar ambiente isolado de testes, sem broker live.

```powershell
python -m pytest backend/tests -q
python scripts/run_battery_evidence.py --tasks
python scripts/evaluate_gates.py
python scripts/build_evidence_report.py
openspec validate harden-forex-quantitative-engine --strict
```

O avaliador pode retornar código diferente de zero devido a gates legítimos bloqueados; preservar esse resultado. Não executar a suite com credenciais reais. A suite completa pode ser registada pelo mecanismo existente após verificar o comando no script. Os comandos acima não constituem resultados de validação já executados.
