import { useCallback, useEffect, useMemo, useState } from 'react';

import {
  getV2AgentsStatus,
  getV2AgentOpportunities,
  runV2AgentOnce,
  setV2AgentConfig,
  setV2AgentEnabled,
  type V2AgentProposal,
  type V2AgentOpportunity,
  type V2AgentStatus,
} from '../services/api';

interface AgentsPanelProps {
  symbol: string;
}

const AGENT_LABELS: Record<string, string> = {
  scalper: 'Scalper',
  day_trader: 'Day Trader',
  swing: 'Swing',
};

const fmt = (value: number | null | undefined, digits = 2): string =>
  value === null || value === undefined || Number.isNaN(Number(value))
    ? '—'
    : Number(value).toFixed(digits);

const pct = (value: number | null | undefined, digits = 1): string =>
  value === null || value === undefined || Number.isNaN(Number(value))
    ? '—'
    : `${(Number(value) * 100).toFixed(digits)}%`;

const directionClass = (direction: string): string =>
  direction === 'long' ? 'long' : 'short';

function ProposalSummary({ proposal }: { proposal: V2AgentProposal }) {
  return (
    <div className="agents-selected">
      <div className="agents-selected__head">
        <div>
          <span className="agents-eyebrow">Selected proposal</span>
          <strong>
            {proposal.symbol} {proposal.timeframe} · {AGENT_LABELS[proposal.agent] ?? proposal.agent}
          </strong>
        </div>
        <span className={`sig-pill ${directionClass(proposal.direction)}`}>
          {proposal.direction}
        </span>
      </div>
      <div className="agents-levels">
        <div><span>Entry</span><strong>{fmt(proposal.entry, 5)}</strong></div>
        <div><span>Stop</span><strong>{fmt(proposal.stop_loss, 5)}</strong></div>
        <div><span>Target</span><strong>{fmt(proposal.take_profit, 5)}</strong></div>
        <div><span>R:R</span><strong>{fmt(proposal.rr, 2)}</strong></div>
        <div><span>Quality</span><strong>{fmt(proposal.quality_score, 0)}</strong></div>
        <div><span>Confidence</span><strong>{pct(proposal.confidence, 0)}</strong></div>
      </div>
      <div className="agents-selected__meta">
        <span>
          Jev <strong>{proposal.jev.source ?? '—'}</strong> · p={fmt(proposal.jev.probability, 3)}
        </span>
        <span>Status <strong>{proposal.status}</strong></span>
      </div>
      {proposal.jev.analyst ? (
        <div className="agents-selected__analyst">
          <span className="agents-eyebrow">Analyst (DeepSeek) · {proposal.jev.analyst.recommendation}</span>
          <p>{proposal.jev.analyst.summary || 'No summary provided.'}</p>
          {(proposal.jev.analyst.risk_flags ?? []).length > 0 && (
            <div className="agents-selected__flags">
              {(proposal.jev.analyst.risk_flags ?? []).map((flag) => (
                <span key={flag.code} className={`agent-flag agent-flag--${flag.severity}`}>
                  {flag.code}
                </span>
              ))}
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
}

export default function AgentsPanel({ symbol }: AgentsPanelProps) {
  const [status, setStatus] = useState<V2AgentStatus | null>(null);
  const [opportunities, setOpportunities] = useState<V2AgentOpportunity[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const next = await getV2AgentsStatus();
      setStatus(next);
      const ranked = await getV2AgentOpportunities();
      setOpportunities(ranked.opportunities);
      setError('');
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : 'Agent status unavailable.');
    }
  }, []);

  useEffect(() => {
    void load();
    const interval = window.setInterval(() => {
      void load();
    }, 10000);
    return () => window.clearInterval(interval);
  }, [load]);

  const selected = useMemo(() => {
    if (!status?.last_cycle?.selected_proposal_id) return null;
    return (
      status.recent_proposals.find(
        (proposal) => proposal.proposal_id === status.last_cycle?.selected_proposal_id,
      ) ?? null
    );
  }, [status]);

  const rejections = status?.last_cycle?.reasons?.rejected ?? [];
  const risk = status?.last_cycle?.risk;
  const riskDetails = risk?.details ?? {};

  const toggleAgent = async (agent: string, enabled: boolean) => {
    setBusy(`agent:${agent}`);
    try {
      await setV2AgentEnabled(agent, enabled);
      await load();
    } catch (toggleError) {
      setError(toggleError instanceof Error ? toggleError.message : 'Failed to update agent.');
    } finally {
      setBusy(null);
    }
  };

  const enableMultiAgent = async () => {
    setBusy('enable');
    try {
      await setV2AgentConfig({ multi_agent_enabled: true });
      await load();
    } catch (enableError) {
      setError(enableError instanceof Error ? enableError.message : 'Failed to enable multi-agent mode.');
    } finally {
      setBusy(null);
    }
  };

  const runDryCycle = async () => {
    setBusy('run');
    try {
      await runV2AgentOnce(symbol, false);
      await load();
    } catch (runError) {
      setError(runError instanceof Error ? runError.message : 'Failed to run agent cycle.');
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="ta-panel agents-panel">
      <div className="ta-panel__header agents-panel__header">
        <div>
          <span className="ta-panel__title">Multi-Agent Desk</span>
          <span className="agents-subtitle">
            {status?.enabled ? 'Enabled' : 'Disabled'} · Jev {status?.jev_mode ?? '—'} ·{' '}
            Analyst {status?.analyst?.enabled ? 'on' : 'off'} ·{' '}
            {status?.counts.open_positions ?? 0} MULTI position(s)
          </span>
        </div>
        <div className="agents-actions">
          {status && !status.enabled && (
            <button
              type="button"
              className="ta-btn ta-btn--primary"
              disabled={busy !== null}
              onClick={() => void enableMultiAgent()}
            >
              Enable
            </button>
          )}
          <button
            type="button"
            className="ta-btn"
            disabled={busy !== null || !status?.enabled}
            onClick={() => void runDryCycle()}
          >
            {busy === 'run' ? 'Running…' : 'Dry cycle'}
          </button>
        </div>
      </div>

      {error && <div className="v2-banner v2-banner-bad agents-banner">{error}</div>}

      {!status ? (
        <div className="ta-panel__empty">Loading agent state…</div>
      ) : (
        <>
          <div className="agents-grid">
            {status.agents.map((agent) => {
              const performance = status.performance_summary[agent.key];
              const lastProposal = status.recent_proposals.find(
                (proposal) => proposal.agent === agent.key,
              );
              return (
                <article key={agent.key} className={`agent-card ${agent.enabled ? 'agent-card--on' : ''}`}>
                  <div className="agent-card__head">
                    <strong>{AGENT_LABELS[agent.key] ?? agent.key}</strong>
                    <button
                      type="button"
                      className={`agent-toggle ${agent.enabled ? 'agent-toggle--on' : ''}`}
                      disabled={busy !== null}
                      onClick={() => void toggleAgent(agent.key, !agent.enabled)}
                    >
                      {agent.enabled ? 'On' : 'Off'}
                    </button>
                  </div>
                  <div className="agent-card__stats">
                    <span>Quality ≥ {fmt(agent.min_quality, 0)}</span>
                    <span>Conf ≥ {pct(agent.min_confidence, 0)}</span>
                    <span>Risk {fmt(agent.risk_budget_pct, 2)}%</span>
                    <span>Daily risk {fmt(agent.daily_risk_budget_pct, 2)}%</span>
                    <span>
                      Used ${fmt(status.daily_risk_used[agent.key], 2)}
                    </span>
                    <span>Trades/day {agent.max_trades_per_day}</span>
                    <span>Loss pause {agent.max_consecutive_losses}</span>
                    <span>Loss streak {status.consecutive_losses[agent.key] ?? 0}</span>
                  </div>
                  <div className="agent-card__last">
                    {lastProposal ? (
                      <>
                        <span>
                          {lastProposal.symbol} {lastProposal.timeframe} ·{' '}
                          <strong className={directionClass(lastProposal.direction)}>
                            {lastProposal.direction}
                          </strong>
                        </span>
                        <span>
                          Q {fmt(lastProposal.quality_score, 0)} · Jev{' '}
                          {fmt(lastProposal.jev.probability, 3)}
                        </span>
                      </>
                    ) : (
                      <span>No proposal yet</span>
                    )}
                  </div>
                  <div className="agent-card__perf">
                    <span>Win {performance ? pct(performance.win_rate, 0) : '—'}</span>
                    <span>Exp {performance ? `${fmt(performance.expectancy_r, 2)}R` : '—'}</span>
                    <span>Trades {performance?.trades ?? 0}</span>
                  </div>
                </article>
              );
            })}
          </div>

          <div className="agents-detail-grid">
            <div>
              {selected ? (
                <ProposalSummary proposal={selected} />
              ) : (
                <div className="agents-empty">No selected proposal in the latest cycle.</div>
              )}

              <div className="agents-rejections">
                <span className="agents-eyebrow">Rejections</span>
                {rejections.length === 0 ? (
                  <span className="agents-muted">No rejected proposals in the latest cycle.</span>
                ) : (
                  rejections.map((rejection, index) => (
                    <div key={`${rejection.proposal_id ?? 'rejection'}-${index}`} className="agents-rejection">
                      <strong>
                        {rejection.agent ? AGENT_LABELS[rejection.agent] ?? rejection.agent : 'Proposal'}
                      </strong>
                      <span>{(rejection.reasons ?? []).join(', ') || 'No reason recorded'}</span>
                    </div>
                  ))
                )}
              </div>
            </div>

            <div className="agents-risk">
              <span className="agents-eyebrow">Risk Gate</span>
              <div className="agents-risk__state">
                <span className={risk?.approved ? 'agents-ok' : 'agents-bad'}>
                  {risk?.approved ? 'Approved' : 'Not approved'}
                </span>
                <span>Size ×{fmt(risk?.size_multiplier, 2)}</span>
                <span>Action {String(riskDetails.action ?? '—')}</span>
              </div>
              <div className="agents-risk__rows">
                <span>Kill switch <strong>{status.kill_switch ? 'ON' : 'OFF'}</strong></span>
                <span>Open MULTI <strong>{status.counts.open_positions}</strong></span>
                <span>Jev min p <strong>{fmt(status.jev_min_probability, 2)}</strong></span>
                <span>Last action <strong>{status.last_cycle?.action ?? '—'}</strong></span>
              </div>
              {(risk?.reasons ?? []).length > 0 && (
                <div className="agents-risk__reasons">
                  {(risk?.reasons ?? []).join(', ')}
                </div>
              )}
            </div>
          </div>
          <div className="agents-rejections">
            <span className="agents-eyebrow">Asset opportunities</span>
            {opportunities.length === 0 ? (
              <span className="agents-muted">No eligible multi-agent watchlist assets yet.</span>
            ) : opportunities.map((opportunity) => (
              <div key={opportunity.symbol} className="agents-rejection">
                <strong>{opportunity.symbol} · {fmt(opportunity.score, 0)}/100</strong>
                <span>
                  {opportunity.eligible ? opportunity.regime ?? 'neutral' : 'not eligible'} ·{' '}
                  {(opportunity.reasons ?? []).join(', ')}
                </span>
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  );
}
