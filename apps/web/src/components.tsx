import type { ReactNode } from "react";
import type { DataStatus, Provenance } from "./api/types";
import { ARROW, direction, fmtClock, fmtPct, fmtSigned } from "./lib/format";

const STATUS_LABEL: Record<DataStatus, string> = {
  LIVE: "LIVE", DELAYED: "DELAYED", CLOSED: "CLOSED", STALE: "STALE", SIMULATED: "SIMULATED", UNAVAILABLE: "N/A",
};
const STATUS_ICON: Record<DataStatus, string> = {
  LIVE: "●", DELAYED: "◔", CLOSED: "■", STALE: "▲", SIMULATED: "◇", UNAVAILABLE: "∅",
};
const STATUS_HELP: Record<DataStatus, string> = {
  LIVE: "Live from the provider during the trading session",
  DELAYED: "Delayed by the provider",
  CLOSED: "Market closed - last available value",
  STALE: "No fresh update within the staleness window - last value kept",
  SIMULATED: "Simulated demo data - not market data",
  UNAVAILABLE: "No licensed source configured for this value",
};

export function StatusTag({ status, note, compact = false }: { status: DataStatus; note?: string | null; compact?: boolean }) {
  return (
    <span className={`tag tag-${status.toLowerCase()}`} title={note ? `${STATUS_HELP[status]}. ${note}` : STATUS_HELP[status]}
      data-status={status}>
      <span aria-hidden="true">{STATUS_ICON[status]}</span>
      {compact && status === "SIMULATED" ? "SIM" : STATUS_LABEL[status]}
    </span>
  );
}

/** Change with sign, arrow and text - never colour alone. */
export function Delta({ change, pct, digits = 2, showAbs = true }: { change?: number | null; pct?: number | null; digits?: number; showAbs?: boolean }) {
  const dir = direction(pct ?? change);
  return (
    <span className={`delta ${dir}`}>
      <span aria-hidden="true" className="arrow">{ARROW[dir]}</span>
      {showAbs && change !== undefined && <span>{fmtSigned(change, digits)}</span>}
      {pct !== undefined && <span>{showAbs ? `(${fmtPct(pct)})` : fmtPct(pct)}</span>}
    </span>
  );
}

export function SourceLine({ prov, tz = "Asia/Kolkata", extra }: { prov?: Provenance | null; tz?: string; extra?: ReactNode }) {
  if (!prov) return null;
  const as = prov.exchange_ts ?? prov.observed_at;
  return (
    <span className="source" title={prov.note ?? undefined}>
      <span>{prov.provider === "demo" ? "demo generator" : prov.provider === "none" ? "no source" : prov.provider}</span>
      <span className="sep">·</span>
      <span>as of {fmtClock(as, tz, true)} {tz === "Asia/Kolkata" ? "IST" : "ET"}</span>
      {extra}
    </span>
  );
}

/** Panel toolbar. The dock tab already shows the panel name, so `title` is for context (symbol, list name). */
export function PanelHeader({ title, children, right }: { title?: ReactNode; children?: ReactNode; right?: ReactNode }) {
  return (
    <div className="panel-head">
      {title && <div className="panel-title">{title}</div>}
      <div className="panel-tools">{children}</div>
      {right && <div className="panel-right">{right}</div>}
    </div>
  );
}

export function Empty({ title, detail }: { title: string; detail?: ReactNode }) {
  return (
    <div className="empty" role="status">
      <div className="empty-title">{title}</div>
      {detail && <div className="empty-detail">{detail}</div>}
    </div>
  );
}

export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div className="seg" role="radiogroup" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} role="radio" aria-checked={o.value === value} className={o.value === value ? "on" : ""}
          onClick={() => onChange(o.value)} type="button">
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function LinkChip({ group, onToggle }: { group: string; onToggle: () => void }) {
  return (
    <button type="button" className={`link-chip link-${group}`} onClick={onToggle}
      title={`Link group ${group}: panels in the same group follow the same instrument. Click to switch.`}>
      {group}
    </button>
  );
}
