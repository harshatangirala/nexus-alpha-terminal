import { useState } from "react";
import { board, useTT, type IndexInfo } from "../data";
import { BreadthBar, Chg, go, IndexCard, MoverList, openChart, StockTable } from "../ui";
import { breadth, membersOf, movers, px } from "../util";

const FAMILY_ORDER = ["Alpha", "Momentum", "Quality", "Value", "Low volatility", "Multi-factor", "Equal weight", "Dividend",
  "High beta", "Growth", "Leveraged & inverse", "Other"];

export function Indices({ group, family }: { group: string; family?: string }) {
  useTT((s) => s.tick);
  const [sort, setSort] = useState<"default" | "chg" | "breadth">("default");
  const label = board.groups.find((g) => g.id === group)?.label ?? "All indices";
  let list = board.indices.filter((i) => group === "all" || i.group === group);
  if (family) list = list.filter((i) => (i.family ?? "Other") === family);
  const chg = (i: IndexInfo) => board.indexRow.get(i.id)?.chg ?? -999;
  if (sort === "chg") list = [...list].sort((a, b) => chg(b) - chg(a));
  if (sort === "breadth") list = [...list].sort((a, b) => adv(b) - adv(a));
  const sections: [string, IndexInfo[]][] = group === "strategy" && sort === "default" && !family
    ? FAMILY_ORDER.map((f) => [f, list.filter((i) => (i.family ?? "Other") === f)] as [string, IndexInfo[]]).filter(([, l]) => l.length)
    : [[family ?? label, list]];
  const live = list.filter((i) => board.indexRow.get(i.id)?.chg != null);
  const up = live.filter((i) => (board.indexRow.get(i.id)!.chg ?? 0) > 0).length;
  return (
    <>
      <div className="h1">
        <h1>{family ? `${family} indices` : label}</h1>
        <span className="sub">{list.length} indices · {up} up, {live.length - up} down</span>
        <div className="seg">
          {[["all", "All"], ...board.groups.map((g) => [g.id, g.label])].map(([id, l]) => (
            <button key={id} className={group === id && !family ? "on" : ""} onClick={() => go(`#/indices/${id}`)}>{l}</button>
          ))}
        </div>
        <div className="seg">
          {(["default", "chg", "breadth"] as const).map((s) => <button key={s} className={sort === s ? "on" : ""} onClick={() => setSort(s)}>
            {s === "default" ? "Grouped" : s === "chg" ? "By change" : "By breadth"}</button>)}
        </div>
      </div>
      {group === "strategy" && (
        <div className="chips" style={{ marginBottom: 6 }}>
          {FAMILY_ORDER.filter((f) => board.indices.some((i) => i.group === "strategy" && (i.family ?? "Other") === f)).map((f) => (
            <button key={f} className={`chip ${family === f ? "on" : ""}`} onClick={() => go(family === f ? "#/indices/strategy" : `#/indices/strategy/${encodeURIComponent(f)}`)}>{f}</button>
          ))}
        </div>
      )}
      {sections.map(([title, l]) => (
        <section key={title}>
          <div className="fam"><h2>{title}</h2><span className="muted">{l.length}</span><span className="line" /></div>
          <div className="igrid">{l.map((i) => <IndexCard key={i.id} ix={i} />)}</div>
        </section>
      ))}
      <p className="note" style={{ marginTop: 14 }}>
        Index values come from the Dhan live feed. Indices Dhan does not stream are shown as the equal-weighted change of their
        constituents (marked “EW constituents”), never as the official value. Constituents: niftyindices.com files, refreshed weekly.
      </p>
    </>
  );
}

function adv(i: IndexInfo): number {
  const b = breadth(membersOf(i.id));
  return b.n ? (b.adv - b.dec) / b.n : -2;
}

export function IndexDetail({ id }: { id: string }) {
  useTT((s) => s.tick);
  const ix = board.indexById.get(id);
  if (!ix) return <div className="empty">Unknown index.</div>;
  const r = board.indexRow.get(id);
  const rows = membersOf(id);
  const b = breadth(rows);
  const mv = movers(rows, 8);
  const sectors = new Map<string, number[]>();
  for (const m of rows) if (m.chg != null && m.industry) (sectors.get(m.industry) ?? sectors.set(m.industry, []).get(m.industry)!).push(m.chg);
  const sec = [...sectors.entries()].map(([k, v]) => [k, v.reduce((a, c) => a + c, 0) / v.length, v.length] as [string, number, number]).sort((a, c) => c[1] - a[1]);
  return (
    <>
      <div className="h1">
        <button className="iconbtn" onClick={() => history.back()}>←</button>
        <h1>{ix.long}</h1>
        {r?.last != null && <span className="strong num" style={{ fontSize: 18 }}>{px(r.last)}</span>}
        <span style={{ fontSize: 16, fontWeight: 800 }}><Chg v={r?.chg} /></span>
        <span className="tag">{board.groups.find((g) => g.id === ix.group)?.label}</span>
        {ix.family && <span className="tag">{ix.family}</span>}
        {ix.key && <button className="iconbtn" onClick={() => openChart(ix.key!)}>📈 Chart</button>}
        <span className="sub">{ix.source === "dhan" ? "live index value · Dhan" : ix.source === "constituents" ? "no live index feed: equal-weighted constituent change" : "no live source"}</span>
      </div>
      {rows.length > 0 ? (
        <>
          <div className="grid g4" style={{ marginBottom: 10 }}>
            <div className="card">
              <h3>Breadth <small>{b.n} priced of {ix.members.length}{ix.unmapped ? ` · ${ix.unmapped} not on Dhan` : ""}</small></h3>
              <BreadthBar adv={b.adv} dec={b.dec} unch={b.unch} />
              <div className="kv" style={{ marginTop: 8 }}><span>Advancing / declining</span><b><span className="up">{b.adv}</span> / <span className="dn">{b.dec}</span></b></div>
              <div className="kv"><span>Average member change</span><b><Chg v={b.avg} /></b></div>
              <div className="kv"><span>Above VWAP</span><b>{b.vwap != null ? `${b.vwap.toFixed(0)}%` : "—"}</b></div>
            </div>
            <div className="card"><h3><span className="up">Top gainers</span></h3><MoverList rows={mv.up.slice(0, 6)} showVol={false} /></div>
            <div className="card"><h3><span className="dn">Top losers</span></h3><MoverList rows={mv.down.slice(0, 6)} showVol={false} /></div>
            <div className="card">
              <h3>Industries inside</h3>
              <table className="ml"><tbody>{sec.slice(0, 9).map(([k, v, n]) => (
                <tr key={k}><td>{k} <span className="muted">({n})</span></td><td className="r"><Chg v={v} /></td></tr>
              ))}</tbody></table>
            </div>
          </div>
          <StockTable rows={rows} height="calc(100vh - 380px)" />
        </>
      ) : (
        <div className="card"><div className="empty">niftyindices.com publishes no constituent file for this index; only its live value is shown.</div></div>
      )}
    </>
  );
}
