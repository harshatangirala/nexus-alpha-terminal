import { useState } from "react";
import { board, usePrefs, useTT, type Alert } from "../data";
import { AlertRow, go, MoverList, StockTable } from "../ui";
import { BUCKET_LABEL, LISTS, stocks, timeHM } from "../util";

const GROUPS: { id: string; label: string; rules: string[] }[] = [
  { id: "mom", label: "Momentum", rules: ["MOM_UP", "MOM_DN", "BIG_UP", "BIG_DN"] },
  { id: "vol", label: "Volume", rules: ["VOL_SHOCK"] },
  { id: "brk", label: "Breakouts", rules: ["HOD_BRK", "LOD_BRK", "ORB_UP", "ORB_DN", "PDH_BRK", "PDL_BRK", "HI52", "LO52", "GAP_UP", "GAP_DN"] },
  { id: "ind", label: "Indicators", rules: ["VWAP_UP", "VWAP_DN", "EMA_UP", "EMA_DN", "RSI_OB", "RSI_OS"] },
  { id: "flow", label: "Order flow", rules: ["BUY_PRESS", "SELL_PRESS"] },
  { id: "fut", label: "Futures OI", rules: ["FUT_LB", "FUT_SB", "FUT_SC", "FUT_LU"] },
];

export function Scanner() {
  useTT((s) => s.alertTick);
  useTT((s) => s.tick);
  const [grp, setGrp] = useState("");
  const [dir, setDir] = useState(0);
  const [sev, setSev] = useState(1);
  const [bucket, setBucket] = useState("");
  const [kind, setKind] = useState<"" | "S" | "I" | "F">("");
  const [mine, setMine] = useState(false);
  const watch = new Set(usePrefs((s) => s.watch));
  const rules = grp ? new Set(GROUPS.find((g) => g.id === grp)!.rules) : null;
  const list = board.alerts.filter((a) => (!rules || rules.has(a.rule)) && (!dir || a.dir === dir) && a.sev >= sev
    && (!kind || (kind === "I" ? a.kind === "I" || a.kind === "E" : a.kind === kind))
    && (!bucket || board.byKey.get(a.key)?.bucket === bucket) && (!mine || watch.has(a.key))).slice(-400).reverse();
  const counts = new Map<string, number>();
  for (const a of board.alerts) counts.set(a.rule, (counts.get(a.rule) ?? 0) + 1);
  const newest = list[0]?.id;
  return (
    <>
      <div className="h1">
        <h1>Live scanner</h1>
        <span className="sub">{board.alerts.length} alerts today · every stock and index, scanned each second</span>
        <NotifyControls />
      </div>
      <div className="toolbar">
        <div className="chips">
          <button className={`chip ${!grp ? "on" : ""}`} onClick={() => setGrp("")}>All signals</button>
          {GROUPS.map((g) => <button key={g.id} className={`chip ${grp === g.id ? "on" : ""}`} onClick={() => setGrp(g.id)}>
            {g.label} <span className="muted">{g.rules.reduce((a, r) => a + (counts.get(r) ?? 0), 0)}</span></button>)}
        </div>
        <div className="seg">
          {[[0, "Both"], [1, "▲ Bullish"], [-1, "▼ Bearish"]].map(([v, l]) => <button key={v} className={dir === v ? "on" : ""} onClick={() => setDir(v as number)}>{l}</button>)}
        </div>
        <div className="seg">
          {[[1, "All"], [2, "Notable+"], [3, "Strong"]].map(([v, l]) => <button key={v} className={sev === v ? "on" : ""} onClick={() => setSev(v as number)}>{l}</button>)}
        </div>
        <div className="seg">
          {[["", "Everything"], ["S", "Stocks"], ["I", "Indices"], ["F", "Futures"]].map(([v, l]) => <button key={v} className={kind === v ? "on" : ""} onClick={() => setKind(v as "" | "S" | "I" | "F")}>{l}</button>)}
        </div>
        <select className="sel" value={bucket} onChange={(e) => setBucket(e.target.value)}>
          <option value="">Any segment</option>
          {["LARGE", "MID", "SMALL", "MICRO", "OTHER"].map((b) => <option key={b} value={b}>{BUCKET_LABEL[b]}</option>)}
        </select>
        <button className={`chip ${mine ? "on" : ""}`} onClick={() => setMine(!mine)}>★ My watchlist only</button>
      </div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 1.5fr) minmax(0, 1fr)" }}>
        <div className="card" style={{ maxHeight: "calc(100vh - 200px)", overflow: "auto" }}>
          <div className="alist">{list.map((a) => <AlertRow key={a.id} a={a} fresh={a.id === newest && Date.now() - a.ts < 10_000} />)}</div>
          {!list.length && <div className="empty">No alerts match. During market hours the scanner checks every second.</div>}
        </div>
        <div className="grid" style={{ alignContent: "start" }}>
          <div className="card">
            <h3>Today by signal</h3>
            <table className="ml"><tbody>
              {[...counts.entries()].sort((a, b) => b[1] - a[1]).map(([rule, n]) => (
                <tr key={rule}><td>{board.rules[rule] ?? rule}</td><td className="r num strong">{n}</td></tr>
              ))}
            </tbody></table>
          </div>
          <RuleHelp />
        </div>
      </div>
    </>
  );
}

function RuleHelp() {
  return (
    <div className="card note">
      <h3>What fires an alert</h3>
      <b>Momentum burst</b>: 5-min move ≥ 2.5× its typical size (daily ATR scaled), RVOL ≥ 1.5, on the right side of VWAP.<br />
      <b>Volume shock</b>: last 5 minutes ≥ 5× the average 5-minute volume and ≥ ₹1 Cr traded.<br />
      <b>Day high / low</b>: a new extreme after the old one held 20+ minutes, with VWAP and volume agreeing.<br />
      <b>Opening range</b>: break of the first 15 minutes' high or low. <b>Prev day</b>: cross of yesterday's high or low.<br />
      <b>52-week</b>: trading beyond the 52-week high or low. <b>Gap</b>: open ≥ 2% from the previous close.<br />
      <b>VWAP</b>: crossing after 10+ minutes on the other side with RVOL ≥ 1.5. <b>EMA</b>: 9/21 cross on 5-min bars. <b>RSI</b>: 5-min RSI above 75 / below 25.<br />
      <b>Order flow</b>: bid (or ask) quantity ≥ 75% of the visible book for a minute while price moves the same way.<br />
      <b>Big move</b>: day change crossing 3, 5, 8, 10, 15, 20% (indices 1–4%).<br />
      Alerts describe what happened; they are not trade advice. Severity: grey info, blue notable, amber strong.
    </div>
  );
}

export function NotifyControls() {
  const p = usePrefs();
  return (
    <div className="chips" style={{ marginLeft: "auto" }}>
      <button className={`chip ${p.sound ? "on" : ""}`} onClick={() => p.set({ sound: !p.sound })}>{p.sound ? "🔊 Sound on" : "🔇 Sound off"}</button>
      <select className="sel" value={p.minSev} onChange={(e) => p.set({ minSev: Number(e.target.value) })} title="Pop-up and sound threshold">
        <option value={1}>Pop up: every alert</option><option value={2}>Pop up: notable+</option><option value={3}>Pop up: strong only</option><option value={9}>Pop up: never</option>
      </select>
      <button className={`chip ${p.desktop ? "on" : ""}`} onClick={async () => {
        if (!p.desktop && "Notification" in window && Notification.permission !== "granted") await Notification.requestPermission();
        p.set({ desktop: !p.desktop });
      }}>🖥 Desktop notifications {p.desktop ? "on" : "off"}</button>
    </div>
  );
}

export function Watchlists({ id }: { id?: string }) {
  useTT((s) => s.tick);
  useTT((s) => s.alertTick);
  const watch = usePrefs((s) => s.watch);
  const all = stocks();
  if (id) {
    const l = LISTS.find((x) => x.id === id);
    const rows = id === "mine" ? all.filter((r) => watch.includes(r.key)) : l ? l.pick(all) : [];
    return (
      <>
        <div className="h1">
          <button className="iconbtn" onClick={() => go("#/watchlists")}>←</button>
          <h1>{id === "mine" ? "★ My watchlist" : l?.label}</h1>
          <span className="sub">{rows.length} stocks · {id === "mine" ? "star any stock to add it" : l?.hint} · updates live</span>
        </div>
        <StockTable rows={rows} initialSort={id === "vol" ? "rvol" : "chg"} />
      </>
    );
  }
  return (
    <>
      <div className="h1">
        <h1>Auto watchlists</h1>
        <span className="sub">rebuilt from the live board every half second · click a list for the full table</span>
      </div>
      <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(330px, 1fr))" }}>
        <div className="card">
          <h3><a href="#/watchlists/mine" style={{ color: "var(--warn)" }}>★ My watchlist</a><small>{watch.length}</small></h3>
          <MoverList rows={all.filter((r) => watch.includes(r.key)).slice(0, 10)} empty="Star (☆) any stock in a table or chart to pin it here." />
        </div>
        {LISTS.map((l) => {
          const rows = l.pick(all);
          return (
            <div key={l.id} className="card">
              <h3><a href={`#/watchlists/${l.id}`} className={l.tone === "up" ? "up" : l.tone === "dn" ? "dn" : ""}>{l.label} ›</a><b className="strong">{rows.length}</b></h3>
              <div className="note" style={{ marginTop: -4, marginBottom: 6 }}>{l.hint}</div>
              <MoverList rows={rows.slice(0, 8)} empty="Nobody qualifies right now." />
            </div>
          );
        })}
      </div>
    </>
  );
}

export function lastAlertTime(a?: Alert) {
  return a ? timeHM(a.ts) : "";
}
