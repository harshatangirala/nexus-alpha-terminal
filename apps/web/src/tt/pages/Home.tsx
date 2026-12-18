import { useState } from "react";
import { board, useTT } from "../data";
import { AlertRow, BreadthBar, Chg, go, IndexCard, MoverList, openChart } from "../ui";
import { BUCKET_LABEL, breadth, bucketRows, LISTS, membersOf, movers, num, pct, px, stocks, trending } from "../util";

const PULSE = ["nifty-50", "sensex", "nifty-bank", "nifty-fin-service", "nifty-midcap-150", "nifty-smlcap-250", "nifty-microcap250", "india-vix"];
const QUICK_INDEX = ["nifty-50", "nifty-bank", "nifty-it", "nifty-alpha-50", "nifty200momentm30", "nifty500momentm50", "nifty-pharma",
  "nifty-psu-bank", "nifty-metal", "nifty-auto", "nifty-fmcg", "nifty-realty"];

export function Home() {
  useTT((s) => s.tick);
  const alertTick = useTT((s) => s.alertTick);
  const [seg, setSeg] = useState("LARGE");
  const [ix, setIx] = useState("nifty-50");
  const all = stocks();
  const segRows = bucketRows(seg);
  const segMov = movers(segRows, 8);
  const ixRows = membersOf(ix);
  const ixMov = movers(ixRows, 7);
  const ixInfo = board.indexById.get(ix);
  const ixRow = board.indexRow.get(ix);
  const sectoral = board.indices.filter((i) => i.group === "sectoral" && board.indexRow.get(i.id)?.chg != null)
    .sort((a, b) => (board.indexRow.get(b.id)!.chg ?? 0) - (board.indexRow.get(a.id)!.chg ?? 0));
  const strat = board.indices.filter((i) => i.group === "strategy" && i.members.length && board.indexRow.get(i.id)?.chg != null)
    .sort((a, b) => (board.indexRow.get(b.id)!.chg ?? 0) - (board.indexRow.get(a.id)!.chg ?? 0));
  const trend = trending(all, 14);
  const [allAlerts, setAllAlerts] = useState(() => localStorage.getItem("tt.homeAlerts") === "all");
  const recent: typeof board.alerts = [];
  for (let k = board.alerts.length - 1; k >= 0 && recent.length < 40; k--) {
    if (allAlerts || board.alerts[k].sev >= 2) recent.push(board.alerts[k]);
  }
  const flipAlerts = (v: boolean) => { setAllAlerts(v); localStorage.setItem("tt.homeAlerts", v ? "all" : "notable"); };
  const newest = recent[0]?.id;
  return (
    <>
      <div className="pulse">
        {PULSE.map((id) => { const i = board.indexById.get(id); return i ? <IndexCard key={id} ix={i} /> : null; })}
      </div>
      <div className="breadth">
        {(["ALL", "LARGE", "MID", "SMALL", "MICRO"] as const).map((b) => {
          const br = breadth(bucketRows(b));
          return (
            <button key={b} className="btile" onClick={() => go(`#/stocks/${b}`)}>
              <div className="t"><span>{BUCKET_LABEL[b]}</span><Chg v={br.avg} /></div>
              <BreadthBar adv={br.adv} dec={br.dec} unch={br.unch} />
              <div className="s"><span className="up">{br.adv} up</span><span>{br.vwap != null ? `${br.vwap.toFixed(0)}% above VWAP` : ""}</span><span className="dn">{br.dec} down</span></div>
            </button>
          );
        })}
      </div>
      <div className="grid g3">
        <div className="grid" style={{ alignContent: "start" }}>
          <div className="card">
            <h3>🔥 Trending now <small>biggest 15-min moves for their size, weighted by volume</small></h3>
            <table className="ml"><tbody>
              {trend.map((r) => (
                <tr key={r.key} onClick={() => openChart(r.key)}>
                  <td><div className="sym">{r.sym} <span className="tag">{r.bucket}</span></div><div className="nm">{r.name}</div></td>
                  <td className="r num">{px(r.last)}</td>
                  <td className="r"><Chg v={r.chg} /></td>
                  <td className="r" title="15-minute change"><span className="muted">15m </span><Chg v={r.r15} /></td>
                  <td className="r num" title="Relative volume">{r.rvol != null ? `${num(r.rvol)}×` : ""}</td>
                </tr>
              ))}
              {!trend.length && <tr><td className="empty">Waiting for the first minutes of data…</td></tr>}
            </tbody></table>
          </div>
          <div className="card">
            <h3>
              <span>Gainers & losers by segment</span>
              <div className="seg">{["LARGE", "MID", "SMALL", "MICRO", "ALL"].map((b) => <button key={b} className={seg === b ? "on" : ""} onClick={() => setSeg(b)}>{BUCKET_LABEL[b]}</button>)}</div>
            </h3>
            <div className="cols2">
              <div><div className="tag up">TOP GAINERS</div><MoverList rows={segMov.up} showVol={false} /></div>
              <div><div className="tag dn">TOP LOSERS</div><MoverList rows={segMov.down} showVol={false} /></div>
            </div>
          </div>
        </div>
        <div className="grid" style={{ alignContent: "start" }}>
          <div className="card">
            <h3>
              <span>Gainers & losers by index</span>
              <select className="sel" value={ix} onChange={(e) => setIx(e.target.value)}>
                {board.groups.map((g) => (
                  <optgroup key={g.id} label={g.label}>
                    {board.indices.filter((i) => i.group === g.id && i.members.length).map((i) => <option key={i.id} value={i.id}>{i.long}</option>)}
                  </optgroup>
                ))}
              </select>
            </h3>
            <div className="chips" style={{ marginBottom: 8 }}>
              {QUICK_INDEX.map((id) => { const i = board.indexById.get(id); return i ? <button key={id} className={`chip ${ix === id ? "on" : ""}`} onClick={() => setIx(id)}>{i.name.replace("NIFTY ", "")}</button> : null; })}
            </div>
            {ixInfo && (
              <div style={{ display: "flex", gap: 10, alignItems: "baseline", marginBottom: 6 }}>
                <b className="strong" style={{ cursor: "pointer" }} onClick={() => go(`#/index/${ix}`)}>{ixInfo.long} ›</b>
                {ixRow?.last != null && <span className="num">{px(ixRow.last)}</span>}
                <Chg v={ixRow?.chg} />
                <span className="muted" style={{ marginLeft: "auto" }}>{(() => { const b = breadth(ixRows); return `${b.adv}↑ ${b.dec}↓`; })()}</span>
              </div>
            )}
            <div className="cols2">
              <div><div className="tag up">GAINERS</div><MoverList rows={ixMov.up} showVol={false} /></div>
              <div><div className="tag dn">LOSERS</div><MoverList rows={ixMov.down} showVol={false} /></div>
            </div>
          </div>
          <div className="card">
            <h3>Sector heat <small>{sectoral.length} sectoral indices</small></h3>
            <div style={{ display: "grid", gap: 4 }}>
              {sectoral.slice(0, 16).map((i) => {
                const r = board.indexRow.get(i.id)!;
                const w = Math.min(100, Math.abs(r.chg ?? 0) * 25);
                return (
                  <div key={i.id} style={{ display: "grid", gridTemplateColumns: "150px 1fr 64px", gap: 8, alignItems: "center", cursor: "pointer" }} onClick={() => go(`#/index/${i.id}`)}>
                    <span style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis", fontSize: 12 }}>{i.long.replace("Nifty ", "")}</span>
                    <div style={{ position: "relative", height: 10 }}>
                      <div style={{ position: "absolute", top: 0, bottom: 0, left: (r.chg ?? 0) >= 0 ? "50%" : `${50 - w / 2}%`, width: `${w / 2}%`, borderRadius: 3, background: (r.chg ?? 0) >= 0 ? "var(--up)" : "var(--dn)" }} />
                      <div style={{ position: "absolute", left: "50%", top: -2, bottom: -2, width: 1, background: "var(--line2)" }} />
                    </div>
                    <span className="r" style={{ textAlign: "right" }}><Chg v={r.chg} /></span>
                  </div>
                );
              })}
            </div>
          </div>
          <div className="card">
            <h3>Factor scoreboard <small>strategy indices today</small></h3>
            <div className="cols2">
              <div><div className="tag up">LEADING</div><FactorList ids={strat.slice(0, 6).map((i) => i.id)} /></div>
              <div><div className="tag dn">LAGGING</div><FactorList ids={strat.slice(-6).reverse().map((i) => i.id)} /></div>
            </div>
          </div>
        </div>
        <div className="grid" style={{ alignContent: "start" }}>
          <div className="card">
            <h3>⚡ Live alerts
              <span className="seg sm" style={{ marginLeft: "auto" }}>
                <button className={!allAlerts ? "on" : ""} onClick={() => flipAlerts(false)} title="Severity 2 and 3 only">Notable</button>
                <button className={allAlerts ? "on" : ""} onClick={() => flipAlerts(true)} title="Every alert, including info-level">All</button>
              </span>
              <small><a href="#/scanner">open scanner ›</a></small></h3>
            <div className="alist" key={alertTick}>
              {recent.map((a) => <AlertRow key={a.id} a={a} fresh={a.id === newest && Date.now() - a.ts < 10_000} />)}
              {!recent.length && <div className="empty">{allAlerts || !board.alerts.length ? "No alerts yet today. The scanner runs every second during market hours." : "No notable alerts yet. Switch to All for info-level events."}</div>}
            </div>
          </div>
          <div className="card">
            <h3>Auto watchlists <small><a href="#/watchlists">all ›</a></small></h3>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
              {LISTS.slice(0, 12).map((l) => {
                const n = l.pick(all).length;
                return (
                  <button key={l.id} className="btile" style={{ padding: "6px 9px" }} onClick={() => go(`#/watchlists/${l.id}`)} title={l.hint}>
                    <div className="t"><span className={l.tone === "up" ? "up" : l.tone === "dn" ? "dn" : ""} style={{ fontSize: 12 }}>{l.label}</span><b>{n}</b></div>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}

function FactorList({ ids }: { ids: string[] }) {
  return (
    <table className="ml"><tbody>
      {ids.map((id) => {
        const i = board.indexById.get(id)!;
        const r = board.indexRow.get(id);
        return (
          <tr key={id} onClick={() => go(`#/index/${id}`)}>
            <td><div className="sym" style={{ fontSize: 11.5 }}>{i.long.replace("Nifty ", "")}</div><div className="nm">{i.family}</div></td>
            <td className="r">{r?.chg != null ? <span className={r.chg >= 0 ? "up num" : "dn num"}>{pct(r.chg)}</span> : "—"}</td>
          </tr>
        );
      })}
    </tbody></table>
  );
}
