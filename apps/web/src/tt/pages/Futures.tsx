// Futures section: every NSE/BSE futures contract on the live stream (near, next and far month), with basis, carry,
// open-interest change and the price/OI buildup, plus a detail page per underlying (term structure, spreads, rollover,
// intraday price + OI and the daily buildup history).
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { board, useTT, type Row } from "../data";
import { Chg, go, openChart, Star, StockTable, type Col } from "../ui";
import { cls, crore, num, px, vol } from "../util";
import { BU_SHORT, BuTag, LineChart, dm, hm, rollover, signed, spotOf } from "../deriv";

export const INDEX_FUTS = ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX", "BANKEX"];
const SER_LABEL: Record<number, string> = { 1: "Near", 2: "Next", 3: "Far" };

const contracts = (r: Row) => (r.vol != null && r.lot ? r.vol / r.lot : null);
const undName = (r: Row) => spotOf(r)?.name || r.und || r.sym;

export const FUT_COLS: Col[] = [
  { id: "star", label: "", w: "26px", cell: (r) => <Star k={r.key} /> },
  { id: "sym", label: "Contract", w: "minmax(150px, 1.4fr)", sort: (r) => r.sym, cell: (r) => (
    <div className="symc">
      <b>{r.sym} <button className="lnk" title="Futures detail" onClick={(e) => { e.stopPropagation(); go(`#/future/${r.und}`); }}>detail ›</button></b>
      <span>{undName(r)} · exp {r.exp}</span>
    </div>) },
  { id: "last", label: "LTP", w: "90px", right: true, sort: (r) => r.last, cell: (r) => <span className="num strong">{px(r.last)}</span> },
  { id: "chg", label: "Chg %", w: "70px", right: true, sort: (r) => r.chg, cell: (r) => <Chg v={r.chg} /> },
  { id: "spot", label: "Spot", w: "86px", right: true, sort: (r) => spotOf(r)?.last ?? null, cell: (r) => <span className="num muted">{px(spotOf(r)?.last)}</span> },
  { id: "bas", label: "Basis", w: "70px", right: true, sort: (r) => r.bas, title: "Futures minus spot, in points",
    cell: (r) => <span className={`num ${cls(r.bas)}`}>{signed(r.bas, 2)}</span> },
  { id: "basp", label: "Basis %", w: "66px", right: true, sort: (r) => r.basp, title: "Premium (+) or discount (−) to spot",
    cell: (r) => <span className={`num ${cls(r.basp)}`}>{r.basp == null ? "—" : `${signed(r.basp, 2)}%`}</span> },
  { id: "cry", label: "Carry", w: "62px", right: true, sort: (r) => r.cry, title: "Annualised cost of carry implied by the futures price: ln(F/S)/T",
    cell: (r) => <span className={`num ${(r.cry ?? 0) < 0 ? "dn" : ""}`}>{r.cry == null ? "—" : `${num(r.cry, 1)}%`}</span> },
  { id: "oi", label: "OI", w: "74px", right: true, sort: (r) => r.oi, title: "Open interest (units)", cell: (r) => <span className="num">{vol(r.oi)}</span> },
  { id: "oic", label: "OI chg", w: "68px", right: true, sort: (r) => r.oic, title: "Open interest change vs the previous session",
    cell: (r) => <Chg v={r.oic} d={1} /> },
  { id: "bu", label: "Buildup", w: "112px", sort: (r) => r.bu, title: "Price and OI direction today", cell: (r) => <BuTag v={r.bu} /> },
  { id: "ct", label: "Contracts", w: "76px", right: true, sort: contracts, title: "Contracts traded today (volume ÷ lot size)",
    cell: (r) => <span className="num muted">{vol(contracts(r))}</span> },
  { id: "val", label: "Turnover", w: "80px", right: true, sort: (r) => r.val, cell: (r) => <span className="num muted">{crore(r.val)}</span> },
  { id: "vw", label: "vs VWAP", w: "66px", right: true, sort: (r) => r.vw, cell: (r) => <Chg v={r.vw} /> },
  { id: "dte", label: "Days", w: "50px", right: true, sort: (r) => r.dte, title: "Calendar days to expiry", cell: (r) => <span className="num muted">{num(r.dte, 1)}</span> },
  { id: "roll", label: "Rollover", w: "66px", right: true, sort: (r) => rollover(r.und!), title: "Share of the underlying's futures OI in next and far months",
    cell: (r) => { const v = rollover(r.und!); return <span className="num muted">{v == null ? "—" : `${num(v, 1)}%`}</span>; } },
];

// ------------------------------------------------------------------ overview
export function Futures({ tab }: { tab: string }) {
  const tick = useTT((s) => s.tick);
  const [ser, setSer] = useState(1);
  const [bu, setBu] = useState<number | null>(null);
  const [q, setQ] = useState("");
  const all = board.futs;
  const near = all.filter((r) => r.ser === 1);
  const nearStk = near.filter((r) => r.uk !== "I");
  const rows = useMemo(() => {
    let l = all.filter((r) => r.ser === ser);
    if (tab === "index") l = l.filter((r) => r.uk === "I");
    else if (tab === "stock") l = l.filter((r) => r.uk !== "I");
    if (bu != null) l = l.filter((r) => r.bu === bu);
    const n = q.trim().toUpperCase();
    if (n) l = l.filter((r) => r.und!.includes(n) || undName(r).toUpperCase().includes(n));
    return l;
  }, [all, ser, tab, bu, q, tick]);
  const priced = all.filter((r) => r.last != null).length;
  const withOi = near.filter((r) => r.oic != null).length;
  const count = (b: number) => nearStk.filter((r) => r.bu === b).length;
  const mood = count(1) + count(3) - count(2) - count(4);
  if (!all.length) return <div className="empty">No futures loaded yet. The instrument master is still loading, or Dhan has not answered.</div>;
  return (
    <>
      <div className="h1">
        <h1>Futures</h1>
        <span className="sub">{all.length} contracts · {near.length} underlyings · {priced} priced live · OI change for {withOi}/{near.length}</span>
        <div className="seg">
          {[["all", "All"], ["index", "Index"], ["stock", "Stock"]].map(([id, l]) => (
            <button key={id} className={tab === id ? "on" : ""} onClick={() => go(`#/futures/${id}`)}>{l}</button>))}
        </div>
        <span className={`pill ${mood > 0 ? "ok" : mood < 0 ? "bad" : ""}`} title="Stock futures, near month: (long buildup + short covering) − (short buildup + long unwinding)">
          <span className="dot" />Bias {mood > 0 ? "bullish" : mood < 0 ? "bearish" : "flat"} {signed(mood, 0)}
        </span>
      </div>

      <div className="fgrid">
        {INDEX_FUTS.map((s) => { const r = board.futByUnd.get(s)?.[0]; return r ? <IndexFutCard key={s} r={r} /> : null; })}
      </div>

      <div className="fam"><h2>Buildup · near month</h2><span className="muted">price direction × open-interest direction vs the previous session</span><span className="line" /></div>
      <div className="quad">
        {[1, 3, 2, 4].map((b) => <BuildupBox key={b} b={b} rows={near.filter((r) => r.bu === b)} on={bu === b} toggle={() => setBu(bu === b ? null : b)} />)}
      </div>

      <div className="fam"><h2>Movers · near month</h2><span className="line" /></div>
      <div className="lgrid">
        <FList title="Top gainers" rows={pick(near, (r) => r.chg, -1)} val={(r) => <Chg v={r.chg} />} sub={(r) => <span className="muted">OI <Chg v={r.oic} d={1} /></span>} />
        <FList title="Top losers" rows={pick(near, (r) => r.chg, 1)} val={(r) => <Chg v={r.chg} />} sub={(r) => <span className="muted">OI <Chg v={r.oic} d={1} /></span>} />
        <FList title="OI gainers" hint="largest rise in open interest" rows={pick(near.filter(liquid), (r) => r.oic, -1)} val={(r) => <Chg v={r.oic} d={1} />} sub={(r) => <Chg v={r.chg} />} />
        <FList title="OI losers" hint="largest fall in open interest" rows={pick(near.filter(liquid), (r) => r.oic, 1)} val={(r) => <Chg v={r.oic} d={1} />} sub={(r) => <Chg v={r.chg} />} />
        <FList title="Most active" hint="turnover today" rows={pick(near, (r) => r.val, -1)} val={(r) => <span className="num">{crore(r.val)}</span>} sub={(r) => <Chg v={r.chg} />} />
        <FList title="Highest premium" hint="basis % over spot" rows={pick(near.filter((r) => (r.dte ?? 0) > 1), (r) => r.basp, -1)}
          val={(r) => <span className="num up">{signed(r.basp, 2)}%</span>} sub={(r) => <span className="muted num">carry {num(r.cry, 1)}%</span>} />
        <FList title="Highest discount" hint="futures below spot" rows={pick(near.filter((r) => (r.dte ?? 0) > 1), (r) => r.basp, 1)}
          val={(r) => <span className={`num ${cls(r.basp)}`}>{signed(r.basp, 2)}%</span>} sub={(r) => <span className="muted num">carry {num(r.cry, 1)}%</span>} />
        <FList title="Highest rollover" hint="OI already in next/far month" rows={pick(near, (r) => rollover(r.und!), -1)}
          val={(r) => <span className="num">{num(rollover(r.und!), 1)}%</span>} sub={(r) => <span className="muted num">{num(r.dte, 0)}d left</span>} />
      </div>

      <div className="fam"><h2>All futures</h2><span className="line" /></div>
      <div className="h1" style={{ margin: "0 0 8px" }}>
        <div className="seg">{[1, 2, 3].map((s) => <button key={s} className={ser === s ? "on" : ""} onClick={() => setSer(s)}>{SER_LABEL[s]} month</button>)}</div>
        <div className="seg">
          <button className={bu == null ? "on" : ""} onClick={() => setBu(null)}>Any buildup</button>
          {[1, 2, 3, 4].map((b) => <button key={b} className={bu === b ? "on" : ""} onClick={() => setBu(b)}>{BU_SHORT[b]}</button>)}
        </div>
        <input className="finput" placeholder="Filter underlying…" value={q} onChange={(e) => setQ(e.target.value)} />
        <span className="sub">{rows.length} contracts</span>
      </div>
      <StockTable rows={rows} cols={FUT_COLS} initialSort="val" height="calc(100vh - 160px)" />
      <p className="note" style={{ marginTop: 10 }}>
        Futures prices, volume and open interest stream live from Dhan. Previous-session close and open interest come from Dhan daily
        candles (a contract with no prior session shows “—” for OI change and buildup). Buildup needs |price change| ≥ 0.05% and
        |OI change| ≥ 0.1%; otherwise it is “Neutral”. Carry = ln(futures ÷ spot) ÷ time to expiry, shown only with more than two days left.
        BSE contracts (SENSEX, BANKEX) use the BSE feed. Not advice.
      </p>
    </>
  );
}

/** Open interest worth at least ₹5 Cr: keeps thin contracts (a few lots) out of the percentage rankings. */
const liquid = (r: Row) => (r.oi ?? 0) * (r.last ?? 0) >= 5e7;

function pick(rows: Row[], f: (r: Row) => number | null | undefined, dir: 1 | -1, n = 8): Row[] {
  return rows.filter((r) => f(r) != null && r.last != null).sort((a, b) => (f(a)! - f(b)!) * dir).slice(0, n);
}

function IndexFutCard({ r }: { r: Row }) {
  const sp = spotOf(r);
  return (
    <button className="fcard" onClick={() => go(`#/future/${r.und}`)} title={`${undName(r)} futures, expiring ${r.exp}`}>
      <div className="nm">{r.und} <span className="muted">{r.sym.split(" ").pop()}</span></div>
      <div className="row1"><span className="v num">{px(r.last)}</span><Chg v={r.chg} /></div>
      <div className="kvs">
        <span>Spot <b className="num">{px(sp?.last)}</b></span>
        <span>Basis <b className={`num ${cls(r.bas)}`}>{signed(r.bas, 1)}</b></span>
        <span>OI <b className="num">{vol(r.oi)}</b> <Chg v={r.oic} d={1} /></span>
        <span>Carry <b className="num">{r.cry == null ? "—" : `${num(r.cry, 1)}%`}</b></span>
      </div>
      <BuTag v={r.bu} />
    </button>
  );
}

const BU_HINT: Record<number, string> = {
  1: "Price ↑ and OI ↑: new longs", 2: "Price ↓ and OI ↑: new shorts", 3: "Price ↑ and OI ↓: shorts exiting", 4: "Price ↓ and OI ↓: longs exiting",
};
function BuildupBox({ b, rows, on, toggle }: { b: number; rows: Row[]; on: boolean; toggle: () => void }) {
  const top = rows.filter(liquid).sort((x, y) => Math.abs(y.oic ?? 0) * Math.abs(y.chg ?? 0) - Math.abs(x.oic ?? 0) * Math.abs(x.chg ?? 0)).slice(0, 7);
  return (
    <div className={`card qbox q${b} ${on ? "on" : ""}`}>
      <h3><span>{BU_SHORT[b]} <span className="cnt">{rows.length}</span></span>
        <button className="chip" onClick={toggle}>{on ? "clear filter" : "filter table"}</button></h3>
      <div className="muted" style={{ fontSize: 11, marginTop: -4, marginBottom: 4 }}>{BU_HINT[b]} · top by |price × OI| move, OI ≥ ₹5 Cr</div>
      {top.length ? (
        <table className="ml"><tbody>
          {top.map((r) => (
            <tr key={r.key} onClick={() => go(`#/future/${r.und}`)}>
              <td><div className="sym">{r.und}</div></td>
              <td className="r num">{px(r.last)}</td>
              <td className="r"><Chg v={r.chg} /></td>
              <td className="r muted" title="OI change">OI <Chg v={r.oic} d={1} /></td>
            </tr>))}
        </tbody></table>
      ) : <div className="empty">None yet.</div>}
    </div>
  );
}

function FList({ title, hint, rows, val, sub }: { title: string; hint?: string; rows: Row[]; val: (r: Row) => ReactNode; sub?: (r: Row) => ReactNode }) {
  return (
    <div className="card">
      <h3>{title}{hint && <small>{hint}</small>}</h3>
      {rows.length ? (
        <table className="ml"><tbody>
          {rows.map((r) => (
            <tr key={r.key} onClick={() => go(`#/future/${r.und}`)}>
              <td><div className="sym">{r.und}</div><div className="nm">{px(r.last)}</div></td>
              <td className="r">{val(r)}</td>
              {sub && <td className="r" style={{ fontSize: 11.5 }}>{sub(r)}</td>}
            </tr>))}
        </tbody></table>
      ) : <div className="empty">No data yet.</div>}
    </div>
  );
}

// ------------------------------------------------------------------ detail
interface Bar { time: number; open: number; high: number; low: number; close: number; volume: number; oi?: number }
async function getBars(key: string, tf: string, count: number): Promise<Bar[]> {
  const res = await fetch(`/api/v1/tt/bars?${new URLSearchParams({ key, tf, count: String(count) })}`);
  if (!res.ok) throw new Error(`${res.status}`);
  return ((await res.json()) as { bars: Bar[] }).bars;
}
const istDay = (ms: number) => new Date(ms + 5.5 * 3600e3).toISOString().slice(0, 10);

export function FutureDetail({ und }: { und: string }) {
  useTT((s) => s.tick);
  const l = board.futByUnd.get(und) ?? [];
  const near = l[0];
  const [intra, setIntra] = useState<Bar[]>([]);
  const [daily, setDaily] = useState<Bar[]>([]);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!near) return;
    let alive = true;
    const load = () => {
      getBars(near.key, "5m", 300).then((b) => { if (alive) { setIntra(b); setErr(null); } }).catch((e) => alive && setErr((e as Error).message));
    };
    load();
    getBars(near.key, "1D", 90).then((b) => alive && setDaily(b)).catch(() => undefined);
    const id = window.setInterval(() => { if (!document.hidden) load(); }, 60_000);
    return () => { alive = false; window.clearInterval(id); };
  }, [near?.key]);
  if (!near) return <div className="empty">No futures for {und}. <a href="#/futures">All futures</a></div>;
  const sp = spotOf(near);
  const day = intra.length ? istDay(intra[intra.length - 1].time) : null;
  const today = intra.filter((b) => istDay(b.time) === day);
  const totOi = l.reduce((a, r) => a + (r.oi ?? 0), 0);
  const roll = rollover(und);
  const hist = buildupHistory(daily).slice(-12).reverse();
  const spread = (a?: Row, b?: Row) => (a?.last != null && b?.last != null ? b.last - a.last : null);
  return (
    <>
      <div className="h1">
        <button className="iconbtn" onClick={() => history.back()}>←</button>
        <h1>{und} futures</h1>
        <span className="sub">{undName(near)}</span>
        {sp && <span className="num strong" style={{ fontSize: 16 }}>Spot {px(sp.last)} <Chg v={sp.chg} /></span>}
        <div className="chips">
          <button className="chip on" onClick={() => go(`#/options/${und}`)}>Option chain & smile ›</button>
          <button className="chip" onClick={() => openChart(near.key)}>Chart near month</button>
          {sp && <button className="chip" onClick={() => openChart(sp.key)}>Chart spot</button>}
        </div>
      </div>

      <div className="card" style={{ marginBottom: 10 }}>
        <h3>Term structure <small>click a contract to chart it</small></h3>
        <table className="dt">
          <thead><tr><th>Contract</th><th>Expiry</th><th className="r">Days</th><th className="r">LTP</th><th className="r">Chg</th><th className="r">Basis</th>
            <th className="r">Basis %</th><th className="r">Carry</th><th className="r">OI</th><th className="r">OI chg</th><th>Buildup</th>
            <th className="r">Contracts</th><th className="r">Turnover</th><th className="r">VWAP</th><th className="r">OI share</th></tr></thead>
          <tbody>
            {l.map((r) => (
              <tr key={r.key} onClick={() => openChart(r.key)}>
                <td><b className="strong">{r.sym}</b> <span className="tag">{SER_LABEL[r.ser ?? 1]}</span></td>
                <td>{r.exp}</td><td className="r num">{num(r.dte, 1)}</td>
                <td className="r num strong">{px(r.last)}</td><td className="r"><Chg v={r.chg} /></td>
                <td className={`r num ${cls(r.bas)}`}>{signed(r.bas, 2)}</td>
                <td className={`r num ${cls(r.basp)}`}>{r.basp == null ? "—" : `${signed(r.basp, 3)}%`}</td>
                <td className="r num">{r.cry == null ? "—" : `${num(r.cry, 2)}%`}</td>
                <td className="r num">{vol(r.oi)}</td><td className="r"><Chg v={r.oic} d={1} /></td>
                <td><BuTag v={r.bu} /></td>
                <td className="r num muted">{vol(contracts(r))}</td><td className="r num muted">{crore(r.val)}</td>
                <td className="r num muted">{px(r.atp)}</td>
                <td className="r num">{totOi && r.oi ? `${num((r.oi / totOi) * 100, 1)}%` : "—"}</td>
              </tr>))}
          </tbody>
        </table>
      </div>

      <div className="dgrid">
        <div className="card">
          <h3>Contract</h3>
          <div className="kv"><span>Lot size</span><b className="num">{near.lot ?? "—"}</b></div>
          <div className="kv"><span>Contract value (near)</span><b className="num">{near.last != null && near.lot ? `₹${num((near.last * near.lot) / 1e5, 2)} L` : "—"}</b></div>
          <div className="kv"><span>Open interest (near)</span><b className="num">{vol(near.oi)} · {near.oi && near.lot ? `${vol(near.oi / near.lot)} contracts` : "—"}</b></div>
          <div className="kv"><span>OI value (all months)</span><b className="num">{totOi && near.last ? crore((totOi * near.last) / 1e7) : "—"}</b></div>
          <div className="kv"><span>Day range (near)</span><b className="num">{px(near.lo)} – {px(near.hi)}</b></div>
          <div className="kv"><span>Open · prev close</span><b className="num">{px(near.op)} · {px(near.pc)}</b></div>
          <div className="kv"><span>vs VWAP</span><b><Chg v={near.vw} /></b></div>
        </div>
        <div className="card">
          <h3>Calendar spreads <small>points · % of near</small></h3>
          {[["Next − Near", l[0], l[1]], ["Far − Next", l[1], l[2]], ["Far − Near", l[0], l[2]]].map(([lab, a, b]) => {
            const s = spread(a as Row | undefined, b as Row | undefined);
            return <div key={lab as string} className="kv"><span>{lab as string}</span>
              <b className={`num ${cls(s)}`}>{signed(s, 2)}{s != null && l[0].last ? ` · ${signed((s / l[0].last) * 100, 3)}%` : ""}</b></div>;
          })}
          <h3 style={{ marginTop: 12 }}>Rollover <small>{roll == null ? "—" : `${num(roll, 1)}% of OI beyond the near month`}</small></h3>
          <div className="rollbar">
            {l.map((r) => <i key={r.key} className={`s${r.ser}`} style={{ width: `${totOi && r.oi ? (r.oi / totOi) * 100 : 0}%` }} title={`${r.sym}: ${vol(r.oi)}`} />)}
          </div>
          <div className="legend">{l.map((r) => <span key={r.key}><i className={`sw s${r.ser}`} />{SER_LABEL[r.ser ?? 1]} {totOi && r.oi ? `${num((r.oi / totOi) * 100, 1)}%` : "—"}</span>)}</div>
          <p className="note">Rollover normally climbs through the last week before the near-month expiry ({near.exp}).</p>
        </div>
        <div className="card">
          <h3>Daily buildup history <small>near-month contract</small></h3>
          {hist.length ? (
            <table className="dt sm"><thead><tr><th>Date</th><th className="r">Close</th><th className="r">Chg</th><th className="r">OI chg</th><th>Buildup</th></tr></thead>
              <tbody>{hist.map((h) => (
                <tr key={h.t}><td>{dm(h.t)}</td><td className="r num">{px(h.c)}</td><td className="r"><Chg v={h.chg} /></td><td className="r"><Chg v={h.oic} d={1} /></td><td><BuTag v={h.bu} /></td></tr>))}
              </tbody></table>
          ) : <div className="empty">Loading daily candles…</div>}
        </div>
      </div>

      <div className="cols2" style={{ marginTop: 10 }}>
        <div className="card">
          <h3>Today · price and open interest <small>5-minute bars, near month{day ? ` · ${day}` : ""}</small></h3>
          {err ? <div className="empty">Dhan candles unavailable ({err}).</div> : (
            <LineChart h={230} xfmt={hm} series={[
              { pts: today.map((b) => [b.time, b.close]), color: "#60a5fa", label: "Price", fmt: (v) => px(v) },
              { pts: today.filter((b) => b.oi).map((b) => [b.time, b.oi!]), color: "#f59e0b", label: "Open interest", right: true, area: true, fmt: (v) => vol(v) },
            ]} />)}
        </div>
        <div className="card">
          <h3>Daily · close and open interest <small>Dhan's daily series: it rolls to the next contract at each monthly expiry (OI drops, then jumps)</small></h3>
          <LineChart h={230} xfmt={dm} series={[
            { pts: daily.map((b) => [b.time, b.close]), color: "#60a5fa", label: "Close", fmt: (v) => px(v) },
            { pts: daily.filter((b) => b.oi).map((b) => [b.time, b.oi!]), color: "#f59e0b", label: "Open interest", right: true, area: true, fmt: (v) => vol(v) },
          ]} />
        </div>
      </div>
      <p className="note" style={{ marginTop: 10 }}>
        Live values stream from Dhan; candles come from Dhan's chart API with open interest and refresh every minute. A futures
        contract's daily series from Dhan is spliced across expiries, so a day where open interest moves by 25% or more is marked
        “Expiry / roll” instead of a buildup. Not advice.
      </p>
    </>
  );
}

interface Hist { t: number; c: number; chg: number | null; oic: number | null; bu: number | null }
export function buildupHistory(b: Bar[]): Hist[] {
  const out: Hist[] = [];
  for (let i = 1; i < b.length; i++) {
    const p = b[i - 1], x = b[i];
    const chg = p.close ? (x.close / p.close - 1) * 100 : null;
    const oic = p.oi && x.oi ? (x.oi / p.oi - 1) * 100 : null;
    let bu: number | null = null;
    if (chg != null && oic != null) bu = Math.abs(oic) >= 25 ? -1 : Math.abs(chg) < 0.05 || Math.abs(oic) < 0.1 ? 0 : chg > 0 ? (oic > 0 ? 1 : 3) : (oic > 0 ? 2 : 4);
    out.push({ t: x.time, c: x.close, chg, oic, bu });
  }
  return out;
}

