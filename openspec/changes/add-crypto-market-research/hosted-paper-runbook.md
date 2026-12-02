# Hosted Crypto Spot paper observation

The 72-hour paper observation runs as a separate persistent Railway service, not inside the developer workstation or the public API process. It uses public Binance Spot market data only and never submits orders.

## Railway service settings

1. Add a new service from the same repository and branch used by the hosted backend. Keep it separate from the API service.
2. Set the repository root directory to `/` and the Dockerfile path to `backend/crypto/Dockerfile.worker`.
3. Attach a persistent Railway volume at `/data`. The worker stores both `crypto_paper.db` and `crypto_forward.jsonl` there.
4. Do not add public networking or a domain. The worker only needs outbound HTTPS to Binance public Spot market-data endpoints.
5. Do not configure Binance or GMGN credentials. The container explicitly sets Crypto enabled for paper, keeps the historical backtest disabled and uses no order/signing endpoints.
6. Deploy the new service. Confirm the logs include `run_started`, periodic `heartbeat` lines with `running=true`, and eventually `run_stopped` after 72 hours. Stop and mark the run invalid if the worker reports repeated provider failures or loses its SQLite lease.

## Current run

- Railway project: `brave-growth`, environment `production`.
- Isolated service: `crypto-spot-paper-72h` (`bbfd5055-2210-45b3-9455-af1a16034959`); API service was not redeployed.
- Deployment `450b4bfb-7e0b-4694-bda9-63b18336f820` reached `SUCCESS` on 2026-11-30 07:17 UTC. Its own 500 MB `/data` volume is `crypto-spot-paper-72h-volume`.
- Run `crypto-spot-forward-20261130-071700` started at 2026-11-30 07:17:00 UTC; planned end 2026-12-03 07:17:00 UTC. The manifest confirms no credentials, no backtest, and no execution.
- Initial Railway logs showed `running=true`, `last_error=null`, and three completed polls. No action or fill was recorded in those initial heartbeats. The sample remains in progress and is not profitability evidence.
- The service consumes Railway trial resources while it runs. It has no public domain and one replica in `iad`.

## Evidence and limits

- The manifest and heartbeat JSON Lines are emitted both to Railway service logs and `/data/crypto_forward.jsonl`.
- Wallets use a unique run id, so a restarted container does not merge this experiment with local or older paper wallets.
- A Railway deployment restart before 72 hours begins a new run id; inspect all manifests and do not treat separate partial intervals as one uninterrupted 72-hour sample.
- A successful paper sample is operational evidence only. It does not prove profitability or model historical execution costs.

## Preliminary historical replay

`docs/research/crypto_spot_backtest_20251129_20261129.json` records a separate 365-day public Binance hourly replay for BTCUSDT, ETHUSDT, and SOLUSDT, split chronologically into 60% design, 20% validation, and 20% holdout. On the current holdout window (2026-09-17 through 2026-11-28), strategy net returns were -10.53%, -12.08%, and -11.26%; buy-and-hold was -21.20%, -30.48%, and -27.29%, respectively. Thus all three lost money in this sample despite losing less than buy-and-hold. The $1 and $5 wallets made no trades under current lot/notional constraints; the $10 wallets also lost money. Treat this as preliminary research only: current exchange rules proxy for historical rules, spreads and slippage are modeled assumptions, the sample is a single fixed playbook, and the API backtest flag remains off.

Railway documents custom Dockerfile and start-command configuration for services and persistent volumes mounted at the selected path: [Dockerfiles](https://docs.railway.com/builds/dockerfiles), [Build and Start Commands](https://docs.railway.com/builds/build-and-start-commands), [Using Volumes](https://docs.railway.com/volumes).
