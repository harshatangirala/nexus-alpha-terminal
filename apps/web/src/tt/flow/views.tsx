// Renders the result views a workflow node emits (engine.py Ctx.view): metrics, table, line, bar, heat, text, images.
import { useEffect, useMemo, useRef, useState } from "react";
import { LineChart, dm, type Series } from "../deriv";
import { PALETTE, fmtVal, type View } from "./api";

export function Views({ views, wide }: { views: View[]; wide?: boolean }) {
  if (!views.length) return <div className="empty">No results yet. Run the workflow (or this node) to see them here.</div>;
  return <div className={`fviews ${wide ? "wide" : ""}`}>{views.map((v, i) => <ViewCard key={`${v.kind}${i}${v.title}`} v={v} />)}</div>;
}

function ViewCard({ v }: { v: View }) {
  const full = v.kind === "table" || v.kind === "heat" || v.kind === "text" || v.kind === "images";
  return (
    <div className={`card fview ${full ? "full" : ""}`}>
      <h3>{v.title}{v.kind === "table" && <CsvButton v={v} />}</h3>
      <ViewBody v={v} />
    </div>
  );
}

function ViewBody({ v }: { v: View }) {
  switch (v.kind) {
    case "metrics": return <Metrics v={v} />;
    case "table": return <Table v={v} />;
    case "line": return <Line v={v} />;
    case "bar": return <Bars v={v} />;
    case "heat": return <Heat v={v} />;
    case "text": return <p className="note" style={{ margin: 0, whiteSpace: "pre-wrap", fontSize: 12.5 }}>{String(v.text ?? "")}</p>;
    case "images": return <Images v={v} />;
    default: return <pre className="note">{JSON.stringify(v).slice(0, 800)}</pre>;
  }
}

function Metrics({ v }: { v: View }) {
  const items = (v.items ?? []) as { label: string; value: unknown; fmt?: string; sub?: string }[];
  return (
    <div className="stats fstats">
      {items.map((it, i) => {
        const n = typeof it.value === "number" ? it.value : null;
        const tone = n != null && /return|cagr|alpha|sharpe|ic\b|p&l|net/i.test(it.label) ? (n > 0 ? "up" : n < 0 ? "dn" : "") : "";
        return (
          <div className="stat" key={i} title={it.sub || it.label}>
            <span>{it.label}</span><b className={tone}>{fmtVal(it.value, it.fmt)}</b>{it.sub && <small>{it.sub}</small>}
          </div>
        );
      })}
    </div>
  );
}

function cell(x: unknown): string {
  if (typeof x === "number") return fmtVal(x);
  if (x == null) return "—";
  return String(x);
}

function Table({ v }: { v: View }) {
  const cols = (v.columns ?? []) as string[];
  const rows = (v.rows ?? []) as unknown[][];
  const [sort, setSort] = useState<{ c: number; d: 1 | -1 } | null>(null);
  const [q, setQ] = useState("");
  const shown = useMemo(() => {
    let r = rows;
    if (q.trim()) { const n = q.trim().toLowerCase(); r = r.filter((row) => row.some((x) => String(x ?? "").toLowerCase().includes(n))); }
    if (sort) {
      r = [...r].sort((a, b) => {
        const x = a[sort.c], y = b[sort.c];
        if (x == null) return 1;
        if (y == null) return -1;
        return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y))) * sort.d;
      });
    }
    return r.slice(0, 500);
  }, [rows, sort, q]);
  return (
    <>
      {rows.length > 12 && <input className="finput" placeholder="Filter rows…" value={q} onChange={(e) => setQ(e.target.value)} style={{ marginBottom: 6, maxWidth: 260 }} />}
      <div className="ftable">
        <table className="dt sm sticky">
          <thead><tr>{cols.map((c, i) => (
            <th key={i} onClick={() => setSort((s) => (s?.c === i ? { c: i, d: s.d === 1 ? -1 : 1 } : { c: i, d: -1 }))} style={{ cursor: "pointer" }}>
              {c}{sort?.c === i ? (sort.d === 1 ? " ▲" : " ▼") : ""}
            </th>))}</tr></thead>
          <tbody>{shown.map((row, i) => (
            <tr key={i}>{row.map((x, j) => {
              const n = typeof x === "number";
              const tone = n && /ret|chg|pnl|p&l|car|net|ic|alpha/i.test(cols[j] ?? "") ? ((x as number) > 0 ? "up" : (x as number) < 0 ? "dn" : "") : "";
              return <td key={j} className={`${n ? "r num" : ""} ${tone}`} title={typeof x === "string" && x.length > 40 ? x : undefined}>
                {typeof x === "string" && x.length > 90 ? `${x.slice(0, 90)}…` : cell(x)}
              </td>;
            })}</tr>))}</tbody>
        </table>
      </div>
      <div className="note" style={{ marginTop: 4 }}>{v.total != null && v.total > rows.length ? `showing ${rows.length} of ${Number(v.total).toLocaleString("en-IN")} rows` : `${rows.length} rows`}</div>
    </>
  );
}

function CsvButton({ v }: { v: View }) {
  const dl = () => {
    const esc = (x: unknown) => { const s = x == null ? "" : String(x); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
    const text = [(v.columns as string[]).map(esc).join(","), ...(v.rows as unknown[][]).map((r) => r.map(esc).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
    a.download = `${String(v.title).replace(/[^\w-]+/g, "_").slice(0, 50) || "table"}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  };
  return <button className="chip" onClick={dl} title="Download these rows as CSV">CSV</button>;
}

function Line({ v }: { v: View }) {
  const fmt = v.fmt as string | undefined;
  const series: Series[] = ((v.series ?? []) as { name: string; pts: [number, number][] }[])
    .filter((s) => s.pts?.length)
    .map((s, i) => ({ pts: s.pts, color: s.name === "chance" ? "#64748b" : PALETTE[i % PALETTE.length], label: s.name, area: !!v.area && i === 0,
      fmt: (x: number) => fmtVal(x, fmt ?? (Math.abs(x) < 5 ? "f3" : undefined)) }));
  const xfmt = v.x === "time" ? (x: number) => dm(x) + (series[0] && series[0].pts.length > 2 && series[0].pts[series[0].pts.length - 1][0] - series[0].pts[0][0] > 300 * 86400e3 ? ` ${new Date(x).getFullYear() % 100}` : "")
    : (x: number) => (Math.abs(x) < 2 && !Number.isInteger(x) ? x.toFixed(2) : String(Math.round(x)));
  return <LineChart series={series} h={v.square ? 260 : 220} xfmt={xfmt} />;
}

function Bars({ v }: { v: View }) {
  const labels = (v.labels ?? []) as string[];
  const series = (v.series ?? []) as { name: string; values: (number | null)[] }[];
  const vals = series.flatMap((s) => s.values.filter((x): x is number => x != null && Number.isFinite(x)));
  if (!labels.length || !vals.length) return <div className="empty">No data.</div>;
  const ref = typeof v.ref === "number" ? v.ref : 0;
  const lo = Math.min(ref, ...vals), hi = Math.max(ref, ...vals);
  const W = 760, H = 210, L = 46, B = 46, T = 8;
  const bw = (W - L - 8) / labels.length;
  const Y = (x: number) => T + (1 - (x - lo) / (hi - lo || 1)) * (H - T - B);
  const many = labels.length > 14;
  return (
    <div className="smile">
      <svg viewBox={`0 0 ${W} ${H}`} style={{ height: H }} preserveAspectRatio="none">
        <line x1={L} x2={W} y1={Y(ref)} y2={Y(ref)} stroke="#64748b" strokeDasharray="3 3" vectorEffect="non-scaling-stroke" />
        <text x={L - 5} y={Y(hi) + 8} textAnchor="end" className="ax">{fmtVal(hi)}</text>
        <text x={L - 5} y={Y(lo)} textAnchor="end" className="ax">{fmtVal(lo)}</text>
        {labels.map((lab, i) => series.map((s, k) => {
          const x = s.values[i];
          if (x == null || !Number.isFinite(x)) return null;
          const w = bw / series.length;
          const y0 = Y(ref), y1 = Y(x);
          return (
            <rect key={`${i}-${k}`} x={L + i * bw + k * w + 1} y={Math.min(y0, y1)} width={Math.max(1, w - 2)} height={Math.max(1, Math.abs(y1 - y0))}
              fill={series.length > 1 ? PALETTE[k % PALETTE.length] : x >= ref ? "var(--up)" : "var(--dn)"} opacity={0.85}>
              <title>{`${lab}: ${fmtVal(x)}`}</title>
            </rect>
          );
        }))}
        {labels.map((lab, i) => (!many || i % Math.ceil(labels.length / 14) === 0) && (
          <text key={i} x={L + i * bw + bw / 2} y={H - B + 14} textAnchor={many ? "end" : "middle"} className="ax"
            transform={many ? `rotate(-35 ${L + i * bw + bw / 2} ${H - B + 14})` : undefined}>{lab.length > 16 ? `${lab.slice(0, 15)}…` : lab}</text>
        ))}
      </svg>
      {series.length > 1 && <div className="legend">{series.map((s, i) => <span key={i}><i className="sw" style={{ background: PALETTE[i % PALETTE.length] }} />{s.name}</span>)}</div>}
    </div>
  );
}

function Heat({ v }: { v: View }) {
  const rows = (v.rows ?? []) as (string | number)[];
  const cols = (v.cols ?? []) as (string | number)[];
  const vals = (v.values ?? []) as (number | null)[][];
  const flat = vals.flat().filter((x): x is number => x != null && Number.isFinite(x));
  const m = Math.max(1e-12, ...flat.map(Math.abs));
  const color = (x: number | null) => {
    if (x == null || !Number.isFinite(x)) return "transparent";
    const a = Math.min(1, Math.abs(x) / m);
    return v.diverging === false ? `rgba(96,165,250,${0.1 + 0.8 * a})` : x >= 0 ? `rgba(34,197,94,${0.12 + 0.7 * a})` : `rgba(244,63,94,${0.12 + 0.7 * a})`;
  };
  return (
    <div className="ftable">
      <table className="dt sm fheat">
        <thead><tr><th />{cols.map((c, i) => <th key={i} className="r">{String(c)}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i}><th>{String(r)}</th>{cols.map((_, j) => {
            const x = vals[i]?.[j] ?? null;
            return <td key={j} className="r num" style={{ background: color(x) }}>{x == null ? "" : fmtVal(x, v.fmt)}</td>;
          })}</tr>))}</tbody>
      </table>
    </div>
  );
}

function Images({ v }: { v: View }) {
  const S = Number(v.size) || 64;
  const items = (v.items ?? []) as { label: string; px: number[] }[];
  return (
    <div className="fimgs">
      {items.map((it, i) => <Img key={i} S={S} px={it.px} label={it.label} />)}
    </div>
  );
}

function Img({ S, px, label }: { S: number; px: number[]; label: string }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const c = ref.current;
    if (!c) return;
    const ctx = c.getContext("2d");
    if (!ctx) return;
    const img = ctx.createImageData(S, S);
    const scale = px.some((x) => x > 1) ? 1 : 255;
    for (let i = 0; i < S * S; i++) {
      const g = Math.max(0, Math.min(255, (px[i] ?? 0) * scale));
      img.data[i * 4] = g * 0.55; img.data[i * 4 + 1] = g * 0.8; img.data[i * 4 + 2] = g; img.data[i * 4 + 3] = 255;
    }
    ctx.putImageData(img, 0, 0);
  }, [S, px]);
  return <figure><canvas ref={ref} width={S} height={S} /><figcaption>{label}</figcaption></figure>;
}
