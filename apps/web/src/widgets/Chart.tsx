import { useEffect, useRef, useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import {
  CandlestickSeries, ColorType, CrosshairMode, HistogramSeries, LineSeries, createChart,
  type IChartApi, type ISeriesApi, type MouseEventParams, type UTCTimestamp,
} from "lightweight-charts";
import { api, qs } from "../api/http";
import type { Candle, CandleSeries } from "../api/types";
import { Delta, Empty, LinkChip, PanelHeader, Segmented, SourceLine, StatusTag } from "../components";
import { useInstrument, useQuote } from "../hooks";
import { fmtPrice, fmtVolume, tzForKey, venueOf } from "../lib/format";
import { ema, sma } from "../lib/indicators";
import { tzOffsetSeconds } from "../lib/time";
import { useTerminal, type LinkGroup } from "../store";

type Interval = "1" | "5" | "15" | "60" | "D";
const INTERVALS: { value: Interval; label: string }[] = [
  { value: "1", label: "1m" }, { value: "5", label: "5m" }, { value: "15", label: "15m" },
  { value: "60", label: "1h" }, { value: "D", label: "1D" },
];

function cssVar(name: string, fallback = "#888"): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

function rgba(hex: string, a: number): string {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  if (!m) return hex;
  return `rgba(${parseInt(m[1], 16)},${parseInt(m[2], 16)},${parseInt(m[3], 16)},${a})`;
}

/** Last candles per instrument/interval: re-clicking a stock paints immediately, then refreshes. */
const candleCache = new Map<string, CandleSeries>();

interface Handles {
  chart: IChartApi;
  candles: ISeriesApi<"Candlestick">;
  volume: ISeriesApi<"Histogram">;
  sma: ISeriesApi<"Line">;
  ema: ISeriesApi<"Line">;
}

export function ChartPanel(props: IDockviewPanelProps) {
  const params = (props.params ?? {}) as { group?: LinkGroup; interval?: Interval };
  const group: LinkGroup = params.group ?? "A";
  const key = useTerminal((s) => s.selected[group]);
  const [interval, setIv] = useState<Interval>(params.interval ?? "5");
  const [ov, setOv] = useState({ sma: true, ema: true });
  const inst = useInstrument(key);
  const quote = useQuote(key);
  const host = useRef<HTMLDivElement>(null);
  const h = useRef<Handles | null>(null);
  const bars = useRef<Candle[]>([]);
  const timeMap = useRef(new Map<number, Candle>());
  const tzRef = useRef(tzForKey(key));
  const fitKey = useRef("");
  const [series, setSeries] = useState<CandleSeries | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hover, setHover] = useState<Candle | null>(null);
  const [reload, setReload] = useState(0);

  const shift = (t: number) => (interval === "D" ? t : t + tzOffsetSeconds(t, tzRef.current)) as UTCTimestamp;

  // Create the chart once per panel.
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const up = cssVar("--green"), down = cssVar("--rose");
    const chart = createChart(el, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: cssVar("--panel") }, textColor: cssVar("--text-2"),
        fontFamily: cssVar("--mono", "monospace"), fontSize: 11, attributionLogo: true,
      },
      grid: { vertLines: { color: "rgba(110,130,165,0.16)" }, horzLines: { color: "rgba(110,130,165,0.16)" } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: cssVar("--line") },
      timeScale: { borderColor: cssVar("--line"), timeVisible: true, secondsVisible: false, rightOffset: 4 },
    });
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, borderVisible: false,
    });
    candles.priceScale().applyOptions({ scaleMargins: { top: 0.08, bottom: 0.24 } });
    const volume = chart.addSeries(HistogramSeries, { priceScaleId: "vol", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });
    const line = (color: string) => chart.addSeries(LineSeries, {
      color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
    });
    const smaS = line(cssVar("--amber"));
    const emaS = line(cssVar("--cyan"));
    chart.subscribeCrosshairMove((p: MouseEventParams) => {
      setHover(p.time === undefined ? null : timeMap.current.get(p.time as number) ?? null);
    });
    h.current = { chart, candles, volume, sma: smaS, ema: emaS };
    return () => {
      chart.remove();
      h.current = null;
    };
  }, []);

  // Fetch candles for the selected instrument / interval, refresh periodically.
  useEffect(() => {
    if (!key) return;
    let cancelled = false;
    setError(null);
    const ck = `${key}|${interval}`;
    const cached = candleCache.get(ck);
    if (cached) setSeries(cached);
    api<CandleSeries>(`/api/v1/candles?${qs({ key, interval })}`).then(
      (s) => {
        if (s.candles.length) candleCache.set(ck, s);
        if (candleCache.size > 60) candleCache.delete(candleCache.keys().next().value as string);
        if (!cancelled) setSeries(s);
      },
      (e: Error) => !cancelled && setError(e.message),
    );
    const timer = window.setTimeout(() => setReload((r) => r + 1), interval === "D" ? 300_000 : 60_000);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [key, interval, reload]);

  // Push data + overlays into the chart.
  useEffect(() => {
    const c = h.current;
    if (!c || !series) return;
    tzRef.current = series.tz;
    const data = series.candles.map((b) => ({ ...b }));
    bars.current = data;
    const up = cssVar("--green"), down = cssVar("--rose");
    const map = new Map<number, Candle>();
    c.candles.setData(data.map((b) => {
      const t = shift(b.t);
      map.set(t, b);
      return { time: t, open: b.o, high: b.h, low: b.l, close: b.c };
    }));
    timeMap.current = map;
    c.volume.setData(data.map((b) => ({ time: shift(b.t), value: b.v ?? 0, color: rgba(b.c >= b.o ? up : down, 0.32) })));
    const closes = data.map((b) => b.c);
    const toLine = (vals: (number | null)[]) => vals.flatMap((v, i) => (v === null ? [] : [{ time: shift(data[i].t), value: v }]));
    c.sma.setData(ov.sma ? toLine(sma(closes, 20)) : []);
    c.ema.setData(ov.ema ? toLine(ema(closes, 50)) : []);
    const fk = `${series.key}|${series.interval}`;
    if (fitKey.current !== fk && data.length) {
      fitKey.current = fk;
      c.chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, data.length - 150), to: data.length + 4 });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [series, ov]);

  // Merge live ticks into the forming bar.
  useEffect(() => {
    const c = h.current;
    if (!c || !series || series.key !== key || !quote || quote.last == null || quote.prov.status === "UNAVAILABLE") return;
    const data = bars.current;
    if (!data.length) return;
    const last = data[data.length - 1];
    const px = quote.last;
    const ts = Math.floor(Date.parse(quote.prov.exchange_ts ?? quote.prov.observed_at) / 1000);
    if (interval === "D") {
      last.c = px; last.h = Math.max(last.h, px); last.l = Math.min(last.l, px);
    } else {
      const k = Number(interval) * 60;
      if (!Number.isFinite(ts) || ts < last.t) return;                // out of order / simulated loop: wait for refetch
      if (ts >= last.t + k) {
        if (ts - last.t > 4 * 3600) {
          setReload((r) => r + 1);                                      // new session: refetch history
          return;
        }
        data.push({ t: last.t + Math.floor((ts - last.t) / k) * k, o: px, h: px, l: px, c: px, v: null });
      } else {
        last.c = px; last.h = Math.max(last.h, px); last.l = Math.min(last.l, px);
      }
    }
    const b = data[data.length - 1];
    const t = shift(b.t);
    timeMap.current.set(t, b);
    c.candles.update({ time: t, open: b.o, high: b.h, low: b.l, close: b.c });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [quote, series, key, interval]);

  const setInterval_ = (v: Interval) => {
    setIv(v);
    props.api.updateParameters({ ...params, interval: v });
  };
  const toggleGroup = () => props.api.updateParameters({ ...params, group: group === "A" ? "B" : "A" });
  const currency = inst?.currency ?? quote?.currency ?? "INR";
  const tz = series?.tz ?? tzForKey(key, currency);
  const legend = hover ?? bars.current[bars.current.length - 1];
  const symbol = inst?.symbol ?? quote?.symbol ?? key.split(":").pop();

  return (
    <div className="panel chart-panel" data-testid="chart-panel">
      <PanelHeader
        title={
          <>
            <LinkChip group={group} onToggle={toggleGroup} />
            <span className="sym" data-testid="chart-symbol">{symbol}</span>
            <span className="venue">{venueOf(key)}</span>
            <span className="muted name">{inst?.name}</span>
          </>
        }
        right={
          <span className="quote-line">
            <span className="px num">{fmtPrice(quote?.last, currency)}</span>
            {quote?.last != null && <Delta change={quote?.change} pct={quote?.change_pct} />}
            {quote && <StatusTag status={quote.prov.status} note={quote.prov.note} />}
          </span>
        }
      >
        <Segmented label="Interval" value={interval} options={INTERVALS} onChange={setInterval_} />
        <button type="button" className={`tog ${ov.sma ? "on" : ""}`} aria-pressed={ov.sma} onClick={() => setOv((o) => ({ ...o, sma: !o.sma }))}>
          <span className="swatch amber" />SMA 20
        </button>
        <button type="button" className={`tog ${ov.ema ? "on" : ""}`} aria-pressed={ov.ema} onClick={() => setOv((o) => ({ ...o, ema: !o.ema }))}>
          <span className="swatch cyan" />EMA 50
        </button>
      </PanelHeader>
      <div className="legend num">
        {legend ? (
          <>
            <span>O {fmtPrice(legend.o, currency)}</span><span>H {fmtPrice(legend.h, currency)}</span>
            <span>L {fmtPrice(legend.l, currency)}</span><span>C {fmtPrice(legend.c, currency)}</span>
            <span>Vol {fmtVolume(legend.v)}</span>
          </>
        ) : <span>&nbsp;</span>}
      </div>
      <div className="chart-host" ref={host}>
        {error && <div className="overlay"><Empty title="Chart data unavailable" detail={error} /></div>}
        {!error && series && series.candles.length === 0 && (
          <div className="overlay"><Empty title="No candles for this instrument" detail={series.prov.note} /></div>
        )}
      </div>
      <div className="panel-foot">
        <SourceLine prov={series?.prov} tz={tz} />
        <span className="muted">Adjustment: {series?.adjusted ?? "-"} · indicators computed locally</span>
      </div>
    </div>
  );
}
