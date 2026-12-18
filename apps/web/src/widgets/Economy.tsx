import { useState } from "react";
import { api } from "../api/http";
import type { EconCard, EconomyOut } from "../api/types";
import { Delta, Empty, PanelHeader, Segmented, StatusTag } from "../components";
import { usePoll } from "../hooks";
import { fmtClock } from "../lib/format";
import { Spark } from "./Desk";

const fmtV = (c: EconCard) => {
  const v = c.value ?? 0;
  const d = Math.abs(v) >= 1000 ? 0 : Math.abs(v) >= 100 ? 1 : 2;
  return `${v.toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d })}${c.units === "%" || c.transform === "yoy" ? "%" : ""}`;
};
const chg = (c: EconCard, ref: number | null | undefined) => {
  if (ref === null || ref === undefined || c.value === undefined) return null;
  if (c.transform === "diff") return `${c.value - ref >= 0 ? "+" : ""}${(c.value - ref).toFixed(0)}`;
  if (c.units === "%" || c.transform === "yoy" || c.id === "T10Y2Y") return `${c.value - ref >= 0 ? "+" : ""}${((c.value - ref) * (c.transform === "yoy" ? 1 : 100)).toFixed(c.transform === "yoy" ? 1 : 0)}${c.transform === "yoy" ? " pp" : " bp"}`;
  return `${((c.value / ref - 1) * 100).toFixed(1)}%`;
};

function Card({ c }: { c: EconCard }) {
  if (!c.available) {
    return <div className="ecard unavailable"><div className="ecard-label">{c.label}</div><div className="muted small">{c.note ?? "unavailable"}</div></div>;
  }
  return (
    <div className="ecard">
      <div className="ecard-top">
        <div><div className="ecard-label">{c.label} {c.stale && <span className="verdict v-ok" title={`Latest value is ${c.age_days} days old`}>stale</span>}</div>
          <div className="muted small">{c.region} · {c.source} · {c.date}</div></div>
        <div className="ecard-val num">{fmtV(c)}</div>
      </div>
      <div className="ecard-mid">
        <Spark points={(c.spark ?? []).map((p) => p[1])} width={170} height={34} />
        <div className="small muted num">1m {chg(c, c.m1) ?? "-"}<br />1y {chg(c, c.y1) ?? "-"}</div>
      </div>
      <ul className="ecard-lines">
        {(c.lines ?? []).map((l, i) => <li key={i} className={`tone-${l.tone}`}>{l.text}{l.sectors.length ? <span className="sectors"> {l.sectors.join(" · ")}</span> : null}</li>)}
      </ul>
    </div>
  );
}

export function EconomyPanel() {
  const { data, error } = usePoll(() => api<EconomyOut>("/api/v1/economy"), 60_000, []);
  const [region, setRegion] = useState<"all" | "India" | "Global" | "US">("all");
  if (!data) return <div className="panel" data-testid="economy-panel"><Empty title={error ? "Economy data unavailable" : "Loading indicators…"} detail={error} /></div>;
  const cards = data.cards.filter((c) => region === "all" || c.region === region);
  return (
    <div className="panel econ" data-testid="economy-panel">
      <div className={`econ-summary stance-${data.summary.stance.toLowerCase()}`}>
        <div className="econ-stance">{data.summary.stance}</div>
        <div>
          <div>{data.summary.text}</div>
          <ul>{data.summary.lines.map((l, i) => <li key={i} className={`tone-${l.tone}`}><b>{l.label}:</b> {l.text}</li>)}</ul>
        </div>
      </div>
      {data.india_live.length > 0 && (
        <div className="econ-live">
          {data.india_live.map((x) => (
            <div key={x.key} className="kcard">
              <div className="kcard-title">{x.label} <StatusTag status={x.status} compact /></div>
              <div className="kcard-big num">{x.value.toLocaleString("en-IN", { maximumFractionDigits: 2 })}</div>
              <Delta pct={x.change_pct} showAbs={false} />
              {x.lines.map((l, i) => <div key={i} className={`small tone-${l.tone}`}>{l.text}</div>)}
            </div>
          ))}
        </div>
      )}
      <PanelHeader title="Indicators" right={<span className="muted small">updated {fmtClock(data.asof, "Asia/Kolkata")} IST</span>}>
        <Segmented label="Region" value={region} onChange={setRegion} options={[{ value: "all", label: "All" }, { value: "India", label: "India" }, { value: "Global", label: "Global" }, { value: "US", label: "US" }]} />
      </PanelHeader>
      <div className="ecards">{cards.map((c) => <Card key={c.id} c={c} />)}</div>
      <div className="panel-foot"><span>{data.note}</span></div>
    </div>
  );
}

export function EconomyMini() {
  const { data, error } = usePoll(() => api<EconomyOut>("/api/v1/economy"), 120_000, []);
  if (!data) return <div className="panel"><Empty title={error ? "Unavailable" : "Loading…"} detail={error} /></div>;
  return (
    <div className="panel" data-testid="economy-mini">
      <div className={`econ-summary small stance-${data.summary.stance.toLowerCase()}`}>
        <div className="econ-stance">{data.summary.stance}</div><div>{data.summary.text}</div>
      </div>
      <ul className="ecard-lines pad">{data.summary.lines.map((l, i) => <li key={i} className={`tone-${l.tone}`}><b>{l.label}:</b> {l.text}</li>)}</ul>
    </div>
  );
}
