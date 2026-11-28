import { useEffect, useState } from 'react';
import AppNav from '../components/AppNav';
import { authFetch } from '../services/http';

type Status = { enabled: boolean; mode: string; execution_enabled: boolean; gmgn_key_configured: boolean };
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
  useEffect(() => {
    get<Status>('/status').then(setStatus).catch((err: Error) => setError(err.message));
  }, []);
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
        <p>Paper portfolios, historical backtests and execution simulation are not implemented in this increment.</p>
      </main>
    </div>
  );
}
