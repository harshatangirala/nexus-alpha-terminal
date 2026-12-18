import { useEffect, useMemo, useRef, useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { api, qs } from "../api/http";
import type { DataStatus, Provenance } from "../api/types";
import { DepthCurve, LiquidityHeatmap, type BookFrame } from "../charts";
import { Empty, LinkChip, PanelHeader, Segmented, StatusTag } from "../components";
import { useInstrument, usePoll } from "../hooks";
import { fmtPrice, fmtVolume } from "../lib/format";
import { useTerminal, type LinkGroup } from "../store";

interface Level { price: number; qty: number; orders: number }
interface Snapshot {
  key: string; symbol: string; depth: number; bids: Level[]; asks: Level[]; note: string;
  metrics: { best_bid: number | null; best_ask: number | null; spread: number | null; spread_bps: number | null; mid: number | null;
    microprice: number | null; imbalance: Record<string, number | null>; bid_qty: number; ask_qty: number; crossed: boolean };
  prov: Provenance & { status: DataStatus };
}
interface Slip { available: boolean; vwap?: number | null; slippage_bps?: number | null; filled?: number; unfilled?: number; levels_used?: number; note?: string }

const HISTORY = 150;
const imb = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(0)}%`);

export function DepthPanel(props: IDockviewPanelProps) {
  const params = (props.params ?? {}) as { group?: LinkGroup };
  const group: LinkGroup = params.group ?? "A";
  const key = useTerminal((s) => s.selected[group]);
  const inst = useInstrument(key);
  const [depth, setDepth] = useState<"20" | "200">("20");
  const [side, setSide] = useState<"buy" | "sell">("buy");
  const [qty, setQty] = useState("1000");
  const { data, error } = usePoll(() => api<Snapshot>(`/api/v1/depth?${qs({ key, depth })}`), 500, [key, depth]);
  const snap = data && data.key === key && String(data.depth) === depth ? data : undefined;
  const frames = useRef<BookFrame[]>([]);
  const lastKey = useRef("");
  const [slip, setSlip] = useState<Slip | null>(null);

  // Collect a rolling local history for the heatmap (reset when the instrument or depth changes).
  const frame = useMemo(() => {
    if (!snap) return null;
    const id = `${snap.key}|${snap.depth}`;
    if (lastKey.current !== id) {
      frames.current = [];
      lastKey.current = id;
    }
    const f: BookFrame = { mid: snap.metrics.mid, bids: snap.bids.map((l) => [l.price, l.qty]), asks: snap.asks.map((l) => [l.price, l.qty]) };
    frames.current = [...frames.current.slice(-(HISTORY - 1)), f];
    return f;
  }, [snap]);

  useEffect(() => {
    const n = Number(qty);
    if (!key || !Number.isFinite(n) || n < 1) {
      setSlip(null);
      return;
    }
    const t = window.setTimeout(() => {
      api<Slip>(`/api/v1/depth/slippage?${qs({ key, depth, side, qty: Math.floor(n) })}`).then(setSlip, () => setSlip(null));
    }, 300);
    return () => window.clearTimeout(t);
  }, [key, depth, side, qty, snap?.prov.observed_at]);

  const cum = (levels: Level[]) => {
    let acc = 0;
    return levels.map((l) => (acc += l.qty));
  };
  const cb = snap ? cum(snap.bids) : [], ca = snap ? cum(snap.asks) : [];
  const maxCum = Math.max(1, cb[cb.length - 1] ?? 0, ca[ca.length - 1] ?? 0);
  const rows = snap ? Math.max(snap.bids.length, snap.asks.length) : 0;
  const tick = snap && snap.bids.length > 1 ? Math.abs(snap.bids[0].price - snap.bids[1].price) || 0.05 : 0.05;
  const m = snap?.metrics;
  const cur = inst?.currency ?? "INR";

  return (
    <div className="panel depth-panel" data-testid="depth-panel">
      <PanelHeader title={<><LinkChip group={group} onToggle={() => props.api.updateParameters({ ...params, group: group === "A" ? "B" : "A" })} />
        <span className="sym">{inst?.symbol ?? snap?.symbol ?? key.split(":").pop()}</span></>}
        right={snap && <StatusTag status={snap.prov.status} note={snap.prov.note} compact />}>
        <Segmented label="Depth levels" value={depth} onChange={setDepth} options={[{ value: "20", label: "20 levels" }, { value: "200", label: "200 (Pro)" }]} />
      </PanelHeader>
      <div className="opt-summary">
        <span>Bid <b className="num up">{fmtPrice(m?.best_bid, cur)}</b></span>
        <span>Ask <b className="num down">{fmtPrice(m?.best_ask, cur)}</b></span>
        <span>Spread <b className="num">{m?.spread != null ? `${m.spread.toFixed(2)} (${m.spread_bps?.toFixed(1)} bps)` : "—"}</b></span>
        <span title="Size-weighted top-of-book price: leans toward the side with less displayed size">Microprice <b className="num">{fmtPrice(m?.microprice, cur)}</b></span>
        <span title="(bid qty - ask qty) / (bid qty + ask qty) over the top N displayed levels">Imbalance L1/L5/L20 <b className="num">{imb(m?.imbalance["1"])} / {imb(m?.imbalance["5"])} / {imb(m?.imbalance["20"])}</b></span>
        <span>Displayed <b className="num">{fmtVolume(m?.bid_qty)} / {fmtVolume(m?.ask_qty)}</b></span>
      </div>
      {!snap && error && <Empty title="Depth unavailable" detail={error} />}
      {snap && rows === 0 && <Empty title="No depth" detail={snap.prov.note} />}
      {snap && rows > 0 && (
        <div className="depth-body">
          <div className="ladder" role="grid" aria-label="Order book ladder">
            <div className="lad-row lad-head"><span>Ord</span><span>Bid qty</span><span>Bid</span><span>Ask</span><span>Ask qty</span><span>Ord</span></div>
            {Array.from({ length: rows }, (_, i) => {
              const b = snap.bids[i], a = snap.asks[i];
              return (
                <div key={i} className="lad-row">
                  <span className="num muted">{b?.orders ?? ""}</span>
                  <span className="num" style={b ? { background: `linear-gradient(to left, rgb(from var(--green) r g b / 0.2) ${(cb[i] / maxCum) * 100}%, transparent 0)` } : undefined}>{b ? fmtVolume(b.qty) : ""}</span>
                  <span className="num up">{b ? b.price.toFixed(2) : ""}</span>
                  <span className="num down">{a ? a.price.toFixed(2) : ""}</span>
                  <span className="num" style={a ? { background: `linear-gradient(to right, rgb(from var(--rose) r g b / 0.2) ${(ca[i] / maxCum) * 100}%, transparent 0)` } : undefined}>{a ? fmtVolume(a.qty) : ""}</span>
                  <span className="num muted">{a?.orders ?? ""}</span>
                </div>
              );
            })}
          </div>
          <div className="depth-side">
            <div className="section-label">Cumulative depth</div>
            <DepthCurve bids={snap.bids.map((l, i) => [l.price, cb[i]])} asks={snap.asks.map((l, i) => [l.price, ca[i]])} />
            <div className="section-label">Liquidity heatmap <span className="muted">(local snapshots, {frames.current.length}/{HISTORY})</span></div>
            {frame && <LiquidityHeatmap frames={frames.current} tick={tick} />}
            <div className="section-label">Slippage estimate</div>
            <div className="slip-form">
              <Segmented label="Side" value={side} onChange={setSide} options={[{ value: "buy", label: "Buy" }, { value: "sell", label: "Sell" }]} />
              <label className="muted">qty <input aria-label="Quantity" inputMode="numeric" value={qty} onChange={(e) => setQty(e.target.value)} /></label>
              {slip?.available && (
                <span className="num">VWAP {slip.vwap?.toFixed(2) ?? "—"} · {slip.slippage_bps?.toFixed(1) ?? "—"} bps · {slip.levels_used} levels
                  {slip.unfilled ? <span className="warn"> · {fmtVolume(slip.unfilled)} not fillable from displayed depth</span> : null}</span>
              )}
            </div>
          </div>
        </div>
      )}
      <div className="panel-foot"><span className="muted" title={snap?.note}>Displayed depth only · not aggressor flow · cannot show intent</span>
        <span className="muted">{snap ? `${snap.bids.length}/${snap.asks.length} levels` : ""}</span></div>
    </div>
  );
}
