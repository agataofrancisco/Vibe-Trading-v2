import { useEffect, useState } from 'react';
import AppNav from '../components/AppNav';
import { authFetch } from '../services/http';

type Status = { enabled: boolean; backtest_enabled: boolean; paper_kill_switch: boolean; mode: string; execution_enabled: boolean; gmgn_key_configured: boolean };
type Candidate = {
  instrument: string;
  symbol: string;
  price: string | null;
  signal: string;
  reason: string;
  liquidity_usd?: string | null;
  momentum_pct?: string;
};
type Scan = { market: string; rows: Candidate[]; error: string | null; fetched_at_ms: number };
type Backtest = {
  symbol: string; playbook: string; timeframe: string; data_hash: string; bar_count: number;
  research_only: boolean; trial_ids: Record<string, string>;
  windows: Record<string, { start_utc: string; end_utc: string;
    strategy: { ending_equity: string; net_return_pct: string; max_drawdown_pct: string;
      trades: number; win_rate_pct: string; estimated_fees_usd: string; estimated_slippage_usd: string };
    buy_and_hold: { ending_equity: string; net_return_pct: string; trades: number } }>;
  onchain: { status: string; reason: string }; limitations: string[];
};
type PaperWallet = { wallet_id: string; instrument: string; cash: string; equity: string | null; starting_cash: string;
  net_pnl: string | null; fees_paid: string; slippage_paid: string;
  journal: Array<{ event_ms: number; kind: string; status: string; reason: string }>;
  mode: string; execution_enabled: boolean; position: Record<string, string | null> | null };
type PaperResult = { wallet_id: string; actions: Array<{ action: string; status: string; reason: string }>;
  state: PaperWallet };
type WorkerStatus = { running: boolean; last_poll_ms: number | null; last_error: string | null;
  poll_count: number; mode: string; execution_enabled: boolean };

async function get<T>(path: string): Promise<T> {
  const response = await authFetch('/api/v1/crypto' + path);
  if (!response.ok) throw new Error('Crypto request failed (' + response.status + ')');
  return response.json() as Promise<T>;
}

export default function CryptoPage() {
  const [status, setStatus] = useState<Status | null>(null);
  const [market, setMarket] = useState<'spot' | 'onchain'>('spot');
  const [scan, setScan] = useState<Scan | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [symbol, setSymbol] = useState('BTCUSDT');
  const [endDate, setEndDate] = useState(new Date().toISOString().slice(0, 10));
  const [startDate, setStartDate] = useState(() => {
    const date = new Date(); date.setUTCDate(date.getUTCDate() - 365); return date.toISOString().slice(0, 10);
  });
  const [backtest, setBacktest] = useState<Backtest | null>(null);
  const [backtestBusy, setBacktestBusy] = useState(false);
  const [paperWallets, setPaperWallets] = useState<PaperWallet[]>([]);
  const [paperResults, setPaperResults] = useState<PaperResult[]>([]);
  const [paperBusy, setPaperBusy] = useState(false);
  const [workerStatus, setWorkerStatus] = useState<WorkerStatus | null>(null);
  const [paperQuoteMs, setPaperQuoteMs] = useState<number | null>(null);
  const [paperQuoteError, setPaperQuoteError] = useState('');
  useEffect(() => {
    get<Status>('/status').then(setStatus).catch((err: Error) => setError(err.message));
  }, []);
  useEffect(() => {
    if (status?.enabled) {
      get<WorkerStatus>('/paper/worker/status').then(setWorkerStatus).catch((err: Error) => setError(err.message));
    }
  }, [status?.enabled]);
  const refresh = async () => {
    setBusy(true);
    setError('');
    setScan(null);
    try {
      setScan(await get<Scan>('/scan/' + market));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Scan failed.');
    } finally {
      setBusy(false);
    }
  };
  const runBacktest = async () => {
    setBacktestBusy(true); setError(''); setBacktest(null);
    try {
      const query = new URLSearchParams({ symbol, start: startDate, end: endDate });
      setBacktest(await get<Backtest>('/backtest/spot?' + query.toString()));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Backtest failed.');
    } finally { setBacktestBusy(false); }
  };
  const managePaper = async (action: 'create' | 'refresh' | 'step' | 'start' | 'stop') => {
    setPaperBusy(true); setError('');
    try {
      const path = '/paper/spot/' + symbol + '/wallets';
      if (action === 'start' || action === 'stop') {
        const response = await authFetch('/api/v1/crypto/paper/worker/' + action, { method: 'POST' });
        if (!response.ok) throw new Error('Crypto request failed (' + response.status + ')');
        setWorkerStatus(await response.json() as WorkerStatus);
      } else if (action === 'create') {
        const response = await authFetch('/api/v1/crypto' + path, { method: 'POST' });
        if (!response.ok) throw new Error('Crypto request failed (' + response.status + ')');
        const data = await response.json() as { wallets: PaperWallet[] };
        setPaperWallets(data.wallets);
      } else if (action === 'refresh') {
        const data = await get<{ wallets: PaperWallet[]; mark_quote_ms: number | null; mark_error: string | null }>(path);
        setPaperWallets(data.wallets);
        setPaperQuoteMs(data.mark_quote_ms);
        setPaperQuoteError(data.mark_error ?? '');
      } else {
        const response = await authFetch('/api/v1/crypto/paper/spot/' + symbol + '/step', { method: 'POST' });
        if (!response.ok) throw new Error('Crypto request failed (' + response.status + ')');
        const data = await response.json() as { results: PaperResult[] };
        setPaperResults(data.results);
        setPaperWallets(data.results.map(row => row.state));
      }
    } catch (err) { setError(err instanceof Error ? err.message : 'Paper request failed.'); }
    finally { setPaperBusy(false); }
  };
  return (
    <div className="ta-app">
      <AppNav />
      <main className="system-shell">
        <header className="system-heading">
          <div><p className="system-kicker">Crypto · Research only</p>
            <h1>Crypto market scanner</h1>
            <p>Public Binance spot data and GMGN Solana discovery. No orders or real funds.</p></div>
        </header>
        {error && <div className="v2-banner v2-banner-bad">{error}</div>}
        {status && !status.enabled && <div className="v2-banner">Disabled. Set CRYPTO_ENABLED=true locally and restart the backend.</div>}
        <section className="system-status-grid">
          <article className="system-stat"><span>Mode</span><strong>RESEARCH</strong><small>Execution disabled</small></article>
          <article className="system-stat"><span>Binance</span><strong>Public data</strong><small>No exchange key required</small></article>
          <article className="system-stat"><span>GMGN</span><strong>{status?.gmgn_key_configured ? 'Key configured' : 'Key not configured'}</strong><small>Read-only discovery</small></article>
        </section>
        <section aria-label="Market scanner">
          <label>Market <select value={market} disabled={busy} onChange={event => {
            setMarket(event.target.value === 'spot' ? 'spot' : 'onchain');
            setScan(null);
          }}>
            <option value="spot">Binance Spot</option><option value="onchain">GMGN Solana</option>
          </select></label>{' '}
          <button type="button" disabled={busy || !status?.enabled} onClick={() => void refresh()}>{busy ? 'Scanning…' : 'Scan market'}</button>
          {scan && <div>
            <p>Fetched at {new Date(scan.fetched_at_ms).toLocaleString()} · research candidates only</p>
            {scan.error && <div className="v2-banner v2-banner-bad">{scan.error}</div>}
            {!scan.rows.length && !scan.error && <p>No candidates returned.</p>}
            {scan.rows.map(row => <article className="system-activity-row" key={row.instrument}>
              <div><strong>{row.symbol} · {row.signal}</strong><p>{row.instrument}</p><p>{row.reason}</p></div>
              <div><p>Price: {row.price ?? 'Unavailable'}</p>
              {row.momentum_pct && <p>Momentum: {Number(row.momentum_pct).toFixed(2)}%</p>}
              {row.liquidity_usd && <p>Liquidity: {row.liquidity_usd} USD</p>}</div>
            </article>)}
          </div>}
        </section>
        {market === 'spot' && <section aria-label="Crypto paper wallets">
          <h2>Spot paper · no real funds</h2>
          <p>Separate virtual wallets of $1, $5 and $10. Binance minimum notional and the Crypto risk gate can reject entries. The opt-in local worker processes public quotes and closed candles; it never sends exchange orders.</p>
          {status?.paper_kill_switch && <div className="v2-banner">Paper kill switch is active; new entries will be rejected.</div>}
          <button type="button" disabled={paperBusy || !status?.enabled} onClick={() => void managePaper('create')}>Create or resume wallets</button>{' '}
          <button type="button" disabled={paperBusy || !status?.enabled} onClick={() => void managePaper('refresh')}>Refresh balances</button>{' '}
          <button type="button" disabled={paperBusy || !status?.enabled || !paperWallets.length} onClick={() => void managePaper('step')}>
            {paperBusy ? 'Processing…' : 'Process new closed candles'}
          </button>
          {' '}
          <button type="button" disabled={paperBusy || !status?.enabled || workerStatus?.running} onClick={() => void managePaper('start')}>
            Start paper worker
          </button>{' '}
          <button type="button" disabled={paperBusy || !workerStatus?.running} onClick={() => void managePaper('stop')}>
            Stop paper worker
          </button>
          {workerStatus && <p>Worker: {workerStatus.running ? 'running' : 'stopped'} · polls {workerStatus.poll_count}
            {workerStatus.last_poll_ms ? ` · last poll ${new Date(workerStatus.last_poll_ms).toLocaleString()}` : ''}
            {workerStatus.last_error ? ` · error ${workerStatus.last_error}` : ''}</p>}
          {paperQuoteMs && <p>Paper mark quote: {new Date(paperQuoteMs).toLocaleString()} · public Binance bid</p>}
          {paperQuoteError && <p>Equity with open positions unavailable: {paperQuoteError}</p>}
          {paperWallets.map(wallet => <article className="system-activity-row" key={wallet.wallet_id}>
            <div><strong>{wallet.instrument} · PAPER {wallet.starting_cash} USD</strong><p>{wallet.wallet_id}</p></div>
            <div><p>Cash: ${Number(wallet.cash).toFixed(4)} · Equity: {wallet.equity === null ? 'unavailable' : `$${Number(wallet.equity).toFixed(4)}`}
              {wallet.net_pnl !== null ? ` · PnL ${Number(wallet.net_pnl) >= 0 ? '+' : ''}$${Number(wallet.net_pnl).toFixed(4)}` : ''}</p>
              <p>Fees: ${Number(wallet.fees_paid).toFixed(4)} · slippage: ${Number(wallet.slippage_paid).toFixed(4)}</p>
              <p>{wallet.position ? `Open long ${wallet.position.quantity} @ ${wallet.position.entry_price}` : 'Flat'}</p>
              {wallet.journal.slice(-3).reverse().map((event, index) => <small key={`${event.event_ms}-${event.kind}-${index}`}>
                {new Date(event.event_ms).toLocaleString()} · {event.kind} {event.status} · {event.reason}<br />
              </small>)}</div>
          </article>)}
          {paperResults.flatMap(result => result.actions.map(action => <p key={result.wallet_id + action.reason}>
            {result.wallet_id}: {action.action} {action.status} · {action.reason}
          </p>))}
        </section>}
        <section aria-label="Spot historical backtest">
          <h2>Spot backtest · momentum v1</h2>
          <p>Research only. Backtest stays disabled until the spec’s risk and paper replay match this playbook. It must not be used as profitability evidence yet.</p>
          {!status?.backtest_enabled && <div className="v2-banner">Backtest prerequisites are still in progress.</div>}
          <label>Symbol <select value={symbol} disabled={backtestBusy} onChange={event => setSymbol(event.target.value)}>
            <option value="BTCUSDT">BTC/USDT</option><option value="ETHUSDT">ETH/USDT</option><option value="SOLUSDT">SOL/USDT</option>
          </select></label>{' '}
          <label>From <input type="date" value={startDate} max={endDate} disabled={backtestBusy} onChange={event => setStartDate(event.target.value)} /></label>{' '}
          <label>To (exclusive) <input type="date" value={endDate} min={startDate} max={new Date().toISOString().slice(0, 10)} disabled={backtestBusy} onChange={event => setEndDate(event.target.value)} /></label>{' '}
          <button type="button" disabled={backtestBusy || !status?.backtest_enabled || !startDate || !endDate} onClick={() => void runBacktest()}>
            {backtestBusy ? 'Running backtest…' : 'Run Spot backtest'}
          </button>
          {backtest && <div>
            <p>{backtest.bar_count} hourly bars · data SHA-256 {backtest.data_hash} · research only · no orders</p>
            {['design', 'validation', 'holdout'].map(role => {
              const window = backtest.windows[role];
              return <article className="system-activity-row" key={role}>
                <div><strong>{role.toUpperCase()}</strong><p>{new Date(window.start_utc).toLocaleDateString()} – {new Date(window.end_utc).toLocaleDateString()}</p>
                  <p>Trial: {backtest.trial_ids[role]}</p></div>
                <div><p>Strategy: {Number(window.strategy.net_return_pct).toFixed(2)}% · drawdown {Number(window.strategy.max_drawdown_pct).toFixed(2)}%</p>
                  <p>Buy & hold: {Number(window.buy_and_hold.net_return_pct).toFixed(2)}% · no trade: 0%</p>
                  <p>{window.strategy.trades} trades · win rate {Number(window.strategy.win_rate_pct).toFixed(1)}% · assumed fees ${Number(window.strategy.estimated_fees_usd).toFixed(2)} + slippage ${Number(window.strategy.estimated_slippage_usd).toFixed(2)}</p></div>
              </article>;
            })}
            <p>On-chain backtest: {backtest.onchain.status} — {backtest.onchain.reason}</p>
            <ul>{backtest.limitations.map(item => <li key={item}>{item}</li>)}</ul>
          </div>}
        </section>
      </main>
    </div>
  );
}
