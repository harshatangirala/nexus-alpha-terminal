import { useLayoutEffect, useRef, useState } from "react";
import { api } from "../api/http";
import type { TickerItem } from "../api/types";
import { openChart } from "../dock";
import { usePoll } from "../hooks";
import { useTerminal } from "../store";

const SPEED = { slow: 35, normal: 60, fast: 95 } as const;          // pixels per second
const GROUP_LABEL: Record<string, string> = { INDIA: "INDIA", MCX: "COMMODITIES", GLOBAL: "GLOBAL" };

function Item({ x, mode }: { x: TickerItem; mode: string | null }) {
  const pct = x.change_pct;
  const dir = pct === null || pct === undefined ? "flat" : pct > 0 ? "up" : pct < 0 ? "down" : "flat";
  const val = x.value >= 1000 ? x.value.toLocaleString("en-IN", { maximumFractionDigits: 0 }) : x.value.toLocaleString("en-IN", { maximumFractionDigits: 2 });
  const tip = `${x.label}: ${x.source}${x.status !== "LIVE" ? ` (${x.status.toLowerCase()}, ${x.asof.slice(0, 10)})` : ""}${x.key ? " - click for the chart" : ""}`;
  return (
    <button type="button" className={`tk ${dir}`} title={tip} disabled={!x.key} onClick={() => x.key && openChart(x.key)}>
      <span className="tk-label">{x.label}</span>
      <span className="tk-val num">{val}{x.unit === "%" ? "%" : ""}</span>
      {x.unit === "%" && x.change_abs !== null && x.change_abs !== undefined ? (
        <span className="tk-chg num">{x.change_abs >= 0 ? "▲" : "▼"} {Math.abs(x.change_abs * 100).toFixed(0)} bp</span>
      ) : pct !== null && pct !== undefined ? (
        <span className="tk-chg num">{pct > 0 ? "▲" : pct < 0 ? "▼" : "•"} {Math.abs(pct).toFixed(2)}%</span>
      ) : null}
      {(x.status === "SIMULATED" || mode === "DEMO") && <span className="tk-sim">SIM</span>}
      {x.status === "DELAYED" && <span className="tk-eod">EOD</span>}
    </button>
  );
}

export function TickerTape() {
  const { data } = usePoll(() => api<TickerItem[]>("/api/v1/ticker"), 5000, []);
  const speed = useTerminal((s) => s.tickerSpeed);
  const setSpeed = useTerminal((s) => s.setTickerSpeed);
  const mode = useTerminal((s) => s.mode);
  const track = useRef<HTMLDivElement>(null);
  const [dur, setDur] = useState(60);
  const items = data ?? [];
  useLayoutEffect(() => {
    const w = (track.current?.scrollWidth ?? 0) / 2;
    if (w > 0) setDur(Math.max(20, w / SPEED[speed]));
  }, [items.length, speed]);
  const groups: [string, TickerItem[]][] = (["INDIA", "MCX", "GLOBAL"] as const).map((g) => [g, items.filter((x) => x.group === g)] as [string, TickerItem[]]).filter(([, v]) => v.length > 0);
  const strip = (copy: number) => groups.map(([g, v]) => (
    <span key={`${copy}-${g}`} className="tk-group">
      <span className={`tk-title g-${g.toLowerCase()}`}>{GROUP_LABEL[g]}</span>
      {v.map((x) => <Item key={`${copy}-${x.label}`} x={x} mode={mode} />)}
    </span>
  ));
  return (
    <div className="ticker" role="marquee" aria-label="Global market ticker" data-testid="ribbon">
      <div className="tk-viewport">
        <div ref={track} className="tk-track" style={{ animationDuration: `${dur}s` }}>
          {strip(0)}
          <span aria-hidden="true" className="tk-copy">{strip(1)}</span>
        </div>
      </div>
      <div className="tk-speed" role="radiogroup" aria-label="Ticker speed">
        {(["slow", "normal", "fast"] as const).map((s) => (
          <button key={s} type="button" role="radio" aria-checked={speed === s} className={speed === s ? "on" : ""} onClick={() => setSpeed(s)}
            title={`Scroll ${s} (hover the tape to pause)`}>{s === "slow" ? "◂" : s === "normal" ? "▸" : "▸▸"}</button>
        ))}
      </div>
    </div>
  );
}
