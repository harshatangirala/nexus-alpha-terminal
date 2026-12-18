import type { IDockviewPanelProps } from "dockview-react";
import { api, qs } from "../api/http";
import type { DataStatus, Provenance } from "../api/types";
import { Empty, LinkChip, PanelHeader, StatusTag } from "../components";
import { useInstrument, usePoll, useSize } from "../hooks";
import { fmtPrice, fmtVolume } from "../lib/format";
import { useTerminal, type LinkGroup } from "../store";

interface Lvl { bid_qty: number; ask_qty: number; bid_orders: number; ask_orders: number; bid: number; ask: number }
interface Cas {
  key: string; symbol: string; name: string; available: boolean;
  iep: number | null; ref_price: number | null; buy_qty: number | null; sell_qty: number | null; imbalance: number | null;
  matched_qty: number | null; deviation_pct: number | null; imbalance_side: "buy" | "sell" | null; imbalance_share: number | null;
  depth: Lvl[]; history: { t: string; iep: number }[]; indices: { name: string; value: number; at: string; vs_last_pct: number | null }[];
  step?: number; steps?: number; prov: Provenance & { status: DataStatus };
}

function IepLine({ points, ref }: { points: number[]; ref: number | null }) {
  const [box, size] = useSize<HTMLDivElement>();
  const w = Math.max(size.width, 120), h = 96, pad = 6;
  const vals = ref != null ? [...points, ref] : points;
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const span = hi - lo || Math.max(1e-6, Math.abs(hi) * 1e-4);
  const y = (v: number) => pad + (h - 2 * pad) * (1 - (v - lo) / span);
  const x = (i: number) => pad + (w - 2 * pad) * (points.length > 1 ? i / (points.length - 1) : 0);
  return (
    <div ref={box} className="iep-line">
      <svg width={w} height={h} role="img" aria-label="Indicative equilibrium price during the auction">
        {ref != null && <line x1={pad} x2={w - pad} y1={y(ref)} y2={y(ref)} className="ref" />}
        {points.length > 1 && <polyline points={points.map((v, i) => `${x(i)},${y(v)}`).join(" ")} className="iep" />}
        {points.length > 0 && <circle cx={x(points.length - 1)} cy={y(points[points.length - 1])} r={3} className="iep-dot" />}
      </svg>
    </div>
  );
}

export function AuctionPanel(props: IDockviewPanelProps) {
  const params = (props.params ?? {}) as { group?: LinkGroup };
  const group: LinkGroup = params.group ?? "A";
  const key = useTerminal((s) => s.selected[group]);
  const inst = useInstrument(key);
  const { data, error } = usePoll(() => api<Cas>(`/api/v1/cas?${qs({ key })}`), 2000, [key]);
  const c = data?.key === key ? data : undefined;
  const cur = inst?.currency ?? "INR";
  const total = (c?.buy_qty ?? 0) + (c?.sell_qty ?? 0);
  const buyShare = total ? ((c?.buy_qty ?? 0) / total) * 100 : 50;
  const dev = c?.deviation_pct;

  return (
    <div className="panel" data-testid="auction-panel">
      <PanelHeader title={<><LinkChip group={group} onToggle={() => props.api.updateParameters({ ...params, group: group === "A" ? "B" : "A" })} />
        <span className="sym">{inst?.symbol ?? c?.symbol ?? key.split(":").pop()}</span><span className="muted">closing auction</span></>}
        right={c && <StatusTag status={c.prov.status} note={c.prov.note} compact />} />
      {!c && error && <Empty title="Auction data unavailable" detail={error} />}
      {c && !c.available && <Empty title="No auction data" detail={c.prov.note} />}
      {c?.available && (
        <div className="scroll">
          <div className="opt-summary">
            <span title="Indicative equilibrium price: the price that would maximise matched quantity right now">IEP <b className="num">{fmtPrice(c.iep, cur)}</b></span>
            <span>Reference <b className="num">{fmtPrice(c.ref_price, cur)}</b></span>
            <span>vs reference <b className={`num ${dev == null ? "" : dev >= 0 ? "up" : "down"}`}>{dev == null ? "—" : `${dev >= 0 ? "+" : "−"}${Math.abs(dev).toFixed(2)}%`}</b></span>
            <span>Matched <b className="num">{fmtVolume(c.matched_qty)}</b></span>
            <span>Imbalance <b className={`num ${c.imbalance_side === "buy" ? "up" : c.imbalance_side === "sell" ? "down" : ""}`}>
              {c.imbalance ? `${c.imbalance_side === "buy" ? "buy" : "sell"} ${fmtVolume(Math.abs(c.imbalance))}` : "none"}
              {c.imbalance_share != null ? ` (${(c.imbalance_share * 100).toFixed(0)}%)` : ""}</b></span>
            {c.steps ? <span className="muted">step {(c.step ?? 0) + 1}/{c.steps}</span> : null}
          </div>
          <div className="auction-bar" role="img" aria-label={`Buy ${buyShare.toFixed(0)}% of quantity at the IEP`}>
            <div className="buy" style={{ width: `${buyShare}%` }}>Buy {fmtVolume(c.buy_qty)}</div>
            <div className="sell" style={{ width: `${100 - buyShare}%` }}>Sell {fmtVolume(c.sell_qty)}</div>
          </div>
          <div className="section-label">IEP during the auction <span className="muted">(dashed line: reference price)</span></div>
          <IepLine points={c.history.map((h) => h.iep)} ref={c.ref_price} />
          <div className="section-label">Auction depth (5 levels)</div>
          <div className="ladder" role="grid" aria-label="Auction depth">
            <div className="lad-row lad-head"><span>Ord</span><span>Bid qty</span><span>Bid</span><span>Ask</span><span>Ask qty</span><span>Ord</span></div>
            {c.depth.map((l, i) => (
              <div key={i} className="lad-row">
                <span className="num muted">{l.bid_orders || ""}</span><span className="num">{fmtVolume(l.bid_qty)}</span>
                <span className="num up">{l.bid ? l.bid.toFixed(2) : ""}</span><span className="num down">{l.ask ? l.ask.toFixed(2) : ""}</span>
                <span className="num">{fmtVolume(l.ask_qty)}</span><span className="num muted">{l.ask_orders || ""}</span>
              </div>
            ))}
          </div>
          {c.indices.length > 0 && (
            <>
              <div className="section-label">Indicative index closes</div>
              <div className="table">
                {c.indices.map((i) => (
                  <div key={i.name} className="tr"><span className="td">{i.name}</span><span className="td r num">{i.value.toLocaleString("en-IN", { maximumFractionDigits: 2 })}</span>
                    <span className="td r num muted">{i.vs_last_pct == null ? "" : `${i.vs_last_pct >= 0 ? "+" : "−"}${Math.abs(i.vs_last_pct).toFixed(2)}% vs last`}</span><span /></div>
                ))}
              </div>
            </>
          )}
        </div>
      )}
      <div className="panel-foot"><span className="muted">{c?.prov.note ?? "Closing auction session (NSE equities). Indicative values change until the auction ends."}</span></div>
    </div>
  );
}
