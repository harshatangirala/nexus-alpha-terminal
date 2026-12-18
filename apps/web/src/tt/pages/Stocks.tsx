import { useMemo, useState } from "react";
import { board, usePrefs, useTT, type Row } from "../data";
import { BreadthBar, Chg, go, StockTable } from "../ui";
import { BUCKET_LABEL, breadth, bucketRows, membersOf } from "../util";

const QUICK: { id: string; label: string; f: (r: Row) => boolean }[] = [
  { id: "all", label: "All", f: () => true },
  { id: "gain", label: "Gainers", f: (r) => (r.chg ?? 0) > 0 },
  { id: "lose", label: "Losers", f: (r) => (r.chg ?? 0) < 0 },
  { id: "rvol", label: "RVOL ≥ 2", f: (r) => (r.rvol ?? 0) >= 2 },
  { id: "vwap", label: "Above VWAP", f: (r) => (r.vw ?? 0) > 0 },
  { id: "bvwap", label: "Below VWAP", f: (r) => (r.vw ?? 0) < 0 },
  { id: "hod", label: "Near day high", f: (r) => r.last != null && r.hi != null && r.last >= r.hi * 0.995 },
  { id: "lod", label: "Near day low", f: (r) => r.last != null && r.lo != null && r.last <= r.lo * 1.005 },
  { id: "w52", label: "52W high zone", f: (r) => (r.w52 ?? 0) >= 95 },
  { id: "mom", label: "Momentum", f: (r) => Math.abs(r.sc ?? 0) >= 1.5 },
  { id: "watch", label: "★ My watchlist", f: (r) => usePrefs.getState().watch.includes(r.key) },
];

export function Stocks({ bucket }: { bucket: string }) {
  useTT((s) => s.tick);
  const [q, setQ] = useState("");
  const [quick, setQuick] = useState("all");
  const [industry, setIndustry] = useState("");
  const [index, setIndex] = useState("");
  const base = bucketRows(bucket);
  const industries = useMemo(() => [...new Set(base.map((r) => r.industry).filter(Boolean))].sort(), [bucket, base.length]);
  const qf = QUICK.find((x) => x.id === quick)!;
  const inIndex = index ? new Set(membersOf(index).map((r) => r.key)) : null;
  const needle = q.trim().toUpperCase();
  const rows = base.filter((r) => qf.f(r) && (!industry || r.industry === industry) && (!inIndex || inIndex.has(r.key))
    && (!needle || r.sym.includes(needle) || r.name.toUpperCase().includes(needle)));
  const br = breadth(rows);
  return (
    <>
      <div className="h1">
        <h1>{BUCKET_LABEL[bucket] ?? bucket} stocks</h1>
        <span className="sub">{rows.length} of {base.length} · live from the Dhan feed</span>
        <div className="seg">
          {["ALL", "LARGE", "MID", "SMALL", "MICRO", "OTHER"].map((b) => <button key={b} className={bucket === b ? "on" : ""} onClick={() => go(`#/stocks/${b}`)}>{BUCKET_LABEL[b]}</button>)}
        </div>
        <div style={{ width: 200 }}><BreadthBar adv={br.adv} dec={br.dec} unch={br.unch} /></div>
        <span className="muted"><span className="up">{br.adv}↑</span> <span className="dn">{br.dec}↓</span> · avg <Chg v={br.avg} /></span>
      </div>
      <div className="toolbar">
        <input className="inp" placeholder="Filter symbol or name…" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 200 }} />
        <div className="chips">{QUICK.map((x) => <button key={x.id} className={`chip ${quick === x.id ? "on" : ""}`} onClick={() => setQuick(x.id)}>{x.label}</button>)}</div>
        <select className="sel" value={industry} onChange={(e) => setIndustry(e.target.value)}>
          <option value="">All industries</option>
          {industries.map((i) => <option key={i}>{i}</option>)}
        </select>
        <select className="sel" value={index} onChange={(e) => setIndex(e.target.value)}>
          <option value="">Any index</option>
          {board.groups.map((g) => (
            <optgroup key={g.id} label={g.label}>
              {board.indices.filter((i) => i.group === g.id && i.members.length).map((i) => <option key={i.id} value={i.id}>{i.long}</option>)}
            </optgroup>
          ))}
        </select>
      </div>
      <StockTable rows={rows} />
    </>
  );
}
