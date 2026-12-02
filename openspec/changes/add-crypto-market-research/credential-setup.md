# Credenciais e onboarding

Verificado na documentação oficial em 28-11-2026; confirmar interfaces, disponibilidade regional e permissões na conta. Não incluir valores reais neste documento.

## 1. Binance — dados públicos (obrigatório, sem conta)

Docs: https://github.com/binance/binance-spot-api-docs ; histórico: https://data.binance.vision/ .

```powershell
Invoke-RestMethod "https://api.binance.com/api/v3/ping"
Invoke-RestMethod "https://api.binance.com/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=3"
```

Sem chave, depósito ou KYC para estes endpoints públicos, sujeitos a acesso regional/rede. Se bloqueado, diagnosticar e reportar; não contornar restrições.

## 2. Binance Spot Testnet (opcional)

Aceder https://testnet.binance.vision/ ; autenticar pelo GitHub, gerar chave HMAC de Testnet (ou outro método suportado), copiar chave e segredo directamente para gestor de credenciais local ou .env ignorado. Fundos virtuais são atribuídos automaticamente, sem depósito. Não usar chave de conta real; host exclusivo testnet.binance.vision. Reset periódico pode apagar ordens/saldos, por isso ledger paper local independente.
Docs: https://github.com/binance/binance-spot-api-docs/blob/master/testnet/general-info.md

## 3. GMGN — dados read-only (obrigatório para utilização continuada)

Docs: https://github.com/GMGNAI/gmgn-skills ; https://docs.gmgn.ai/index/gmgn-agent-api ; portal https://gmgn.ai/ai .

Teste CLI público em PowerShell numa sessão nova:
```powershell
npm install -g gmgn-cli
gmgn-cli --version
$env:GMGN_API_KEY = "gmgn_solbscbaseethmonadtron"
gmgn-cli market trending --chain sol --interval 1h --limit 3
Remove-Item Env:GMGN_API_KEY
```

É chave pública demo para smoke test, não para execução contínua. Se existir config global antiga, validar precedência sem imprimir segredos. Para uso pessoal: entrar em https://gmgn.ai/ai e escolher criação de API key; gerar par Ed25519 localmente com fluxo oficial `gmgn-cli config` (se suportado na versão instalada) ou OpenSSL. Enviar apenas chave pública ao portal. Seleccionar capacidade de consulta/read-only; guardar API Key pessoal localmente. Não adicionar a chave privada de autenticação ao worker read-only; não activar swap nem vincular carteira com fundos para MVP. Não confundir chave Ed25519 de autenticação API com seed/private key da carteira blockchain. Usar .env local protegido/gestor de credenciais; testar `gmgn-cli market trending --chain sol --interval 1h --limit 3` após configurar. Se config global contiver chave de execução, usar ambiente isolado que não a carregue.

A documentação actual identifica PLAN_UPGRADE_REQUIRED para certos endpoints Free, incluindo swap e order quote. Não comprar plano nem habilitar execução; paper indicativo com limitações documentadas, ou bloquear avaliação de execução.
https://github.com/GMGNAI/gmgn-skills/blob/main/docs/cli-usage.md

## 4. Configuração local proposta

Nomes a implementar pelo agente, não variáveis já existentes:
```dotenv
CRYPTO_ENABLED=false
CRYPTO_BACKTEST_ENABLED=false
CRYPTO_PAPER_KILL_SWITCH=false
CRYPTO_MODE=paper
GMGN_API_KEY=
BINANCE_TESTNET_API_KEY=
BINANCE_TESTNET_API_SECRET=
```

Preferir gestor de credenciais existente. Se .env, garantir `git check-ignore backend/.env` e ACL local antes de colocar chaves. .env.example só placeholders. Nunca enviar chaves por chat, commit, log, screenshots, comandos que imprimem valores ou frontend. Rotacionar/revogar chaves expostas. Após implementação/testes activar flag local; não armar Live.

## 5. Futuro, não executar nesta change

Binance real: https://www.binance.com/en/support/faq/detail/360002502072 ; perfil/API Management, conta verificada e depósito de activação conforme documentação actual; só depois de validação e decisão explícita. Chave dedicada, leitura inicialmente, permissões mínimas Spot se posteriormente autorizadas, IP allowlist estável; nunca withdrawals, transfers, futures ou margin. Confirmar mínimos/fees/eligibilidade da conta. Capital permanece Binance.
GMGN real: conta/wallet dedicada de baixo saldo e chain correcta, API plan/capabilities, wallet binding, autenticação Ed25519 e IP whitelist quando exigido; capital fica na carteira associada. Verificar custo de rede, serviço, mínimos e capacidade de saída. Nenhuma seed phrase ou wallet private key entregue a agente. Implementação real exige change independente e aprovação; este guia não autoriza depósitos nem operações.
