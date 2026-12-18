// AI Workflow Studio guide: pure graph analysis behind the "+" buttons, the next-step suggestions, the coach line and
// the run order. No React here, so it is unit-tested (guide.test.ts).
import type { NodeSpec, Port } from "./api";

export interface LNode { id: string; type: string; params?: Record<string, unknown>; x?: number; y?: number; label?: string }
export interface LEdge { source: string; target: string; sourceHandle?: string | null; targetHandle?: string | null }
type Spec = Record<string, NodeSpec>;

const inH = (e: LEdge) => e.targetHandle || "in";

/** A node that shows its own results when run (backtests, evaluations, tables, charts, publish): no "+" after it. */
export function isResult(sp: NodeSpec | undefined): boolean {
  return !!sp && (sp.outputs.length === 0 || sp.outputs.every((o) => o.type === "report"));
}

// ------------------------------------------------------------------ suggestions
/** Recommended next steps: "<type>" or "<type>:<output port>" -> [node type, why]. Shown first in the + menu. */
export const NEXT: Record<string, [string, string][]> = {
  "src.daily": [["feat.technical", "RSI, MACD, ADX and other indicators"], ["feat.returns", "past returns and momentum"],
    ["prep.liquidity", "drop thinly traded stocks first"], ["label.forward", "say what a model should predict"], ["cv.charts", "draw chart images for a vision model"]],
  "src.index": [["bt.options", "backtest option strategies on the index"], ["feat.returns", "index returns and momentum"], ["feat.volatility", "realised volatility"], ["out.chart", "plot it"]],
  "src.intraday": [["feat.returns", "intraday returns"], ["feat.volume", "volume and liquidity"], ["prep.resample", "change the bar size"], ["out.chart", "plot it"]],
  "src.news": [["nlp.sentiment", "score each headline (FinBERT)"], ["nlp.zeroshot", "tag events: results, orders, deals…"], ["out.text_table", "just read the headlines"]],
  "src.snapshot": [["out.table", "a live screener table"], ["sig.rank", "rank the board on any field"], ["prep.select", "keep only some fields"]],
  "prep.*": [["feat.returns", "past returns and momentum"], ["feat.technical", "technical indicators"], ["feat.volatility", "volatility"], ["label.forward", "say what a model should predict"]],
  "prep.normalize": [["split.walk", "walk-forward folds: an honest out-of-sample test"], ["ml.train", "train a model"], ["split.time", "one train / test split"]],
  "feat.*": [["label.forward", "then train a model to predict returns"], ["sig.rules", "or trade simple rules (no ML)"], ["feat.technical", "add more indicators"], ["feat.volatility", "add volatility"]],
  "feat.returns": [["sig.rank", "rank stocks on momentum → portfolio (no ML)"], ["feat.volatility", "add volatility"], ["feat.technical", "add indicators"], ["label.forward", "then train a model"]],
  "feat.technical": [["feat.trend", "moving averages (the Rule builder's default rule uses them)"], ["sig.rules", "trade rules like RSI < 30"], ["label.forward", "then train a model"], ["feat.volume", "volume features"]],
  "feat.trend": [["sig.rules", "trade rules like close above SMA 200"], ["label.forward", "then train a model"], ["feat.market", "market regime"]],
  "label.*": [["split.walk", "walk-forward folds: an honest out-of-sample test"], ["ml.train", "train LightGBM / XGBoost / logistic"], ["ml.automl", "try many models, keep the best"],
    ["prep.normalize", "scale features first"]],
  "label.forward": [["split.walk", "walk-forward folds: an honest out-of-sample test"], ["ml.train", "train LightGBM / XGBoost / logistic"], ["ml.automl", "try many models, keep the best"],
    ["cv.charts", "chart images labelled with the target"]],
  "split.*": [["ml.train", "train LightGBM / XGBoost / logistic"], ["ml.automl", "try many models, keep the best"], ["nn.train", "feed a neural network (its data input)"]],
  "*:pred": [["eval.classify", "how accurate is it (AUC, within-date AUC)"], ["eval.ic", "does the score rank future returns"], ["sig.rank", "turn the score into a portfolio"],
    ["out.publish", "send the scores to the Recommendations desk"]],
  "*:model": [["eval.importance", "which features mattered"]],
  "ml.ensemble": [["eval.classify", "how accurate is it"], ["eval.ic", "does the score rank future returns"], ["sig.rank", "turn the score into a portfolio"]],
  "nn.input": [["nn.lstm", "a recurrent layer for sequences"], ["nn.conv1d", "a 1-D convolution"], ["nn.transformer", "self-attention"], ["nn.dense", "a plain dense layer"]],
  "nn.lstm": [["nn.dropout", "regularise"], ["nn.dense", "output head"], ["nn.train", "train it (net input)"]],
  "nn.gru": [["nn.dropout", "regularise"], ["nn.dense", "output head"], ["nn.train", "train it (net input)"]],
  "nn.conv1d": [["nn.pool", "downsample"], ["nn.transformer", "attention on top"], ["nn.globalpool", "collapse time"]],
  "nn.transformer": [["nn.globalpool", "collapse time"], ["nn.dense", "output head"]],
  "nn.*": [["nn.dense", "output head"], ["nn.dropout", "regularise"], ["nn.train", "train it (net input)"]],
  "cv.charts:images": [["cv.embed", "pretrained ResNet features (fast)"], ["cv.finetune", "fine-tune ResNet end to end (slow)"]],
  "cv.embed": [["split.walk", "walk-forward folds"], ["ml.train", "train a model on the image features"]],
  "nlp.*": [["nlp.to_panel", "headline scores → daily per-stock features"], ["nlp.event_study", "what prices did after good or bad news"], ["out.text_table", "read the scored headlines"]],
  "nlp.to_panel": [["label.forward", "then train a model"], ["sig.rank", "rank stocks on news tone"], ["feat.returns", "add price features"]],
  "sig.*": [["bt.portfolio", "returns, Sharpe, drawdown of the portfolio"], ["bt.trades", "every trade with stops and targets"], ["sig.combine", "blend with another signal"], ["out.table", "see the positions"]],
};

/** Recommended producers for an empty input, by port type (the + on a node's left side). */
export const FEED: Record<string, [string, string][]> = {
  panel: [["src.daily", "daily prices for a stock universe"], ["src.index", "index prices"], ["label.forward", "prices with a target attached"], ["split.walk", "walk-forward folds"]],
  table: [["src.news", "news headlines"], ["nlp.sentiment", "headlines scored for tone"]],
  nn: [["nn.input", "the network's input layer"], ["nn.dense", "a dense layer"], ["nn.lstm", "an LSTM layer"]],
  images: [["cv.charts", "chart images drawn from prices"]],
  model: [["ml.train", "a trained model"]],
  report: [["bt.portfolio", "a portfolio backtest"], ["bt.options", "an options backtest"]],
};

const lookup = (type: string, port?: string): [string, string][] | undefined => {
  const [cat] = type.split(".");
  return (port && (NEXT[`${type}:${port}`] ?? NEXT[`*:${port}`])) || NEXT[type] || NEXT[`${cat}.*`];
};

/** Nodes with an input that accepts `portType`, recommended ones first (with a reason). */
export function suggestNext(spec: Spec, type: string, port: Port): { type: string; why?: string; rec: boolean }[] {
  const ok = (t: string) => !!spec[t]?.inputs.some((i) => i.type === port.type);
  const rec = (lookup(type, port.id) ?? []).filter(([t]) => ok(t)).map(([t, why]) => ({ type: t, why, rec: true }));
  const seen = new Set(rec.map((r) => r.type));
  const rest = Object.values(spec).filter((s) => ok(s.type) && !seen.has(s.type)).map((s) => ({ type: s.type, rec: false }));
  return [...rec, ...rest];
}

/** Nodes with an output of `portType`, recommended ones first. */
export function suggestFeed(spec: Spec, portType: string): { type: string; why?: string; rec: boolean }[] {
  const ok = (t: string) => !!spec[t]?.outputs.some((o) => o.type === portType);
  const rec = (FEED[portType] ?? []).filter(([t]) => ok(t)).map(([t, why]) => ({ type: t, why, rec: true }));
  const seen = new Set(rec.map((r) => r.type));
  return [...rec, ...Object.values(spec).filter((s) => ok(s.type) && !seen.has(s.type)).map((s) => ({ type: s.type, rec: false }))];
}

// ------------------------------------------------------------------ graph analysis
const SCORE_MAKERS = new Set(["ml.train", "ml.automl", "ml.ensemble", "nn.train", "cv.finetune"]);
type NeedKind = "label" | "signal" | "score";
const PROVIDES: Record<NeedKind, (t: string) => boolean> = {
  label: (t) => t.startsWith("label."), signal: (t) => t.startsWith("sig."), score: (t) => SCORE_MAKERS.has(t),
};
/** What a node needs upstream (from the ops' `pan.need(...)` checks): [kind, through input port, condition on params]. */
const REQUIRES: Record<string, [NeedKind, string, ((p: Record<string, unknown>) => boolean)?][]> = {
  "ml.train": [["label", "in"]], "ml.automl": [["label", "in"]], "cv.finetune": [["label", "in"]], "nn.train": [["label", "data"]],
  "eval.classify": [["label", "in"], ["score", "in", (p) => (p.field ?? "score") === "score"]],
  "eval.ic": [["label", "in"], ["score", "in", (p) => (p.field ?? "score") === "score"]],
  "sig.rank": [["score", "in", (p) => (p.field ?? "score") === "score"]],
  "bt.portfolio": [["signal", "in"]], "bt.trades": [["signal", "in"]],
};
export const FIX: Record<NeedKind, Record<string, string | null>> = {
  label: { "*": "label.forward" }, signal: { "bt.trades": "sig.rules", "*": "sig.rank" }, score: { "*": null },
};

/** Which step makes a field (the names written by nexus/flow/ops_*.py). Base price fields need no step. */
export const FIELD_SOURCES: [RegExp, string][] = [
  [/^(sma|ema)_\d+(_\d+)?_(dist|cross|spread)$/, "feat.trend"],
  [/^(rsi|macd_hist|bb_pctb|stoch_k|willr|cci|adx|di_diff|mfi|obv_slope|donch_pos|dist_52h|dist_52l|roc_\d+)$/, "feat.technical"],
  [/^ret_\d+/, "feat.returns"],
  [/^(vol_\d+|atr_pct|park_\d+|gk_\d+|dvol_\d+)$/, "feat.volatility"],
  [/^(rvol_\d+|log_value|amihud|vol_z|upvol_share)$/, "feat.volume"],
  [/^(beta|corr|ivol)_\d+$/, "feat.beta"],
  [/^(mkt_trend|mkt_ret20|mkt_vol20|vix|vix_chg5|breadth|dispersion)$/, "feat.market"],
  [/^rs_/, "feat.relative"],
  [/^(dow|month|turn_of_month|days_to_month_end)$/, "feat.calendar"],
];
const KIND_OF_FIELD: [RegExp, NeedKind][] = [[/^(label|fwd_ret)$/, "label"], [/^(score|score_live|is_test|fold)$/, "score"], [/^(weight|rebal)$/, "signal"]];
export const producerOf = (field: string): string | null => FIELD_SOURCES.find(([re]) => re.test(field))?.[1] ?? null;

/** Field names a node's settings refer to: "column" settings and both sides of rules (numbers excluded). */
export function fieldRefs(sp: NodeSpec, params: Record<string, unknown>): string[] {
  const out: string[] = [];
  for (const p of sp.params) {
    const v = params[p.id] ?? p.default;
    if (p.type === "column" && typeof v === "string" && v) out.push(v);
    if (p.type === "rules" && Array.isArray(v)) {
      for (const r of v as { a?: unknown; b?: unknown }[]) {
        for (const x of [r?.a, r?.b]) if (typeof x === "string" && x && !Number.isFinite(Number(x))) out.push(x);
      }
    }
  }
  return [...new Set(out)];
}

export interface Need { node: string; kind: NeedKind | "field"; port: string; fix: string | null; field?: string }
export interface Analysis {
  order: string[];                         // run order (topological, read left to right)
  step: Record<string, number>;            // node -> 1-based step number
  ends: string[];                          // loose ends: not a result node and nothing reads its output
  missing: Record<string, Port[]>;         // required inputs with no wire
  results: string[];                       // nodes that show results
  needs: Need[];                           // upstream requirements that are not met
  upTypes: Record<string, string[]>;       // node -> types of every step before it
  stages: Record<"data" | "features" | "target" | "model" | "result", boolean>;
}

export function analyse(nodes: LNode[], edges: LEdge[], spec: Spec): Analysis {
  const ids = new Set(nodes.map((n) => n.id));
  const es = edges.filter((e) => ids.has(e.source) && ids.has(e.target));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const ins = new Map<string, LEdge[]>(), outs = new Map<string, LEdge[]>();
  for (const e of es) {
    ins.set(e.target, [...(ins.get(e.target) ?? []), e]);
    outs.set(e.source, [...(outs.get(e.source) ?? []), e]);
  }
  // topological order; among ready nodes the left-most (then top-most) goes first
  const indeg = new Map(nodes.map((n) => [n.id, 0]));
  for (const e of es) indeg.set(e.target, (indeg.get(e.target) ?? 0) + 1);
  const key = (id: string) => [byId.get(id)?.x ?? 0, byId.get(id)?.y ?? 0];
  const ready = nodes.filter((n) => !indeg.get(n.id)).map((n) => n.id);
  const order: string[] = [];
  while (ready.length) {
    ready.sort((a, b) => key(a)[0] - key(b)[0] || key(a)[1] - key(b)[1]);
    const u = ready.shift()!;
    order.push(u);
    for (const e of outs.get(u) ?? []) {
      indeg.set(e.target, indeg.get(e.target)! - 1);
      if (indeg.get(e.target) === 0) ready.push(e.target);
    }
  }
  for (const n of nodes) if (!order.includes(n.id)) order.push(n.id);   // cycles cannot be drawn, but never lose a node
  const step = Object.fromEntries(order.map((id, i) => [id, i + 1]));

  const results: string[] = [], ends: string[] = [], missing: Record<string, Port[]> = {};
  for (const id of order) {
    const n = byId.get(id)!;
    const sp = spec[n.type];
    if (!sp) continue;
    if (isResult(sp)) results.push(id);
    else if (sp.outputs.length && !(outs.get(id) ?? []).length) ends.push(id);
    const miss = sp.inputs.filter((p) => !p.optional && !(ins.get(id) ?? []).some((e) => inH(e) === p.id));
    if (miss.length) missing[id] = miss;
  }

  const upstream = (id: string, port: string): Set<string> => {   // every node feeding `port` of `id`, transitively
    const seen = new Set<string>();
    const st = (ins.get(id) ?? []).filter((e) => inH(e) === port).map((e) => e.source);
    while (st.length) {
      const u = st.pop()!;
      if (seen.has(u)) continue;
      seen.add(u);
      st.push(...(ins.get(u) ?? []).map((e) => e.source));
    }
    return seen;
  };
  const needs: Need[] = [];
  for (const id of order) {
    const n = byId.get(id)!;
    for (const [kind, port, cond] of REQUIRES[n.type] ?? []) {
      if (!(ins.get(id) ?? []).some((e) => inH(e) === port)) continue;   // unwired: reported as a missing input instead
      if (cond && !cond(n.params ?? {})) continue;
      const up = upstream(id, port);
      if (![...up].some((u) => PROVIDES[kind](byId.get(u)!.type))) needs.push({ node: id, kind, port, fix: FIX[kind][n.type] ?? FIX[kind]["*"] });
    }
  }
  // fields named in a node's settings (rule fields, "score field" …) must be made by a step before it
  const upTypes: Record<string, string[]> = {};
  for (const id of order) {
    const n = byId.get(id)!;
    const sp = spec[n.type];
    if (!sp) continue;
    const all = new Set<string>();
    for (const p of sp.inputs) for (const u of upstream(id, p.id)) all.add(byId.get(u)!.type);
    upTypes[id] = [...all];
    const port = sp.inputs.find((p) => p.type === "panel")?.id;
    if (!port || !(ins.get(id) ?? []).some((e) => inH(e) === port)) continue;
    const before = new Set([...upstream(id, port)].map((u) => byId.get(u)!.type));
    for (const f of fieldRefs(sp, n.params ?? {})) {
      const kind = KIND_OF_FIELD.find(([re]) => re.test(f))?.[1];
      if (kind) {
        if (!needs.some((x) => x.node === id && x.kind === kind) && ![...before].some((t) => PROVIDES[kind](t))) {
          needs.push({ node: id, kind, port, fix: FIX[kind][n.type] ?? FIX[kind]["*"], field: f });
        }
        continue;
      }
      const prod = producerOf(f);
      if (prod && !before.has(prod) && !needs.some((x) => x.node === id && x.fix === prod)) needs.push({ node: id, kind: "field", port, fix: prod, field: f });
    }
  }

  const cats = new Set(nodes.map((n) => spec[n.type]?.cat));
  const stages = {
    data: cats.has("data"),
    features: ["prep", "feat", "cv", "nlp"].some((c) => cats.has(c)),
    target: cats.has("label"),
    model: ["ml", "nn", "sig"].some((c) => cats.has(c)) || nodes.some((n) => n.type === "bt.options"),
    result: results.length > 0,
  };
  return { order, step, ends, missing, results, needs, upTypes, stages };
}

/** Where to insert a missing target: above any split / normalize steps feeding the node (the target belongs before them). */
export function insertionEdge<E extends LEdge>(nodeId: string, port: string, nodes: LNode[], edges: E[], spec: Spec): E | null {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  let t = nodeId, p = port;
  for (let i = 0; i < 50; i++) {
    const e = edges.find((x) => x.target === t && inH(x) === p);
    if (!e) return null;
    const src = byId.get(e.source);
    const sc = src && spec[src.type];
    if (src && sc && (sc.cat === "split" || src.type === "prep.normalize") && sc.inputs.some((x) => x.id === "in")) { t = src.id; p = "in"; continue; }
    return e;
  }
  return null;
}

// ------------------------------------------------------------------ coach
export type CoachAction =
  | { kind: "start" }
  | { kind: "menu"; node: string; side: "in" | "out"; port?: string }
  | { kind: "insert"; node: string; port: string; type: string }
  | { kind: "select"; node: string }
  | { kind: "run" }
  | { kind: "results"; node: string };
export interface Tip { level: "start" | "todo" | "info" | "ready" | "done"; text: string; action?: { label: string; act: CoachAction } }

const NEED_TEXT: Record<NeedKind | "field", (who: string, fix: string | null, field?: string) => string> = {
  field: (who, fix, field) => `${who} uses the field “${field}”, which “${fix}” makes, but no step before it does. Insert “${fix}” before it?`,
  label: (who, fix) => `${who} has nothing to learn from: it needs a target (what to predict) upstream. Insert “${fix}” before it?`,
  signal: (who, fix) => `${who} needs position weights from a signal step. Insert “${fix}” before it?`,
  score: (who) => `${who} uses the model score, but no model is upstream: add a model before it, or pick another field in its settings.`,
};

/** Plain-language next step for the current graph, most important first. */
export function coach(a: Analysis, nodes: LNode[], spec: Spec,
  run?: { status: string; ms: number | null; fresh: boolean; withViews: string[]; errors?: Record<string, string> }): Tip[] {
  const name = (id: string) => {
    const n = nodes.find((x) => x.id === id);
    return `“${n?.label || spec[n?.type ?? ""]?.label || id}”`;
  };
  const tips: Tip[] = [];
  if (!nodes.length) return [{ level: "start", text: "Start with data: add a data source, then follow the + buttons.", action: { label: "＋ Add a data source", act: { kind: "start" } } }];
  // failures of the last run, turned into a fix where the cause is a missing field
  for (const id of a.order) {
    const err = run?.errors?.[id];
    if (!err) continue;
    const field = /has no field '([^']+)'/.exec(err)?.[1];
    const kind = field ? KIND_OF_FIELD.find(([re]) => re.test(field))?.[1] : undefined;
    const fix = field ? (kind ? FIX[kind]["*"] : producerOf(field)) : null;
    const n = nodes.find((x) => x.id === id);
    const panelIn = n && spec[n.type]?.inputs.find((p) => p.type === "panel")?.id;
    if (a.needs.some((x) => x.node === id)) continue;                   // the pre-run check already explains it
    if (field && fix && (a.upTypes[id] ?? []).includes(fix)) {
      tips.push({ level: "todo", text: `${name(id)} failed last run because “${field}” was missing; a step that makes it is now in place. Run again.`, action: { label: "▶ Run again", act: { kind: "run" } } });
    } else if (field && fix && panelIn) {
      tips.push({ level: "todo", text: `${name(id)} failed: no step before it makes “${field}”. Insert “${spec[fix]?.label ?? fix}” before it?`,
        action: { label: `Insert ${spec[fix]?.label ?? fix}`, act: { kind: "insert", node: id, port: panelIn, type: fix } } });
    } else {
      tips.push({ level: "todo", text: `${name(id)} failed: ${err.length > 150 ? `${err.slice(0, 150)}…` : err}`, action: { label: "Show the error", act: { kind: "results", node: id } } });
    }
  }
  for (const [id, ports] of Object.entries(a.missing)) {
    const p = ports[0];
    tips.push({ level: "todo", text: `${name(id)} is missing its ${p.label.toLowerCase()} input. Click the + on its left, or drag a wire into it.`,
      action: { label: "＋ Connect input", act: { kind: "menu", node: id, side: "in", port: p.id } } });
  }
  for (const nd of a.needs) {
    tips.push({ level: "todo", text: NEED_TEXT[nd.kind](name(nd.node), nd.fix && (spec[nd.fix]?.label ?? nd.fix), nd.field),
      action: nd.fix ? { label: `Insert ${spec[nd.fix]?.label ?? nd.fix}`, act: { kind: "insert", node: nd.node, port: nd.port, type: nd.fix } } : { label: "Show me", act: { kind: "select", node: nd.node } } });
  }
  const lastEnd = [...a.ends].sort((x, y) => a.step[y] - a.step[x])[0];
  if (!a.results.length && lastEnd) {
    tips.push({ level: "todo", text: `Nothing shows a result yet. Click the + after ${name(lastEnd)} and pick a backtest, an evaluation or a table.`,
      action: { label: "＋ Add next step", act: { kind: "menu", node: lastEnd, side: "out" } } });
  }
  const blocking = tips.length > 0;
  if (a.results.length) {
    for (const id of a.ends) {
      tips.push({ level: "info", text: `${name(id)} is a loose end: it runs, but nothing uses its output. Add a step after it, or delete it.`,
        action: { label: "＋ Add next step", act: { kind: "menu", node: id, side: "out" } } });
    }
  }
  if (!blocking && a.results.length) {
    const outs = a.results.map(name);
    if (run?.fresh && run.status === "done") {
      tips.unshift({ level: "done", text: `Done in ${((run.ms ?? 0) / 1000).toFixed(1)} s. Double-click any 🏁 output to see its results.`,
        action: run.withViews.length ? { label: "Open results", act: { kind: "results", node: run.withViews[0] } } : undefined });
    } else {
      tips.unshift({ level: "ready", text: `Ready: ${a.order.length} step${a.order.length > 1 ? "s" : ""} run in the numbered order → ${outs.length} output${outs.length > 1 ? "s" : ""} (${outs.slice(0, 3).join(", ")}${outs.length > 3 ? ", …" : ""}).`,
        action: { label: "▶ Run workflow", act: { kind: "run" } } });
    }
  }
  return tips;
}

export interface Rect { l: number; r: number; t: number; b: number }

/** Where the + menu goes inside the canvas (w x h): beside the + on the given side, else below, above or on the far side of
 * the step (far side only when `far`), never over the step itself; the height shrinks to the room left (not below minH).
 * When nothing fits, `shift` is how far to pan the canvas so it fits beside the +. */
export function placeMenu(canvas: { w: number; h: number }, plus: Rect, step: Rect, side: "left" | "right",
  size = { w: 340, h: 430, minH: 260 }, far = true, gap = 10): { x: number; y: number; h: number; fits: boolean; shift: number } {
  const n = { l: Math.min(step.l, plus.l), r: Math.max(step.r, plus.r), t: Math.min(step.t, plus.t), b: Math.max(step.b, plus.b) };
  const W = size.w, pad = 8;
  const clampX = (x: number) => Math.max(pad, Math.min(x, canvas.w - W - pad));
  const sideY = Math.max(pad, Math.min(plus.t - 24, canvas.h - size.minH - pad));
  const at = (x: number, y: number) => ({ x, y, h: Math.min(size.h, canvas.h - pad - y) });
  const leftOf = at(n.l - W - gap, sideY), rightOf = at(n.r + gap, sideY);
  const aboveH = Math.min(size.h, n.t - gap - pad);
  const cands = [side === "left" ? leftOf : rightOf, at(clampX(n.l), n.b + gap), { x: clampX(n.l), y: n.t - gap - aboveH, h: aboveH },
    ...(far ? [side === "left" ? rightOf : leftOf] : [])];
  const ok = (c: { x: number; y: number; h: number }) => c.x >= pad && c.x + W <= canvas.w - pad && c.h >= size.minH
    && !(c.x < n.r && c.x + W > n.l && c.y < n.b && c.y + c.h > n.t);
  const hit = cands.find(ok);
  if (hit) return { ...hit, fits: true, shift: 0 };
  // no room anywhere: say how far to pan the canvas left (+) or right (-) so the menu fits beside the +
  const shift = side === "left" ? n.l - gap - W - pad : n.r + gap + W + pad - canvas.w;
  return { x: clampX(cands[0].x), y: pad, h: Math.min(size.h, canvas.h - 2 * pad), fits: false, shift };
}
