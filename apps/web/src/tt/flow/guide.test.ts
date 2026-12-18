import { describe, expect, it } from "vitest";
import type { NodeSpec, Port } from "./api";
import { analyse, coach, fieldRefs, insertionEdge, isResult, placeMenu, producerOf, suggestFeed, suggestNext, type LEdge, type LNode } from "./guide";

const P = (id: string, type: string, optional = false): Port => ({ id, type, label: id, optional });
const N = (type: string, cat: string, inputs: Port[], outputs: Port[]): NodeSpec =>
  ({ type, cat, label: type, desc: "", inputs, outputs, params: [], icon: "", requires: [], tags: "" });
// the real catalog's port signatures for the nodes used here
const SPEC: Record<string, NodeSpec> = Object.fromEntries([
  N("src.daily", "data", [], [P("out", "panel")]),
  N("src.news", "data", [], [P("out", "table")]),
  N("feat.technical", "feat", [P("in", "panel")], [P("out", "panel")]),
  N("label.forward", "label", [P("in", "panel")], [P("out", "panel")]),
  N("split.walk", "split", [P("in", "panel")], [P("out", "panel")]),
  N("ml.train", "ml", [P("in", "panel")], [P("model", "model"), P("pred", "panel")]),
  N("nn.input", "nn", [], [P("out", "nn")]),
  N("nn.train", "nn", [P("net", "nn"), P("data", "panel")], [P("model", "model"), P("pred", "panel")]),
  N("sig.rank", "sig", [P("in", "panel")], [P("out", "panel")]),
  N("sig.rules", "sig", [P("in", "panel")], [P("out", "panel")]),
  N("bt.portfolio", "bt", [P("in", "panel")], [P("report", "report")]),
  N("bt.trades", "bt", [P("in", "panel")], [P("report", "report")]),
  N("eval.classify", "eval", [P("in", "panel")], [P("report", "report")]),
  N("eval.importance", "eval", [P("model", "model")], [P("report", "report")]),
  N("eval.compare", "eval", [P("a", "report"), P("b", "report"), P("c", "report", true)], [P("report", "report")]),
  N("out.table", "out", [P("in", "panel")], []),
  N("nlp.sentiment", "nlp", [P("in", "table")], [P("out", "table")]),
].map((s) => [s.type, s]));

const chainIn = (spec: Record<string, NodeSpec>, ...types: string[]): { nodes: LNode[]; edges: LEdge[] } => {
  const nodes = types.map((t, i) => ({ id: `${t}#${i}`, type: t, x: i * 270, y: 0 }));
  const edges = nodes.slice(1).map((n, i) => ({ source: nodes[i].id, target: n.id, sourceHandle: spec[nodes[i].type].outputs.at(-1)!.id, targetHandle: spec[n.type].inputs[0].id }));
  return { nodes, edges };
};
const chain = (...types: string[]) => chainIn(SPEC, ...types);

describe("result nodes get no +", () => {
  it("report-only and output-less nodes are results", () => {
    expect(isResult(SPEC["bt.portfolio"])).toBe(true);
    expect(isResult(SPEC["out.table"])).toBe(true);
    expect(isResult(SPEC["eval.compare"])).toBe(true);
    expect(isResult(SPEC["ml.train"])).toBe(false);          // model + predictions: something must come after it
    expect(isResult(SPEC["feat.technical"])).toBe(false);
  });
});

describe("analyse", () => {
  it("a complete rule workflow: no loose ends, numbered left to right, ready to run", () => {
    const g = chain("src.daily", "feat.technical", "sig.rules", "bt.trades");
    const a = analyse(g.nodes, g.edges, SPEC);
    expect(a.ends).toEqual([]);
    expect(a.results).toEqual(["bt.trades#3"]);
    expect(a.order).toEqual(g.nodes.map((n) => n.id));
    expect(a.step["src.daily#0"]).toBe(1);
    expect(a.needs).toEqual([]);
    const tips = coach(a, g.nodes, SPEC);
    expect(tips[0].level).toBe("ready");
    expect(tips[0].action?.act).toEqual({ kind: "run" });
  });

  it("an unfinished chain shows a + at its end and the coach points at it", () => {
    const g = chain("src.daily", "feat.technical");
    const a = analyse(g.nodes, g.edges, SPEC);
    expect(a.ends).toEqual(["feat.technical#1"]);
    const tips = coach(a, g.nodes, SPEC);
    expect(tips[0].level).toBe("todo");
    expect(tips[0].action?.act).toEqual({ kind: "menu", node: "feat.technical#1", side: "out" });
  });

  it("a model without a target is flagged, and the target goes above the split", () => {
    const g = chain("src.daily", "feat.technical", "split.walk", "ml.train", "eval.classify");
    const a = analyse(g.nodes, g.edges, SPEC);
    const kinds = a.needs.map((n) => [n.node, n.kind, n.fix]);
    expect(kinds).toContainEqual(["ml.train#3", "label", "label.forward"]);
    expect(kinds).toContainEqual(["eval.classify#4", "label", "label.forward"]);
    expect(kinds.some(([n, kind]) => n === "eval.classify#4" && kind === "score")).toBe(false);   // ml.train provides the score
    const e = insertionEdge("ml.train#3", "in", g.nodes, g.edges, SPEC)!;
    expect([e.source, e.target]).toEqual(["feat.technical#1", "split.walk#2"]);
    // with the target in place nothing is flagged
    const ok = chain("src.daily", "feat.technical", "label.forward", "split.walk", "ml.train", "eval.classify");
    expect(analyse(ok.nodes, ok.edges, SPEC).needs).toEqual([]);
  });

  it("a backtest needs a signal; ranking on the score needs a model", () => {
    const g = chain("src.daily", "feat.technical", "bt.portfolio");
    const a = analyse(g.nodes, g.edges, SPEC);
    expect(a.needs).toEqual([{ node: "bt.portfolio#2", kind: "signal", port: "in", fix: "sig.rank" }]);
    const t = chain("src.daily", "bt.trades");
    expect(analyse(t.nodes, t.edges, SPEC).needs[0].fix).toBe("sig.rules");
    const r = chain("src.daily", "feat.technical", "sig.rank", "bt.portfolio");
    expect(analyse(r.nodes, r.edges, SPEC).needs.map((n) => n.kind)).toEqual(["score"]);
    r.nodes[2].params = { field: "rsi" };                    // ranking on a feature needs no model
    expect(analyse(r.nodes, r.edges, SPEC).needs).toEqual([]);
  });

  it("missing inputs come first and point at the left +", () => {
    const nodes: LNode[] = [{ id: "s", type: "src.daily", x: 0 }, { id: "t", type: "nn.train", x: 300 }, { id: "e", type: "eval.classify", x: 600 }];
    const edges: LEdge[] = [{ source: "s", target: "t", sourceHandle: "out", targetHandle: "data" }, { source: "t", target: "e", sourceHandle: "pred", targetHandle: "in" }];
    const a = analyse(nodes, edges, SPEC);
    expect(a.missing.t.map((p) => p.id)).toEqual(["net"]);
    const tips = coach(a, nodes, SPEC);
    expect(tips[0].action?.act).toEqual({ kind: "menu", node: "t", side: "in", port: "net" });
    expect(a.ends).toEqual([]);                                // the model output is optional; pred is used
  });

  it("loose ends beside a finished path are information, not blocking", () => {
    const g = chain("src.daily", "feat.technical", "sig.rules", "bt.trades");
    g.nodes.push({ id: "x", type: "label.forward", x: 270, y: 200 });
    g.edges.push({ source: "src.daily#0", target: "x", sourceHandle: "out", targetHandle: "in" });
    const a = analyse(g.nodes, g.edges, SPEC);
    expect(a.ends).toEqual(["x"]);
    const tips = coach(a, g.nodes, SPEC);
    expect(tips.map((t) => t.level)).toEqual(["ready", "info"]);
  });

  it("after a fresh run the coach offers the results", () => {
    const g = chain("src.daily", "feat.technical", "sig.rules", "bt.trades");
    const tips = coach(analyse(g.nodes, g.edges, SPEC), g.nodes, SPEC, { status: "done", ms: 5400, fresh: true, withViews: ["bt.trades#3"] });
    expect(tips[0].level).toBe("done");
    expect(tips[0].text).toContain("5.4 s");
    expect(tips[0].action?.act).toEqual({ kind: "results", node: "bt.trades#3" });
  });

  it("an empty canvas asks for a data source", () => {
    const tips = coach(analyse([], [], SPEC), [], SPEC);
    expect(tips[0].action?.act).toEqual({ kind: "start" });
  });

  it("stages tick off as the workflow grows", () => {
    const g = chain("src.daily", "feat.technical", "label.forward", "split.walk", "ml.train", "eval.classify");
    expect(analyse(g.nodes, g.edges, SPEC).stages).toEqual({ data: true, features: true, target: true, model: true, result: true });
    const d = chain("src.daily");
    expect(analyse(d.nodes, d.edges, SPEC).stages).toEqual({ data: true, features: false, target: false, model: false, result: false });
  });
});

describe("suggestions", () => {
  it("recommended next steps come first and always fit the port", () => {
    const s = suggestNext(SPEC, "ml.train", SPEC["ml.train"].outputs[1]);           // predictions
    expect(s[0]).toMatchObject({ type: "eval.classify", rec: true });
    expect(s.every((x) => SPEC[x.type].inputs.some((i) => i.type === "panel"))).toBe(true);
    const m = suggestNext(SPEC, "ml.train", SPEC["ml.train"].outputs[0]);           // model
    expect(m.map((x) => x.type)).toEqual(["eval.importance"]);
    const news = suggestNext(SPEC, "src.news", SPEC["src.news"].outputs[0]);
    expect(news[0].type).toBe("nlp.sentiment");
    expect(news.some((x) => x.type === "feat.technical")).toBe(false);              // a table never feeds a panel input
    expect(new Set(s.map((x) => x.type)).size).toBe(s.length);                      // no duplicates
  });

  it("feed suggestions for an empty input", () => {
    expect(suggestFeed(SPEC, "nn")[0]).toMatchObject({ type: "nn.input", rec: true });
    expect(suggestFeed(SPEC, "panel")[0].type).toBe("src.daily");
    expect(suggestFeed(SPEC, "images")).toEqual([]);                                // no producer in this small catalog
  });
});

describe("fields named in settings", () => {
  const RULES = N("sig.rules", "sig", [P("in", "panel")], [P("out", "panel")]);
  RULES.params = [{ id: "entry", type: "rules", label: "Entry", default: [{ a: "rsi", op: "<", b: "30" }, { a: "sma_200_dist", op: ">", b: "0" }] },
    { id: "exit", type: "rules", label: "Exit", default: [{ a: "rsi", op: ">", b: "55" }] }];
  const RANK = N("sig.rank", "sig", [P("in", "panel")], [P("out", "panel")]);
  RANK.params = [{ id: "field", type: "column", label: "Score field", default: "score" }];
  const S2 = { ...SPEC, "sig.rules": RULES, "sig.rank": RANK, "feat.trend": N("feat.trend", "feat", [P("in", "panel")], [P("out", "panel")]),
    "feat.returns": N("feat.returns", "feat", [P("in", "panel")], [P("out", "panel")]) };

  it("reads rule fields (not numbers) and column settings", () => {
    expect(fieldRefs(RULES, {})).toEqual(["rsi", "sma_200_dist"]);
    expect(fieldRefs(RANK, { field: "ret_250_20" })).toEqual(["ret_250_20"]);
    expect(producerOf("sma_200_dist")).toBe("feat.trend");
    expect(producerOf("ret_250_20")).toBe("feat.returns");
    expect(producerOf("close")).toBeNull();
  });

  it("the default rule needs Moving averages before it, and the coach offers to insert it", () => {
    const g = chainIn(S2, "src.daily", "feat.technical", "sig.rules", "bt.trades");
    const a = analyse(g.nodes, g.edges, S2);
    expect(a.needs).toEqual([{ node: "sig.rules#2", kind: "field", port: "in", fix: "feat.trend", field: "sma_200_dist" }]);
    const tip = coach(a, g.nodes, S2)[0];
    expect(tip.text).toContain("sma_200_dist");
    expect(tip.action?.act).toEqual({ kind: "insert", node: "sig.rules#2", port: "in", type: "feat.trend" });
    const ok = chainIn(S2, "src.daily", "feat.technical", "feat.trend", "sig.rules", "bt.trades");
    expect(analyse(ok.nodes, ok.edges, S2).needs).toEqual([]);
  });

  it("ranking on a momentum field needs the returns step; on the score it needs a model (one tip, not two)", () => {
    const g = chainIn(S2, "src.daily", "sig.rank", "bt.portfolio");
    g.nodes[1].params = { field: "ret_250_20" };
    expect(analyse(g.nodes, g.edges, S2).needs.map((n) => n.fix)).toEqual(["feat.returns"]);
    g.nodes[1].params = { field: "score" };
    expect(analyse(g.nodes, g.edges, S2).needs.map((n) => n.kind)).toEqual(["score"]);
  });

  it("a run error on a missing field becomes an insert, then a run-again once fixed", () => {
    const s3 = { ...S2, "sig.rules": { ...RULES, params: [] } };
    const g = chainIn(s3, "src.daily", "feat.technical", "sig.rules", "bt.trades");   // rules without defaults: no pre-run check fires
    const err = { "sig.rules#2": "the input has no field 'sma_200_dist' (available: close, rsi)" };
    let tip = coach(analyse(g.nodes, g.edges, s3), g.nodes, s3, { status: "error", ms: 900, fresh: true, withViews: [], errors: err })[0];
    expect(tip.action?.act).toEqual({ kind: "insert", node: "sig.rules#2", port: "in", type: "feat.trend" });
    const fixed = chainIn(s3, "src.daily", "feat.trend", "sig.rules", "bt.trades");
    tip = coach(analyse(fixed.nodes, fixed.edges, s3), fixed.nodes, s3, { status: "error", ms: 900, fresh: false, withViews: [], errors: err })[0];
    expect(tip.action?.act).toEqual({ kind: "run" });
    tip = coach(analyse(fixed.nodes, fixed.edges, s3), fixed.nodes, s3, { status: "error", ms: 900, fresh: false, withViews: [], errors: { "sig.rules#2": "add at least one entry rule" } })[0];
    expect(tip.action?.act).toEqual({ kind: "results", node: "sig.rules#2" });
  });
});

describe("menu placement", () => {
  const canvas = { w: 1200, h: 700 };
  const plus = (l: number, t: number) => ({ l, r: l + 24, t, b: t + 24 });
  const step = (l: number, t: number) => ({ l, r: l + 210, t, b: t + 80 });
  const overlaps = (m: { x: number; y: number; h: number }, s: { l: number; r: number; t: number; b: number }) =>
    m.x < s.r && m.x + 340 > s.l && m.y < s.b && m.y + m.h > s.t;

  it("opens beside the + when there is room", () => {
    const m = placeMenu(canvas, plus(330, 200), step(100, 180), "right");
    expect(m.x).toBe(364);
    expect(m.h).toBe(430);
  });

  it("near the right edge it opens below (or above) the step instead of on top of it", () => {
    const s = step(900, 100), m = placeMenu(canvas, plus(1130, 120), s, "right");
    expect(overlaps(m, s)).toBe(false);
    expect(m.y).toBe(190);                                   // below the step
    const s2 = step(900, 560), m2 = placeMenu(canvas, plus(1130, 580), s2, "right");
    expect(overlaps(m2, s2)).toBe(false);
    expect(m2.y + m2.h).toBeLessThanOrEqual(550);            // above the step
  });

  it("input-side menus open on the left, and stay inside the canvas", () => {
    const m = placeMenu(canvas, plus(600, 300), step(624, 280), "left");
    expect(m.x + 340).toBeLessThanOrEqual(600);
    const edge = placeMenu(canvas, plus(40, 300), step(64, 280), "left");
    expect(edge.x).toBeGreaterThanOrEqual(8);
    expect(overlaps(edge, step(64, 280))).toBe(false);
  });

  it("when no side has room it asks to pan the canvas by the shortfall", () => {
    const small = { w: 520, h: 300 };
    const m = placeMenu(small, plus(330, 120), step(100, 100), "right");
    expect(m.fits).toBe(false);
    expect(m.shift).toBe(354 + 10 + 340 + 8 - 520);         // step+plus right edge 354
    expect(placeMenu(canvas, plus(330, 200), step(100, 180), "right").fits).toBe(true);
    const short = { w: 900, h: 300 };                       // the far side has room, but beside the + comes first after a pan
    expect(placeMenu(short, plus(830, 120), step(600, 100), "right", undefined, false).fits).toBe(false);
    expect(placeMenu(short, plus(830, 120), step(600, 100), "right").x).toBe(600 - 340 - 10);
  });
});
