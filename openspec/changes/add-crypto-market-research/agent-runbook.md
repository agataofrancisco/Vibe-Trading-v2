# Execução local — MVP simplificado

```powershell
git status --short
git pull --ff-only origin main
openspec validate add-crypto-market-research --strict
openspec status --change add-crypto-market-research
```

Se houver trabalho local, preservá-lo e reconciliar sem reset. Depois, no agente com OpenSpec instalado:

```text
/opsx:apply add-crypto-market-research
```

## Prompt

Actua como engenheiro sénior de software quantitativo. Lê proposal.md, design.md, tasks.md, spec.md, credential-setup.md, backlog.md, AGENTS.md e Forex hardening. Esta é a revisão MVP de 12 tarefas: research.md contém investigação histórica, não requisitos obrigatórios. Só Binance Spot e GMGN Solana. Começa pelas tarefas 0.1/0.2; prova acesso aos dados públicos e chave GMGN de leitura. Reutiliza Python/FastAPI, React, SQLite e componentes comprovados, sem reescrita Forex. Dois agentes determinísticos, uma estratégia por mercado, risco, backtest/paper, journal, UI e worker simples. Sem providers terceiros, Airflow, microserviços, dependência LLM, trading real, wallet privada ou API paga. IA shadow opcional. Não pedir segredos em prompts; usar variáveis locais/credential store, redigir logs, nunca ler ou imprimir chaves desnecessariamente. Testnet opcional e isolada. Define playbooks e custos antes de experimentar; se GMGN não tiver histórico ou quote, marcar limitação e usar collector/forward indicativo. Não inventar fills ou resultados. Não alterar a OpenSpec Forex, nem reduzir gates. Cada tarefa exige evidência real e teste; 72h só após execução local efectiva, não prometer lucro. Entregar commits pequenos, resultados negativos e blockers. Não arquivar sem revisão.

## Validação

```powershell
openspec validate add-crypto-market-research --strict
python -m pytest backend/tests -q
npm --prefix frontend run build
```

Confirmar comandos e ambiente isolado no HEAD. Testnet apenas se operador autorizou e configurou; nenhuma credencial real. A publicação não equivale a testes executados.
