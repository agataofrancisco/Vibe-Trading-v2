# Execução local

Na raiz do projecto e com worktree limpo:

```powershell
git status --short
git pull --ff-only origin main
openspec validate add-crypto-market-research --strict
openspec status --change add-crypto-market-research
```

Quando a skill OpenSpec está instalada:
```text
/opsx:apply add-crypto-market-research
```

## Prompt

Actua como engenheiro sénior de software quantitativo e blockchain. Lê integralmente proposal.md, research.md, design.md, tasks.md e specs/crypto-market-research/spec.md, AGENTS.md e a change harden-forex-quantitative-engine. Começa pela fase 0; identifica conflitos e dependências, não migra o núcleo Forex enquanto P0 não estiver validado. A pesquisa é orientada por padrões CCXT/Freqtrade/Hummingbot/NautilusTrader e DEX, não por hype ou promessa de lucro. Verifica cobertura gratuita, endpoints e licenças com testes read-only. Implementa primeiro Spot com dados públicos, depois DEX Solana com GMGN como inteligência, GeckoTerminal histórico e Jupiter quote-only. Mantém CEX/DEX isolados, paper-only, sem carteira real, signing, ordens reais ou API paga. Usa UI existente, não apenas console. Cada tarefa precisa de red/green test, fixtures independentes e evidence por mercado. Não uses dados futuros nem apenas tokens sobreviventes. Não marques tarefas concluídas por criação de ficheiros. Se faltar histórico, declara NOT_RUN e prepara collector prospectivo. Reporta resultados negativos, custos, limitações, diff e comandos por fase. Não arquives antes de revisão.

## Validação

```powershell
openspec validate add-crypto-market-research --strict
python -m pytest backend/tests -q
npm --prefix frontend run build
python scripts/evaluate_gates.py
```

Ajustar comandos de testes ao HEAD e usar ambiente isolado sem credenciais reais. Gates bloqueados são resultados legítimos. Não executar operações reais. A publicação desta spec não comprova validação CLI ou implementação.
