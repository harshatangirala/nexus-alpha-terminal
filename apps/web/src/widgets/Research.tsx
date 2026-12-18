import type { IDockviewPanelProps } from "dockview-react";
import { api, qs } from "../api/http";
import type { DataStatus, Provenance } from "../api/types";
import { Empty, LinkChip, PanelHeader, StatusTag } from "../components";
import { useInstrument, usePoll } from "../hooks";
import { fmtPrice } from "../lib/format";
import { useTerminal, type LinkGroup } from "../store";

type Num = number | null | undefined;
interface Technicals {
  key: string; symbol: string; provider_note: string; notes: string[];
  local: { bars: number; values: Record<string, Num>; states: string[] };
  provider: Record<string, { value: Num; action?: string }> | null;
  basis: { interval: string; bars: number; adjusted: string; prov: Provenance & { status: DataStatus } };
}
interface Company {
  key: string; symbol: string; name: string; sector?: string | null; isin?: string | null; available: boolean;
  sections: Record<string, Record<string, number | string | null>> | null; prov: Provenance & { status: DataStatus };
}

const fix = (d: number) => (v: Num) => (v === null || v === undefined ? "—" : v.toFixed(d));
const pct = (v: Num) => (v === null || v === undefined ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(2)}%`);
const vol = (v: Num) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`);

const TECH_ROWS: [string, string | null, string[], (v: Num) => string][] = [
  ["RSI (14, Wilder)", "rsi_14", ["RSI_14", "RSI"], fix(1)],
  ["SMA 20", "sma_20", ["SMA_20", "SMA20"], fix(2)], ["SMA 50", "sma_50", ["SMA_50", "SMA50"], fix(2)],
  ["SMA 200", "sma_200", ["SMA_200", "SMA200"], fix(2)], ["EMA 20", "ema_20", ["EMA_20", "EMA20"], fix(2)],
  ["EMA 50", "ema_50", ["EMA_50", "EMA50"], fix(2)], ["MACD histogram (12,26,9)", "macd_hist", ["MACD_HIST", "MACD"], fix(3)],
  ["ATR (14, Wilder)", "atr_14", ["ATR_14", "ATR"], fix(2)], ["ADX (14)", null, ["ADX_14", "ADX"], fix(1)],
  ["Bollinger %B (20, 2, population sd)", "bb_pct_b", [], fix(2)],
  ["Return 20 days", "ret_20d", [], pct], ["Return 60 days", "ret_60d", [], pct], ["Return 250 days", "ret_250d", [], pct],
  ["Realised vol 20d (annualised)", "vol_20d", [], vol], ["52-week high", "high_52w", [], fix(2)], ["52-week low", "low_52w", [], fix(2)],
  ["Distance from 52-week high", "dist_52w_high_pct", [], pct],
];

function groupOf(props: IDockviewPanelProps): [LinkGroup, () => void] {
  const params = (props.params ?? {}) as { group?: LinkGroup };
  const g: LinkGroup = params.group ?? "A";
  return [g, () => props.api.updateParameters({ ...params, group: g === "A" ? "B" : "A" })];
}

export function TechnicalsPanel(props: IDockviewPanelProps) {
  const [group, toggle] = groupOf(props);
  const key = useTerminal((s) => s.selected[group]);
  const inst = useInstrument(key);
  const { data, error } = usePoll(() => api<Technicals>(`/api/v1/research/technicals?${qs({ key })}`), 60_000, [key]);
  const t = data?.key === key ? data : undefined;
  const prov = (names: string[]) => names.map((n) => t?.provider?.[n]).find((x) => x && x.value !== null && x.value !== undefined);
  return (
    <div className="panel" data-testid="technicals-panel">
      <PanelHeader title={<><LinkChip group={group} onToggle={toggle} /><span className="sym">{inst?.symbol ?? key.split(":").pop()}</span>
        <span className="muted">daily</span></>} right={t && <StatusTag status={t.basis.prov.status} note={t.basis.prov.note} compact />} />
      {!t && error && <Empty title="Technicals unavailable" detail={error} />}
      {t && t.local.bars < 2 && <Empty title="Not enough history" detail={t.basis.prov.note ?? "No daily candles for this instrument."} />}
      {t && t.local.bars >= 2 && (
        <div className="scroll">
          <div className="table tech">
            <div className="tr thead"><span className="th">Indicator</span><span className="th r">NEXUS (local)</span><span className="th r">Dhan</span><span className="th r">Diff</span></div>
            {TECH_ROWS.map(([label, lk, pk, f]) => {
              const lv = lk ? t.local.values[lk] : undefined;
              const pv = prov(pk);
              const diff = typeof lv === "number" && typeof pv?.value === "number" ? lv - pv.value : null;
              return (
                <div key={label} className="tr">
                  <span className="td">{label}</span>
                  <span className="td r num">{lk ? f(lv) : <span className="muted">not computed</span>}</span>
                  <span className="td r num" title={pv?.action ? `Dhan label: ${pv.action}` : undefined}>{pv ? f(pv.value) : <span className="muted">{pk.length ? "—" : "n/a"}</span>}</span>
                  <span className="td r num muted">{diff === null ? "" : diff.toFixed(2)}</span>
                </div>
              );
            })}
          </div>
          <div className="section-label">States <span className="muted">(descriptive, not signals to trade)</span></div>
          <div className="chips">{t.local.states.map((s) => <span key={s} className="chip">{s}</span>)}</div>
          <ul className="notes">
            <li>Basis: {t.basis.bars} daily bars · adjustment: {t.basis.adjusted} · Dhan column: {t.provider_note}</li>
            {t.notes.map((n) => <li key={n}>{n}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}

const LABELS: Record<string, string> = {
  MARKET_CAP: "Market cap (₹ Cr)", SECTOR: "Sector", INDUSTRY: "Industry", EPS: "EPS (TTM)", EBITDA: "EBITDA (₹ Cr, TTM)",
  BOOK_VALUE: "Book value / share", DIVIDEND_YIELD: "Dividend yield %", FIFTY_TWO_WEEK_HIGH: "52-week high", FIFTY_TWO_WEEK_LOW: "52-week low",
  PE_RATIO: "P/E", PB_RATIO: "P/B", ROE: "ROE %", ROCE: "ROCE %", DEBT_TO_EQUITY: "Debt / equity", PE_TO_SECTOR_PE: "P/E ÷ sector P/E",
  INDUSTRY_EPS: "Industry EPS", INDUSTRY_DEBT_TO_EQUITY: "Industry D/E", INDUSTRY_PB_RATIO: "Industry P/B", INDUSTRY_CURRENT_RATIO: "Industry current ratio",
  INDUSTRY_DIVIDEND_YIELD: "Industry dividend yield %", INDUSTRY_OPERATING_MARGIN: "Industry operating margin %",
  REPORTING_PERIOD: "Reporting period", PROMOTER_HOLDING: "Promoters %", FII_HOLDING: "FII %", DII_HOLDING: "DII %", PUBLIC_HOLDING: "Public %",
  CHANGE_IN_FII_HOLDING: "FII change (pp, QoQ)", CHANGE_IN_DII_HOLDING: "DII change (pp, QoQ)",
};
const SECTION_TITLES: Record<string, string> = { CO: "Overview", RATIOS: "Ratios", SHP: "Shareholding" };
const show = (v: number | string | null) => (v === null ? "—" : typeof v === "number" ? v.toLocaleString("en-IN", { maximumFractionDigits: 2 }) : v);

export function CompanyPanel(props: IDockviewPanelProps) {
  const [group, toggle] = groupOf(props);
  const key = useTerminal((s) => s.selected[group]);
  const { data, error } = usePoll(() => api<Company>(`/api/v1/research/company?${qs({ key })}`), 300_000, [key]);
  const c = data?.key === key ? data : undefined;
  const shp = c?.sections?.SHP;
  const parts = shp ? (["PROMOTER_HOLDING", "FII_HOLDING", "DII_HOLDING", "PUBLIC_HOLDING"] as const).map((k) => [k, Number(shp[k] ?? 0)] as const) : [];
  return (
    <div className="panel" data-testid="company-panel">
      <PanelHeader title={<><LinkChip group={group} onToggle={toggle} /><span className="sym">{c?.symbol ?? key.split(":").pop()}</span>
        <span className="muted name">{c?.name}</span></>} right={c && <StatusTag status={c.prov.status} note={c.prov.note} compact />} />
      {c?.prov.status === "SIMULATED" && <div className="notice">SIMULATED FUNDAMENTALS for UI testing - not company data. LIVE mode shows Dhan's company info snapshot.</div>}
      {!c && error && <Empty title="Company info unavailable" detail={error} />}
      {c && !c.available && <Empty title="No company info" detail={c.prov.note} />}
      {c?.available && c.sections && (
        <div className="scroll">
          {parts.length > 0 && (
            <div className="shp" title="Shareholding pattern (latest reported quarter)">
              {parts.map(([k, v]) => <div key={k} className={`shp-${k.split("_")[0].toLowerCase()}`} style={{ flexBasis: `${Math.max(0, v)}%` }}>{v >= 8 ? `${LABELS[k].replace(" %", "")} ${v.toFixed(1)}%` : ""}</div>)}
            </div>
          )}
          {Object.entries(c.sections).map(([sec, vals]) => (
            <div key={sec}>
              <div className="section-label">{SECTION_TITLES[sec] ?? sec}</div>
              <div className="kv">{Object.entries(vals).map(([k, v]) => (
                <span key={k} className="kv-pair"><span>{LABELS[k] ?? k}</span><b className="num">{k.includes("FIFTY_TWO") || k === "BOOK_VALUE" ? fmtPrice(typeof v === "number" ? v : null) : show(v)}</b></span>
              ))}</div>
            </div>
          ))}
          <ul className="notes"><li>Latest snapshot only - no history (Dhan company info). ISIN {c.isin ?? "—"}.</li></ul>
        </div>
      )}
    </div>
  );
}
