// Options section: front-expiry volatility smile and positioning for every F&O underlying (7 indices + every F&O
// stock), and a full option chain per underlying and expiry with the live smile, OI by strike and the IV term structure.
// Chains come from Dhan's option-chain API, which is rate-limited: every view shows how old its chain is.
import { useMemo, useState } from "react";
import { board, contractRow, useTT } from "../data";
import { Chg, go, openChart } from "../ui";
import { cls, num, px, svol, vol } from "../util";
import { Age, LineChart, MiniSmile, OIChart, SmileChart, hm, signed, usePoll, type SmileData } from "../deriv";

interface DeskStatus { state: string; underlyings: number; chains: number; fetches: number; errors: number; last_error: string | null; last_fetch: number | null }
interface OvItem {
  sym: string; kind: string; name: string; spot_key: string; lot: number | null; exp: string | null;
  spot?: number | null; dte?: number | null; atm?: number | null; atm_iv?: number | null; iv_chg?: number | null; rr25?: number | null;
  fly25?: number | null; pcr?: number | null; pcr_v?: number | null; max_pain?: number | null; straddle?: number | null; em?: number | null;
  ce_oi?: number | null; pe_oi?: number | null; ce_oic?: number | null; pe_oic?: number | null; res?: number | null; sup?: number | null;
  ts?: number; age?: number; smile?: [number, number][]; ivh?: number[];
}
interface Summary extends Omit<OvItem, "sym" | "kind" | "name" | "spot_key" | "lot" | "exp" | "smile" | "ivh" | "ts" | "age"> { strikes?: number; ce_vol?: number; pe_vol?: number }
type Side = (number | string | null)[];
interface ChainResp {
  sym: string; kind: string; name: string; spot_key: string; lot: number | null; exp: string; expiries: string[]; inst: string; seg: string;
  term: { exp: string; dte: number; atm_iv: number | null; age: number | null }[];
  fut: { key: string; exp: string; last: number; chg: number | null } | null;
  ivh: [number, number, number | null][]; status: DeskStatus; error?: string;
  ts?: number; age?: number; sum?: Summary; smile?: SmileData & { ce: (number | null)[]; pe: (number | null)[] };
  first?: SmileData & { ts: number }; rows?: [number, Side | null, Side | null][]; others?: Record<string, SmileData>;
}
// positions inside each side of a chain row (optdesk.SIDE_KEYS)
const L = 0, CH = 1, IV = 2, OI = 3, OIC = 4, VO = 5, BID = 6, ASK = 7, DE = 8, GA = 9, TH = 10, VE = 11, SID = 12, PC = 13;
const n = (s: Side | null, i: number) => (s ? (s[i] as number | null) : null);

const fmtExp = (e: string) => new Date(`${e}T00:00:00+05:30`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", timeZone: "Asia/Kolkata" });
const liveSpot = (key: string) => board.byKey.get(key);
const SORTS: [string, string, (x: OvItem) => number | string | null | undefined, number][] = [
  ["az", "A–Z", (x) => x.sym, 1],
  ["iv", "ATM IV ↓", (x) => x.atm_iv, -1],
  ["ivc", "IV change ↓", (x) => x.iv_chg, -1],
  ["ivcd", "IV change ↑", (x) => x.iv_chg, 1],
  ["skew", "Put skew ↓", (x) => x.rr25, 1],
  ["pcr", "PCR ↓", (x) => x.pcr, -1],
  ["em", "Expected move ↓", (x) => x.em, -1],
  ["chg", "Spot change ↓", (x) => liveSpot(x.spot_key)?.chg, -1],
];

// ------------------------------------------------------------------ overview
export function Options() {
  useTT((s) => s.tick);
  const { data, err } = usePoll<{ items: OvItem[]; status: DeskStatus }>("/api/v1/tt/opt/overview", 5000);
  const [kind, setKind] = useState<"all" | "I" | "S">("all");
  const [view, setView] = useState<"smiles" | "table">("smiles");
  const [sort, setSort] = useState("az");
  const [q, setQ] = useState("");
  const items = data?.items ?? [];
  const idx = items.filter((x) => x.kind === "I");
  const list = useMemo(() => {
    let l = items.filter((x) => (kind === "all" ? true : kind === "I" ? x.kind === "I" : x.kind !== "I"));
    const qq = q.trim().toUpperCase();
    if (qq) l = l.filter((x) => x.sym.includes(qq) || x.name.toUpperCase().includes(qq));
    const s = SORTS.find((z) => z[0] === sort)!;
    if (sort !== "az" || kind !== "all") {
      l = [...l].sort((a, b) => {
        const x = s[2](a), y = s[2](b);
        if (x == null && y == null) return 0;
        if (x == null) return 1;
        if (y == null) return -1;
        return (typeof x === "string" ? x.localeCompare(String(y)) : (x as number) - (y as number)) * s[3];
      });
    }
    return l;
  }, [items, kind, sort, q]);
  const st = data?.status;
  const fetched = items.filter((x) => x.ts).length;
  return (
    <>
      <div className="h1">
        <h1>Options</h1>
        <span className="sub">{items.length} underlyings · {fetched} smiles fetched{st ? ` · ${st.fetches} chain fetches, ${st.errors} errors` : ""}</span>
        <div className="seg">{([["all", "All"], ["I", "Indices"], ["S", "Stocks"]] as const).map(([id, l]) => (
          <button key={id} className={kind === id ? "on" : ""} onClick={() => setKind(id)}>{l}</button>))}</div>
        <div className="seg">{(["smiles", "table"] as const).map((v) => <button key={v} className={view === v ? "on" : ""} onClick={() => setView(v)}>{v === "smiles" ? "Smile wall" : "Table"}</button>)}</div>
        <select className="finput" value={sort} onChange={(e) => setSort(e.target.value)} title="Sort">
          {SORTS.map(([id, l]) => <option key={id} value={id}>{l}</option>)}
        </select>
        <input className="finput" placeholder="Filter underlying…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      {err && !data && <div className="empty">Options desk unavailable ({err}).</div>}
      {st && st.state !== "running" && <div className="banner">Options desk: {st.state === "waiting" ? "waiting for the instrument master…" : st.state}</div>}

      <div className="ogrid">
        {idx.map((x) => <IndexOptCard key={x.sym} x={x} />)}
      </div>

      <div className="fam"><h2>{kind === "I" ? "Indices" : kind === "S" ? "Stocks" : "Every underlying"}</h2><span className="muted">{list.length}</span>
        <span className="muted">front expiry · OTM smile (puts below spot, calls above)</span><span className="line" /></div>
      {view === "smiles" ? (
        <div className="swall">
          {list.map((x) => <SmileTile key={x.sym} x={x} />)}
        </div>
      ) : <OvTable rows={list} />}
      <p className="note" style={{ marginTop: 12 }}>
        Data: Dhan option-chain API (LTP, implied volatility, Greeks, OI, volume per strike). Dhan limits how often chains can be read
        (measured: it answers “too many requests… may result in the user being blocked” even at 8 reads a minute), so the gateway makes
        at most 6 a minute and backs off on any warning: the chain you open refreshes about every 20–30 s, index front expiries about
        every 3 minutes, and the {items.length - idx.length} stock smiles fill in the remaining slots, slowly (after the close, once
        each). Every tile shows the age of its chain. IV change compares ATM IV with an implied volatility solved from the previous close
        (approximate). 25Δ risk reversal = call IV − put IV at 25 delta (negative = puts richer); butterfly = wings minus ATM. Not advice.
      </p>
    </>
  );
}

function IndexOptCard({ x }: { x: OvItem }) {
  const sp = liveSpot(x.spot_key);
  return (
    <button className="ocard" onClick={() => go(`#/options/${x.sym}`)} title={`${x.name} options, expiry ${x.exp ?? "—"}`}>
      <div className="top">
        <div><div className="nm">{x.sym}</div><div className="num strong big">{px(sp?.last ?? x.spot)}</div><Chg v={sp?.chg} /></div>
        <div className="r">
          <div className="muted sm">ATM IV</div>
          <div className="num strong big">{x.atm_iv == null ? "—" : `${num(x.atm_iv, 2)}%`}</div>
          <span className={`num sm ${cls(x.iv_chg)}`} title="vs previous close (approximate)">{x.iv_chg == null ? "" : `${signed(x.iv_chg, 2)} pts`}</span>
        </div>
      </div>
      <MiniSmile pts={x.smile} h={64} />
      <div className="kvs">
        <span>PCR <b className="num">{num(x.pcr, 2)}</b></span>
        <span>Max pain <b className="num">{x.max_pain?.toLocaleString("en-IN") ?? "—"}</b></span>
        <span>Move <b className="num">±{num(x.em, 2)}%</b></span>
        <span>25Δ RR <b className={`num ${cls(x.rr25)}`}>{signed(x.rr25, 2)}</b></span>
      </div>
      <div className="foot"><span className="muted">exp {x.exp ? fmtExp(x.exp) : "—"}{x.dte != null ? ` · ${num(x.dte, 1)}d` : ""}</span><Age s={x.age} /></div>
    </button>
  );
}

function SmileTile({ x }: { x: OvItem }) {
  const sp = liveSpot(x.spot_key);
  return (
    <button className={`stile ${x.ts ? "" : "wait"}`} onClick={() => go(`#/options/${x.sym}`)} title={`${x.name} · expiry ${x.exp ?? "—"}`}>
      <div className="top">
        <b>{x.sym}</b>
        <span className="num">{x.atm_iv == null ? "—" : `${num(x.atm_iv, 1)}%`}</span>
      </div>
      <div className="sub2">
        <span className="num">{px(sp?.last ?? x.spot)} <Chg v={sp?.chg} d={1} /></span>
        <span className={`num ${cls(x.iv_chg)}`}>{x.iv_chg == null ? "" : signed(x.iv_chg, 1)}</span>
      </div>
      {x.ts ? <MiniSmile pts={x.smile} h={46} /> : <div className="queued">queued</div>}
      <div className="sub2 muted"><span>RR {signed(x.rr25, 1)} · PCR {num(x.pcr, 2)}</span><Age s={x.age} /></div>
    </button>
  );
}

function OvTable({ rows }: { rows: OvItem[] }) {
  return (
    <div className="card" style={{ padding: 0, overflow: "auto", maxHeight: "calc(100vh - 220px)" }}>
      <table className="dt sticky">
        <thead><tr>
          <th>Underlying</th><th className="r">Spot</th><th className="r">Chg</th><th>Expiry</th><th className="r">ATM IV</th><th className="r">IV chg</th>
          <th className="r" title="25-delta risk reversal">25Δ RR</th><th className="r" title="25-delta butterfly">25Δ fly</th><th className="r">PCR OI</th><th className="r">PCR vol</th>
          <th className="r">Max pain</th><th className="r">Straddle</th><th className="r">Move ±</th><th className="r">Support</th><th className="r">Resistance</th>
          <th className="r">Call OI chg</th><th className="r">Put OI chg</th><th className="r">Age</th>
        </tr></thead>
        <tbody>{rows.map((x) => { const sp = liveSpot(x.spot_key); return (
          <tr key={x.sym} onClick={() => go(`#/options/${x.sym}`)}>
            <td><b className="strong">{x.sym}</b> <span className="muted" style={{ fontSize: 11 }}>{x.name}</span></td>
            <td className="r num">{px(sp?.last ?? x.spot)}</td><td className="r"><Chg v={sp?.chg} /></td>
            <td>{x.exp ? fmtExp(x.exp) : "—"}</td>
            <td className="r num strong">{x.atm_iv == null ? "—" : `${num(x.atm_iv, 2)}%`}</td>
            <td className={`r num ${cls(x.iv_chg)}`}>{signed(x.iv_chg, 2)}</td>
            <td className={`r num ${cls(x.rr25)}`}>{signed(x.rr25, 2)}</td><td className="r num">{signed(x.fly25, 2)}</td>
            <td className="r num">{num(x.pcr, 2)}</td><td className="r num">{num(x.pcr_v, 2)}</td>
            <td className="r num">{x.max_pain?.toLocaleString("en-IN") ?? "—"}</td><td className="r num">{px(x.straddle)}</td>
            <td className="r num">{x.em == null ? "—" : `${num(x.em, 2)}%`}</td>
            <td className="r num up">{x.sup?.toLocaleString("en-IN") ?? "—"}</td><td className="r num dn">{x.res?.toLocaleString("en-IN") ?? "—"}</td>
            <td className={`r num ${cls(x.ce_oic)}`}>{svol(x.ce_oic)}</td>
            <td className={`r num ${cls(x.pe_oic)}`}>{svol(x.pe_oic)}</td>
            <td className="r"><Age s={x.age} /></td>
          </tr>); })}</tbody>
      </table>
    </div>
  );
}

// ------------------------------------------------------------------ one underlying
export function OptionChain({ sym, exp }: { sym: string; exp?: string }) {
  useTT((s) => s.tick);
  const url = `/api/v1/tt/opt/chain?${new URLSearchParams(exp ? { sym, exp } : { sym })}`;
  const { data, err } = usePoll<ChainResp>(url, 2000);
  const [win, setWin] = useState(15);
  const [greeks, setGreeks] = useState(false);
  const [quotes, setQuotes] = useState(false);
  const [cmp, setCmp] = useState(true);
  const [first, setFirst] = useState(true);
  if (!data || data.sym !== sym) return <div className="empty">{err ? `Option chain unavailable (${err}).` : `Loading ${sym} options…`}</div>;
  const sp = liveSpot(data.spot_key);
  const s = data.sum;
  const spot = s?.spot ?? sp?.last ?? null;
  const rows = data.rows ?? [];
  const atmI = rows.length && spot != null ? rows.reduce((b, r, i) => (Math.abs(r[0] - spot) < Math.abs(rows[b][0] - spot) ? i : b), 0) : 0;
  const sub = win >= 999 ? rows : rows.slice(Math.max(0, atmI - win), atmI + win + 1);
  const oiWin = rows.slice(Math.max(0, atmI - Math.min(win, 25)), atmI + Math.min(win, 25) + 1);
  const oiRows = oiWin.map((r) => ({ k: r[0], ce: n(r[1], OI) ?? 0, pe: n(r[2], OI) ?? 0, cec: n(r[1], OIC) ?? 0, pec: n(r[2], OIC) ?? 0 }));
  const settling = new Set(data.term.filter((t) => t.dte < 0.75).map((t) => t.exp));   // degenerate smiles on expiry day
  const oth = Object.fromEntries(Object.entries(data.others ?? {}).filter(([e]) => !settling.has(e)));
  const others = cmp && Object.keys(oth).length ? oth : undefined;
  const termPts = data.term.filter((t) => t.atm_iv != null && t.dte >= 0.75).map((t) => [t.dte, t.atm_iv!] as [number, number]);
  return (
    <>
      <div className="h1">
        <button className="iconbtn" onClick={() => history.back()}>←</button>
        <h1>{sym} options</h1>
        <span className="sub">{data.name}{data.lot ? ` · lot ${data.lot}` : ""}</span>
        <span className="num strong" style={{ fontSize: 16 }}>Spot {px(sp?.last ?? spot)} <Chg v={sp?.chg} /></span>
        {data.fut && <span className="num muted" title={`Futures ${data.fut.exp}`}>Fut {px(board.byKey.get(data.fut.key)?.last ?? data.fut.last)}</span>}
        <Age s={data.age} />
        <div className="chips">
          <button className="chip" onClick={() => go(`#/future/${sym}`)}>Futures ›</button>
          {sp && <button className="chip" onClick={() => openChart(sp.key)}>Chart spot</button>}
        </div>
      </div>
      <div className="exptabs">
        {data.expiries.map((e) => {
          const t = data.term.find((x) => x.exp === e);
          return <button key={e} className={e === data.exp ? "on" : ""} onClick={() => go(`#/options/${sym}/${e}`)}>
            {fmtExp(e)}{t ? <small>{t.dte < 1 ? "today" : `${Math.round(t.dte)}d`}</small> : null}</button>;
        })}
      </div>
      {data.error && <div className="banner">{data.error}</div>}
      {!s ? (
        <div className="empty">Fetching the {fmtExp(data.exp)} chain from Dhan… (Dhan allows only a few option-chain reads a minute, so calls are queued; this one is next{data.status.last_error ? `; last error: ${data.status.last_error}` : ""})</div>
      ) : (
        <>
          <div className="stats">
            <Stat l="ATM IV" v={s.atm_iv == null ? "—" : `${num(s.atm_iv, 2)}%`} d={s.iv_chg == null ? undefined : `${signed(s.iv_chg, 2)} pts vs prev close`} c={cls(s.iv_chg)} />
            <Stat l="ATM straddle" v={px(s.straddle)} d={s.em == null ? undefined : `±${num(s.em, 2)}% expected move`} />
            <Stat l="PCR (OI)" v={num(s.pcr, 3)} d={`volume PCR ${num(s.pcr_v, 3)}`} />
            <Stat l="Max pain" v={s.max_pain?.toLocaleString("en-IN") ?? "—"} d={spot && s.max_pain ? `${signed((s.max_pain / spot - 1) * 100, 2)}% from spot` : undefined} />
            <Stat l="Support · resistance" v={`${s.sup?.toLocaleString("en-IN") ?? "—"} · ${s.res?.toLocaleString("en-IN") ?? "—"}`} d="max put OI · max call OI" />
            <Stat l="25Δ risk reversal" v={signed(s.rr25, 2)} d={s.rr25 == null ? undefined : s.rr25 < 0 ? "puts richer (downside skew)" : "calls richer"} c={cls(s.rr25)} />
            <Stat l="25Δ butterfly" v={signed(s.fly25, 2)} d="wings vs ATM (smile curvature)" />
            <Stat l="Call OI" v={vol(s.ce_oi)} d={s.ce_oic == null ? undefined : `${svol(s.ce_oic)} today`} c={cls(s.ce_oic)} />
            <Stat l="Put OI" v={vol(s.pe_oi)} d={s.pe_oic == null ? undefined : `${svol(s.pe_oic)} today`} c={cls(s.pe_oic)} />
            <Stat l="Days to expiry" v={num(s.dte, 2)} d={`${s.strikes ?? rows.length} strikes`} />
          </div>

          <div className="cols2b">
            <div className="card">
              <h3><span>Volatility smile · {fmtExp(data.exp)}</span>
                <span className="chips">
                  <button className={`chip ${first ? "on" : ""}`} onClick={() => setFirst(!first)} title="First chain fetched today">vs open</button>
                  <button className={`chip ${cmp ? "on" : ""}`} onClick={() => setCmp(!cmp)} title="Overlay the other near expiries">other expiries</button>
                </span></h3>
              {data.smile && <SmileChart s={data.smile} spot={spot} atm={s.atm} first={first ? data.first : null} others={others} h={300} />}
            </div>
            <div className="card">
              <h3><span>Open interest by strike</span><small>±{Math.min(win, 25)} strikes around ATM</small></h3>
              <OIChart rows={oiRows} spot={spot} maxPain={s.max_pain} h={300} />
            </div>
          </div>

          <div className="card" style={{ marginTop: 10, padding: 0 }}>
            <div className="chainbar">
              <b className="strong">Option chain</b>
              <span className="muted">calls left · puts right · shaded = in the money · click a price to chart that contract</span>
              <span style={{ flex: 1 }} />
              <div className="seg sm">{[[8, "±8"], [15, "±15"], [30, "±30"], [999, "All"]].map(([v, l]) => (
                <button key={v} className={win === v ? "on" : ""} onClick={() => setWin(v as number)}>{l}</button>))}</div>
              <button className={`chip ${greeks ? "on" : ""}`} onClick={() => setGreeks(!greeks)}>Greeks</button>
              <button className={`chip ${quotes ? "on" : ""}`} onClick={() => setQuotes(!quotes)}>Bid / ask</button>
            </div>
            <ChainTable data={data} rows={sub} spot={spot} atm={s.atm ?? null} greeks={greeks} quotes={quotes} />
          </div>

          <div className="cols2" style={{ marginTop: 10 }}>
            <div className="card">
              <h3><span>ATM IV term structure</span><small>expiries fetched so far · chart leaves out an expiry settling today</small></h3>
              {termPts.length >= 2 ? <LineChart h={200} xfmt={(d) => `${Math.round(d)}d`} series={[{ pts: termPts, color: "#a78bfa", label: "ATM IV", fmt: (v) => `${v.toFixed(2)}%` }]} />
                : <div className="empty">Other expiries are fetched about once a minute while you watch this page.</div>}
              <table className="dt sm"><tbody>
                {data.term.map((t) => (
                  <tr key={t.exp} onClick={() => go(`#/options/${sym}/${t.exp}`)} className={t.exp === data.exp ? "sel" : ""}>
                    <td>{fmtExp(t.exp)}</td><td className="r num muted">{num(t.dte, 1)}d</td>
                    <td className="r num strong">{t.atm_iv == null ? "—" : `${num(t.atm_iv, 2)}%`}</td><td className="r"><Age s={t.age} /></td>
                  </tr>))}
              </tbody></table>
            </div>
            <div className="card">
              <h3><span>Front-expiry ATM IV today</span><small>one point a minute while the desk refreshes</small></h3>
              {data.ivh.length >= 2 ? (
                <LineChart h={240} xfmt={hm} series={[
                  { pts: data.ivh.map((p) => [p[0], p[1]] as [number, number]), color: "#a78bfa", label: "ATM IV", fmt: (v) => `${v.toFixed(2)}%` },
                  { pts: data.ivh.filter((p) => p[2] != null).map((p) => [p[0], p[2]!] as [number, number]), color: "#60a5fa", label: "Spot", right: true, fmt: (v) => px(v) },
                ]} />
              ) : <div className="empty">{data.exp === data.expiries[0] || data.ivh.length ? "Collecting — a point is added each minute." : "Shown for the front expiry only."}</div>}
            </div>
          </div>
          <p className="note" style={{ marginTop: 10 }}>
            Chain fetched {data.ts ? new Date(data.ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false }) : "—"} IST from Dhan
            ({data.seg}). IV and Greeks are Dhan's. The smile, ATM IV and 25Δ skew use only options that traded today (an untraded
            strike's IV comes from a stale price); the out-of-the-money side is used at each strike. “vs open” is the first chain the desk fetched today, not necessarily 09:15. Max pain = strike
            where option writers pay the least at expiry. Option contracts are not on the live stream: their prices here are as of the
            chain fetch. Not advice.
          </p>
        </>
      )}
    </>
  );
}

function Stat({ l, v, d, c }: { l: string; v: string; d?: string; c?: string }) {
  return <div className="stat"><span>{l}</span><b className="num">{v}</b>{d && <small className={c}>{d}</small>}</div>;
}

function ChainTable({ data, rows, spot, atm, greeks, quotes }: { data: ChainResp; rows: [number, Side | null, Side | null][]; spot: number | null; atm: number | null; greeks: boolean; quotes: boolean }) {
  const maxOi = Math.max(1, ...rows.flatMap((r) => [n(r[1], OI) ?? 0, n(r[2], OI) ?? 0]));
  const open = (k: number, side: Side | null, t: "CE" | "PE") => {
    const sid = side?.[SID];
    if (!sid) return;
    const key = `dhan:${data.seg}:${sid}`;
    contractRow(key, `${data.sym} ${fmtExp(data.exp)} ${k.toLocaleString("en-IN")} ${t}`, data.inst, n(side, L), n(side, PC));
    openChart(key);
  };
  const callCols = (s: Side | null, itm: boolean, k: number) => {
    const c = itm ? "itm" : "";
    return (
      <>
        <td className={`r ${c} oi c`}><i style={{ width: `${((n(s, OI) ?? 0) / maxOi) * 100}%` }} /><span className="num">{vol(n(s, OI))}</span></td>
        <td className={`r ${c} num ${cls(n(s, OIC))}`}>{svol(n(s, OIC))}</td>
        <td className={`r ${c} num muted`}>{vol(n(s, VO))}</td>
        <td className={`r ${c} num`}>{num(n(s, IV), 1)}</td>
        {greeks && <><td className={`r ${c} num muted`}>{num(n(s, VE), 2)}</td><td className={`r ${c} num muted`}>{num(n(s, TH), 2)}</td><td className={`r ${c} num muted`}>{n(s, GA) == null ? "—" : (n(s, GA) as number).toFixed(5)}</td></>}
        <td className={`r ${c} num muted`}>{num(n(s, DE), 2)}</td>
        {quotes && <><td className={`r ${c} num muted`}>{px(n(s, BID))}</td><td className={`r ${c} num muted`}>{px(n(s, ASK))}</td></>}
        <td className={`r ${c} ltp`} onClick={() => open(k, s, "CE")}><b className="num">{px(n(s, L))}</b><Chg v={n(s, CH)} d={1} /></td>
      </>
    );
  };
  const putCols = (s: Side | null, itm: boolean, k: number) => {
    const c = itm ? "itm" : "";
    return (
      <>
        <td className={`${c} ltp`} onClick={() => open(k, s, "PE")}><b className="num">{px(n(s, L))}</b><Chg v={n(s, CH)} d={1} /></td>
        {quotes && <><td className={`r ${c} num muted`}>{px(n(s, BID))}</td><td className={`r ${c} num muted`}>{px(n(s, ASK))}</td></>}
        <td className={`r ${c} num muted`}>{num(n(s, DE), 2)}</td>
        {greeks && <><td className={`r ${c} num muted`}>{n(s, GA) == null ? "—" : (n(s, GA) as number).toFixed(5)}</td><td className={`r ${c} num muted`}>{num(n(s, TH), 2)}</td><td className={`r ${c} num muted`}>{num(n(s, VE), 2)}</td></>}
        <td className={`r ${c} num`}>{num(n(s, IV), 1)}</td>
        <td className={`r ${c} num muted`}>{vol(n(s, VO))}</td>
        <td className={`r ${c} num ${cls(n(s, OIC))}`}>{svol(n(s, OIC))}</td>
        <td className={`r ${c} oi p`}><i style={{ width: `${((n(s, OI) ?? 0) / maxOi) * 100}%` }} /><span className="num">{vol(n(s, OI))}</span></td>
      </>
    );
  };
  const side = 6 + (greeks ? 3 : 0) + (quotes ? 2 : 0);
  let spotDone = false;
  return (
    <div className="chainwrap">
      <table className="chain">
        <thead>
          <tr className="grp"><th colSpan={side} className="cgrp">CALLS</th><th className="kcol" /><th colSpan={side} className="pgrp">PUTS</th></tr>
          <tr>
            <th className="r">OI</th><th className="r">OI chg</th><th className="r">Volume</th><th className="r">IV</th>
            {greeks && <><th className="r">Vega</th><th className="r">Theta</th><th className="r">Gamma</th></>}
            <th className="r">Delta</th>{quotes && <><th className="r">Bid</th><th className="r">Ask</th></>}<th className="r">LTP</th>
            <th className="kcol">Strike</th>
            <th>LTP</th>{quotes && <><th className="r">Bid</th><th className="r">Ask</th></>}<th className="r">Delta</th>
            {greeks && <><th className="r">Gamma</th><th className="r">Theta</th><th className="r">Vega</th></>}
            <th className="r">IV</th><th className="r">Volume</th><th className="r">OI chg</th><th className="r">OI</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const k = r[0];
            const out = [];
            if (!spotDone && spot != null && k > spot) {
              spotDone = true;
              out.push(<tr key="spot" className="spotrow"><td colSpan={side * 2 + 1}><span>Spot {px(spot)}</span></td></tr>);
            }
            const pcr = n(r[1], OI) ? (n(r[2], OI) ?? 0) / (n(r[1], OI) as number) : null;
            out.push(
              <tr key={k} className={k === atm ? "atm" : ""}>
                {callCols(r[1], spot != null && k < spot, k)}
                <td className="kcol"><b className="num">{k.toLocaleString("en-IN")}</b>{pcr != null && <small className="num" title="Put OI ÷ call OI at this strike">{pcr.toFixed(2)}</small>}</td>
                {putCols(r[2], spot != null && k > spot, k)}
              </tr>,
            );
            return out;
          })}
        </tbody>
      </table>
    </div>
  );
}
