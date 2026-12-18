import { useState } from "react";
import { useTT, type Row } from "../data";
import { Chg, openChart } from "../ui";
import { BUCKET_LABEL, bucketRows, pct } from "../util";

export function heat(chg: number | null): string {
  if (chg == null) return "#1e2533";
  const x = Math.max(-4, Math.min(4, chg)) / 4;
  const a = Math.abs(x);
  const base = [30, 37, 51];
  const tgt = x >= 0 ? [22, 163, 74] : [225, 29, 72];
  const c = base.map((b, i) => Math.round(b + (tgt[i] - b) * (0.25 + 0.75 * a)));
  return a < 0.02 ? "#2a3242" : `rgb(${c[0]},${c[1]},${c[2]})`;
}

export function Heatmap() {
  useTT((s) => s.tick);
  const [bucket, setBucket] = useState("LARGE");
  const [size, setSize] = useState<"val" | "eq">("val");
  const rows = bucketRows(bucket).filter((r) => r.chg != null);
  const groups = new Map<string, Row[]>();
  for (const r of rows) (groups.get(r.industry || "Other") ?? groups.set(r.industry || "Other", []).get(r.industry || "Other")!).push(r);
  const list = [...groups.entries()].map(([k, v]) => {
    const tv = v.reduce((a, r) => a + (r.val ?? 0), 0);
    const avg = v.reduce((a, r) => a + (r.chg ?? 0), 0) / v.length;
    return { k, v: v.sort((a, b) => (b.val ?? 0) - (a.val ?? 0)), tv, avg };
  }).sort((a, b) => b.tv - a.tv);
  const maxVal = Math.max(1, ...rows.map((r) => r.val ?? 0));
  return (
    <>
      <div className="h1">
        <h1>Heatmap</h1>
        <span className="sub">{rows.length} stocks by industry · colour = change today · size = turnover</span>
        <div className="seg">{["LARGE", "MID", "SMALL", "MICRO", "ALL"].map((b) => <button key={b} className={bucket === b ? "on" : ""} onClick={() => setBucket(b)}>{BUCKET_LABEL[b]}</button>)}</div>
        <div className="seg"><button className={size === "val" ? "on" : ""} onClick={() => setSize("val")}>Size: turnover</button><button className={size === "eq" ? "on" : ""} onClick={() => setSize("eq")}>Equal</button></div>
        <div className="legend">{[-4, -2, -1, 0, 1, 2, 4].map((v) => <span key={v} style={{ display: "inline-flex", flexDirection: "column", alignItems: "center" }}><i style={{ background: heat(v) }} />{v}%</span>)}</div>
      </div>
      <div className="hm">
        {list.map((g) => (
          <div key={g.k} className="hmg">
            <h4>{g.k} <Chg v={g.avg} /> <span className="muted" style={{ fontWeight: 400 }}>{g.v.length} stocks</span></h4>
            <div className="hmt">
              {g.v.map((r) => {
                const w = size === "eq" ? 78 : Math.round(64 + 150 * Math.sqrt((r.val ?? 0) / maxVal));
                return (
                  <button key={r.key} style={{ background: heat(r.chg), width: w }} onClick={() => openChart(r.key)} title={`${r.name} ${pct(r.chg)}`}>
                    <b>{r.sym}</b><span>{pct(r.chg)}</span>
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </div>
    </>
  );
}
