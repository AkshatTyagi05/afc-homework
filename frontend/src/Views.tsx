/*
  Views.tsx - small, READABLE presentational components for the Enterprise screen.

  "Presentational" means: they receive data as props and just draw it. They never call the API.
  The API responses are typed loosely (Obj) because the backend returns plain JSON dictionaries.
*/
import React from 'react';
import { AlertTriangle, CheckCircle2, Info } from 'lucide-react';

export type Obj = Record<string, any>;

/** Format a number for display (Indian digit grouping). Returns an em dash for missing / non-numeric values. */
export const num = (value: unknown, digits = 2): string =>
  typeof value === 'number' && Number.isFinite(value)
    ? new Intl.NumberFormat('en-IN', { maximumFractionDigits: digits }).format(value)
    : '—';

/** "2026-12-06" -> "6 Dec 2026". Anything unparsable is shown as-is. */
export const dateText = (value: unknown): string => {
  if (typeof value !== 'string') return '—';
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(value);
  if (!m) return value;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
};

/** Machine codes from the API -> friendly sentences. */
const REASONS: Record<string, string> = {
  dispatch_date_past: 'Dispatch date already passed',
  site_not_ready: 'Site not ready',
  hardware_kit_shortage: 'Hardware kit short',
  project_plan_late_or_unverified: 'Plan late or unverified',
};
export const reasonText = (code: string) => REASONS[code] ?? code.replace(/_/g, ' ');

export function StatusBadge({ tone = 'neutral', children }: { tone?: 'success' | 'warning' | 'danger' | 'info' | 'sage' | 'neutral'; children: React.ReactNode }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

/** Telemetry state of a work center -> coloured badge. */
export function TelemetryBadge({ status, simulated }: { status?: string; simulated?: boolean }) {
  const tone = status === 'anomaly' ? 'danger' : status === 'observed' ? 'success' : status === 'unknown' || status === 'stale' ? 'warning' : 'neutral';
  return <StatusBadge tone={tone}>{status ?? 'unknown'}{simulated === true ? ' · simulated' : ''}</StatusBadge>;
}

/** One row of the work-center table on the Overview tab. */
export function CenterRow({ center }: { center: Obj }) {
  const util = center.capacity_utilization?.utilization_pct;
  return (
    <tr>
      <td><strong>{center.name}</strong><br /><span className="unit">{center.code}</span></td>
      <td className="num">{num(center.capacity_hours_per_day)}</td>
      <td className="num">{num(center.capacity_factor)}</td>
      <td><TelemetryBadge status={center.telemetry_status} simulated={center.telemetry?.is_simulated} /></td>
      <td className="num">{util == null ? <span className="unit">no reservations</span> : `${num(util, 1)}%`}</td>
    </tr>
  );
}

/** Headline numbers for a finished MRP simulation. */
export function ResultSummary({ result }: { result: Obj }) {
  const materials: Obj[] = Array.isArray(result.materials) ? result.materials : [];
  const short = materials.filter(m => m.net_required > 1e-9).length;
  const pos: Obj[] = Array.isArray(result.purchase_orders) ? result.purchase_orders : [];
  const ops: Obj[] = Array.isArray(result.operations) ? result.operations : [];
  const lateOps = ops.filter(o => o.late).length;
  const zones: Obj[] = Array.isArray(result.zones) ? result.zones : [];
  const blocked = zones.filter(z => z.dispatch_blocked).length;
  const errors = (Array.isArray(result.alerts) ? result.alerts : []).filter((a: Obj) => a.severity === 'error').length;
  return (
    <div className="kpi-row">
      <div className={`kpi ${short ? 'bad' : 'good'}`}><span>Materials needing purchase / production</span><strong>{short}</strong><small>of {materials.length} in the BOM</small></div>
      <div className="kpi"><span>Purchase orders to raise</span><strong>{pos.length}</strong><small>{pos.filter(p => p.late).length} already late</small></div>
      <div className={`kpi ${lateOps ? 'bad' : 'good'}`}><span>Late operations</span><strong>{lateOps}</strong><small>of {ops.length} scheduled</small></div>
      <div className={`kpi ${blocked ? 'bad' : 'good'}`}><span>Zones blocked from dispatch</span><strong>{blocked}</strong><small>of {zones.length} zones · {errors} error alert(s)</small></div>
    </div>
  );
}

export function MaterialsTable({ materials }: { materials: unknown }) {
  if (!Array.isArray(materials) || !materials.length) return <p className="data-note">No materials returned.</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th>Material</th><th className="num">Gross need</th><th className="num">On hand</th><th className="num">Allocated</th><th className="num">Safety</th><th className="num">Net to make / buy</th></tr></thead>
        <tbody>
          {materials.map((m: Obj) => (
            <tr key={m.sku_code} className={m.net_required > 1e-9 ? 'deficit-row' : ''}>
              <td><strong>{m.name}</strong><br /><span className="unit">{m.sku_code} · {m.item_type}</span></td>
              <td className="num">{num(m.gross_required)} <span className="unit">{m.uom}</span></td>
              <td className="num">{num(m.on_hand)}</td>
              <td className="num">{num(m.allocated)}</td>
              <td className="num">{num(m.safety_stock)}</td>
              <td className="num">{m.net_required > 1e-9 ? <span className="deficit">{num(m.net_required)} {m.uom}</span> : <span className="ok">covered</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function PurchaseOrdersTable({ orders }: { orders: unknown }) {
  if (!Array.isArray(orders) || !orders.length) return <p className="data-note">No purchase orders are needed for this project.</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th>Material</th><th className="num">Quantity</th><th>Vendor</th><th className="num">Lead time</th><th>Order by</th><th>Needed on</th><th>Status</th></tr></thead>
        <tbody>
          {orders.map((p: Obj, i: number) => (
            <tr key={`${p.sku_code}-${i}`}>
              <td><strong>{p.sku_code}</strong></td>
              <td className="num">{num(p.quantity)}</td>
              <td>{p.vendor ?? <span className="unit">not configured</span>}</td>
              <td className="num">{p.lead_time_days == null ? '—' : `${p.lead_time_days} d`}</td>
              <td>{dateText(p.order_date)}</td>
              <td>{dateText(p.required_date)}</td>
              <td>{p.late ? <StatusBadge tone="danger">Late</StatusBadge> : <StatusBadge tone="success">On time</StatusBadge>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ZoneCards({ zones }: { zones: unknown }) {
  if (!Array.isArray(zones) || !zones.length) return <p className="data-note">No zones returned.</p>;
  return (
    <div className="zone-grid">
      {zones.map((z: Obj, i: number) => (
        <article key={i} className={`zone-card ${z.dispatch_blocked ? 'blocked' : 'clear'}`}>
          <header>
            <h3>{z.name}</h3>
            {z.dispatch_blocked ? <StatusBadge tone="danger"><AlertTriangle size={13} /> Dispatch blocked</StatusBadge> : <StatusBadge tone="success"><CheckCircle2 size={13} /> Clear to dispatch</StatusBadge>}
          </header>
          <dl className="zone-dates">
            <dt>Production needed by</dt><dd>{dateText(z.production_required_date)}</dd>
            <dt>Dispatch</dt><dd>{dateText(z.dispatch_date)}</dd>
            <dt>Installation</dt><dd>{dateText(z.installation_date)}</dd>
            <dt>Site ready</dt><dd>{z.site_ready ? 'Yes' : 'No'}</dd>
          </dl>
          {Array.isArray(z.blocking_reasons) && z.blocking_reasons.length > 0 && (
            <div className="reason-list">{z.blocking_reasons.map((r: string) => <StatusBadge key={r} tone="warning">{reasonText(r)}</StatusBadge>)}</div>
          )}
        </article>
      ))}
    </div>
  );
}

export function AlertsList({ alerts }: { alerts: unknown }) {
  if (!Array.isArray(alerts) || !alerts.length) return <p className="data-note">No alerts: nothing in the plan needs attention.</p>;
  return (
    <div className="alert-list">
      {alerts.map((a: Obj, i: number) => {
        const tone = a.severity === 'error' ? 'error' : a.severity === 'warning' ? 'warning' : 'info';
        return (
          <div key={i} className={`alert ${tone}`} role={tone === 'error' ? 'alert' : undefined}>
            {tone === 'info' ? <Info size={16} /> : <AlertTriangle size={16} />}
            <div>{a.message}<code>{a.code}</code></div>
          </div>
        );
      })}
    </div>
  );
}

/** Horizontal diverging bars for integrated-gradient attributions (logit units). Right = pushes risk up. */
export function AttributionBars({ items }: { items: unknown }) {
  if (!Array.isArray(items) || !items.length) return <p className="data-note">No attributions returned.</p>;
  const largest = Math.max(...items.map((x: Obj) => Math.abs(Number(x.attribution) || 0)), 1e-9);
  return (
    <div className="bars" aria-label="Feature attributions in logit units">
      {items.map((x: Obj) => {
        const value = Number(x.attribution) || 0;
        const width = `${(Math.abs(value) / largest) * 50}%`;
        return (
          <div className="bar-row" key={x.feature}>
            <span>{String(x.feature).replace(/_/g, ' ')}</span>
            <div className="bar-track"><div className={`bar-fill ${value >= 0 ? 'up' : 'down'}`} style={{ width }} /></div>
            <span className="bar-value">{value >= 0 ? '+' : ''}{value.toFixed(2)}</span>
          </div>
        );
      })}
      <p className="data-note">Bars to the right raise the predicted delay risk, bars to the left lower it. Units are model logits, not percentage points.</p>
    </div>
  );
}

/** Result of the anomaly-detection (autoencoder) telemetry check. */
export function TelemetryResult({ result }: { result: Obj }) {
  return (
    <div className="ent-group">
      <div className="ent-row">
        <h3>{result.is_anomaly ? 'Anomaly detected' : 'Reading looks normal'}</h3>
        <StatusBadge tone={result.is_anomaly ? 'danger' : 'success'}>{result.is_anomaly ? 'ANOMALY' : 'NORMAL'}{result.simulated ? ' · simulated fault' : ''}</StatusBadge>
      </div>
      <div className="kpi-row">
        <div className="kpi"><span>Reconstruction error</span><strong>{num(result.reconstruction_error, 4)}</strong><small>threshold {num(result.threshold, 4)}</small></div>
        <div className="kpi"><span>Capacity factor (heuristic)</span><strong>{num(result.capacity_factor, 2)}</strong><small>1.00 = full capacity</small></div>
        <div className="kpi"><span>Saved for scheduling?</span><strong>{result.persisted ? 'Yes' : 'No'}</strong><small>{result.work_center_code ?? 'no work center given'}</small></div>
      </div>
      <p className="data-note">{result.capacity_factor_basis}</p>
    </div>
  );
}
