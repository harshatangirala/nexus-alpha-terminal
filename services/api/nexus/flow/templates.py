"""Ready-made workflows for the template gallery. Each is a normal graph the user can open, change and save."""
from __future__ import annotations

from .catalog import defaults


class G:
    def __init__(self) -> None:
        self.nodes: list[dict] = []
        self.edges: list[dict] = []

    def n(self, nid: str, ntype: str, x: float, y: float, label: str | None = None, **params) -> str:
        p = defaults(ntype)
        p.update(params)
        d = {"id": nid, "type": ntype, "position": {"x": x, "y": y}, "params": p}
        if label:
            d["label"] = label
        self.nodes.append(d)
        return nid

    def e(self, s: str, t: str, sh: str = "out", th: str = "in") -> None:
        self.edges.append({"id": f"e{len(self.edges)}_{s}_{t}", "source": s, "sourceHandle": sh, "target": t, "targetHandle": th})

    def chain(self, *ids: str) -> None:
        for a, b in zip(ids, ids[1:]):
            self.e(a, b)

    def graph(self) -> dict:
        return {"nodes": self.nodes, "edges": self.edges}


X = 250   # column spacing


def momentum() -> dict:
    g = G()
    g.n("d", "src.daily", 0, 0, universe="fno")
    g.n("l", "prep.liquidity", X, 0, min_value_cr=10.0)
    g.n("r", "feat.returns", 2 * X, 0, windows="250", skip=20)
    g.n("s", "sig.rank", 3 * X, 0, field="ret_250_20", mode="top", n=20, rebalance=21, weighting="invvol")
    g.n("b", "bt.portfolio", 4 * X, 0)
    g.chain("d", "l", "r", "s", "b")
    return g.graph()


def lgbm() -> dict:
    g = G()
    g.n("d", "src.daily", 0, 80, universe="fno")
    g.n("l", "prep.liquidity", X, 80)
    g.n("r", "feat.returns", 2 * X, 0, windows="1,5,20,60,120")
    g.n("v", "feat.volatility", 3 * X, 0)
    g.n("t", "feat.technical", 4 * X, 0)
    g.n("vo", "feat.volume", 5 * X, 0)
    g.n("b", "feat.beta", 6 * X, 0)
    g.n("y", "label.forward", 7 * X, 0, horizon=5, target="topq", quantile=0.3)
    g.n("z", "prep.normalize", 8 * X, 0, method="rank")
    g.n("w", "split.walk", 9 * X, 0, folds=5, min_train=250)
    g.n("m", "ml.train", 10 * X, 0, algo="lightgbm")
    g.n("ec", "eval.classify", 11 * X, -120)
    g.n("ei", "eval.ic", 11 * X, 0)
    g.n("im", "eval.importance", 11 * X, 120)
    g.n("s", "sig.rank", 11 * X, 240, mode="top", n=15, rebalance=5)
    g.n("bt", "bt.portfolio", 12 * X, 240)
    g.n("pub", "out.publish", 12 * X, 380, name="lgbm_5d", horizon=5)
    g.chain("d", "l", "r", "v", "t", "vo", "b", "y", "z", "w", "m")
    g.e("m", "ec", "pred", "in")
    g.e("m", "ei", "pred", "in")
    g.e("m", "im", "model", "model")
    g.e("m", "s", "pred", "in")
    g.e("s", "bt")
    g.e("m", "pub", "pred", "in")
    return g.graph()


def lstm() -> dict:
    g = G()
    g.n("d", "src.daily", 0, 0, universe="nifty100")
    g.n("r", "feat.returns", X, 0, windows="1,5,20")
    g.n("v", "feat.volatility", 2 * X, 0, windows="20", range_est=False)
    g.n("t", "feat.technical", 3 * X, 0, indicators=["rsi", "macd", "bbp"])
    g.n("y", "label.forward", 4 * X, 0, horizon=5, target="topq")
    g.n("sp", "split.walk", 5 * X, 0, folds=3, min_train=300)
    g.n("i", "nn.input", 3 * X, 220, kind="sequence", window=20)
    g.n("ls", "nn.lstm", 4 * X, 220, units=48)
    g.n("dr", "nn.dropout", 5 * X, 220, p=0.2)
    g.n("de", "nn.dense", 6 * X, 220, units=32, activation="gelu")
    g.n("tr", "nn.train", 7 * X, 80, epochs=12, patience=3)
    g.n("ec", "eval.classify", 8 * X, 0)
    g.n("ei", "eval.ic", 8 * X, 140)
    g.chain("d", "r", "v", "t", "y", "sp")
    g.chain("i", "ls", "dr", "de")
    g.e("de", "tr", "out", "net")
    g.e("sp", "tr", "out", "data")
    g.e("tr", "ec", "pred", "in")
    g.e("tr", "ei", "pred", "in")
    return g.graph()


def transformer() -> dict:
    g = G()
    g.n("d", "src.daily", 0, 0, universe="nifty100")
    g.n("r", "feat.returns", X, 0, windows="1,5,20")
    g.n("v", "feat.volatility", 2 * X, 0, windows="20", range_est=False)
    g.n("y", "label.forward", 3 * X, 0, horizon=5, target="topq")
    g.n("sp", "split.time", 4 * X, 0)
    g.n("i", "nn.input", 2 * X, 220, kind="sequence", window=30)
    g.n("c", "nn.conv1d", 3 * X, 220, filters=32, kernel=5)
    g.n("tf", "nn.transformer", 4 * X, 220, d_model=32, heads=4, layers=2, ff=64)
    g.n("gp", "nn.globalpool", 5 * X, 220, mode="avg")
    g.n("tr", "nn.train", 6 * X, 80, epochs=10)
    g.n("ec", "eval.classify", 7 * X, 80)
    g.chain("d", "r", "v", "y", "sp")
    g.chain("i", "c", "tf", "gp")
    g.e("gp", "tr", "out", "net")
    g.e("sp", "tr", "out", "data")
    g.e("tr", "ec", "pred", "in")
    return g.graph()


def cnn_charts() -> dict:
    g = G()
    g.n("d", "src.daily", 0, 0, universe="nifty50")
    g.n("y", "label.forward", X, 0, horizon=5, target="up")
    g.n("im", "cv.charts", 2 * X, 160, window=20, size=64, stride=5, max_images=12000)
    g.n("em", "cv.embed", 3 * X, 80, backbone="resnet18", dims=16)
    g.n("sp", "split.walk", 4 * X, 80, folds=4, min_train=250)
    g.n("m", "ml.train", 5 * X, 80, algo="logistic", features="auto")
    g.n("ec", "eval.classify", 6 * X, 80)
    g.chain("d", "y")
    g.e("y", "im")
    g.e("im", "em", "images", "images")
    g.e("y", "em", "out", "in")
    g.chain("em", "sp", "m")
    g.e("m", "ec", "pred", "in")
    return g.graph()


def finbert() -> dict:
    g = G()
    g.n("n", "src.news", 0, 0, days=60)
    g.n("s", "nlp.sentiment", X, 0, model="ProsusAI/finbert")
    g.n("d", "src.daily", X, 180, universe="all", source="hist3y")
    g.n("es", "nlp.event_study", 2 * X, 80, group="sent_label")
    g.n("tb", "out.text_table", 2 * X, -100, sort="sent")
    g.chain("n", "s")
    g.e("s", "es", "out", "news")
    g.e("d", "es", "out", "in")
    g.e("s", "tb")
    return g.graph()


def options() -> dict:
    g = G()
    g.n("i", "src.index", 0, 60, names=["NIFTY 50", "INDIA VIX"], source="long")
    g.n("a", "bt.options", X, -60, label="Iron condor", strategy="iron_condor", dte=7, every=5)
    g.n("b", "bt.options", X, 80, label="Short strangle", strategy="short_strangle", dte=7, every=5)
    g.n("c", "bt.options", X, 220, label="Bull put spread", strategy="bull_put", dte=14, every=5)
    g.n("cmp", "eval.compare", 2 * X, 80)
    g.e("i", "a")
    g.e("i", "b")
    g.e("i", "c")
    g.e("a", "cmp", "report", "a")
    g.e("b", "cmp", "report", "b")
    g.e("c", "cmp", "report", "c")
    return g.graph()


def rsi_rules() -> dict:
    g = G()
    g.n("d", "src.daily", 0, 0, universe="fno")
    g.n("t", "feat.technical", X, 0, indicators=["rsi", "adx"], n=14)
    g.n("ma", "feat.trend", 2 * X, 0, windows="200", cross="")
    g.n("r", "sig.rules", 3 * X, 0, entry=[{"a": "rsi", "op": "<", "b": "30"}, {"a": "sma_200_dist", "op": ">", "b": "0"}],
        exit=[{"a": "rsi", "op": ">", "b": "55"}], max_hold=15, max_pos=10)
    g.n("bt", "bt.trades", 4 * X, 0, stop_atr=2.0, target_atr=3.0, max_hold=15, max_pos=10)
    g.n("bp", "bt.portfolio", 4 * X, 150)
    g.chain("d", "t", "ma", "r", "bt")
    g.e("r", "bp")
    return g.graph()


def automl() -> dict:
    g = G()
    g.n("d", "src.daily", 0, 0, universe="fno")
    g.n("r", "feat.returns", X, 0)
    g.n("v", "feat.volatility", 2 * X, 0)
    g.n("t", "feat.technical", 3 * X, 0)
    g.n("mk", "feat.market", 4 * X, 0)
    g.n("y", "label.barrier", 5 * X, 0, pt=2.0, sl=1.0, horizon=10)
    g.n("sp", "split.walk", 6 * X, 0, folds=4)
    g.n("a", "ml.automl", 7 * X, 0)
    g.n("ec", "eval.classify", 8 * X, -80)
    g.n("ei", "eval.ic", 8 * X, 60)
    g.chain("d", "r", "v", "t", "mk", "y", "sp", "a")
    g.e("a", "ec", "pred", "in")
    g.e("a", "ei", "pred", "in")
    return g.graph()


def screener() -> dict:
    g = G()
    g.n("s", "src.snapshot", 0, 0)
    g.n("t", "out.table", X, 0, mode="latest", fields="last,chg,rvol,rsi,vw,w52,gap", sort="rvol", rows=100)
    g.e("s", "t")
    return g.graph()


TEMPLATES = [
    {"id": "momentum", "name": "Momentum portfolio", "desc": "12-1 momentum on liquid F&O stocks, top 20, monthly rebalance, inverse-vol weights, Dhan charges.",
     "tags": ["backtest", "factor"], "minutes": 0.3, "build": momentum},
    {"id": "lgbm", "name": "LightGBM stock ranker (walk-forward)", "desc": "35 engineered features → 5-day top-30% target → LightGBM, 5 walk-forward folds → AUC, IC, importance → top-15 portfolio → publish.",
     "tags": ["ml", "backtest"], "minutes": 2, "build": lgbm},
    {"id": "lstm", "name": "LSTM sequence network", "desc": "Drag-and-drop network: 20-day sequence input → LSTM → dropout → dense; trained out-of-sample in PyTorch.",
     "tags": ["deep learning"], "minutes": 4, "build": lstm},
    {"id": "transformer", "name": "Conv + Transformer encoder", "desc": "Conv1D feature extractor feeding a 2-layer self-attention encoder on 30-day windows.",
     "tags": ["deep learning"], "minutes": 4, "build": transformer},
    {"id": "cnn", "name": "Chart images + pretrained ResNet-18", "desc": "Render 20-day OHLC chart images, extract ImageNet ResNet-18 features, PCA, logistic model, walk-forward.",
     "tags": ["vision", "pretrained"], "minutes": 5, "build": cnn_charts},
    {"id": "finbert", "name": "FinBERT news event study", "desc": "Score Dhan headlines with FinBERT, then measure abnormal returns around positive / negative news.",
     "tags": ["nlp", "pretrained"], "minutes": 3, "build": finbert},
    {"id": "options", "name": "Index options strategies", "desc": "Iron condor vs short strangle vs bull put spread on NIFTY since 2010, Black-Scholes on INDIA VIX.",
     "tags": ["options", "backtest"], "minutes": 0.5, "build": options},
    {"id": "rsi", "name": "RSI pullback rules with stops", "desc": "Buy RSI<30 in an uptrend (above SMA 200), exit RSI>55, 2-ATR stop, 3-ATR target, risk 0.5% per trade.",
     "tags": ["rules", "backtest"], "minutes": 0.3, "build": rsi_rules},
    {"id": "automl", "name": "AutoML on triple-barrier labels", "desc": "Features + market regime → 2:1 triple-barrier target → model zoo picks the best → out-of-sample report.",
     "tags": ["ml"], "minutes": 4, "build": automl},
    {"id": "screener", "name": "Live screener", "desc": "The live board right now, sorted by relative volume.", "tags": ["live"], "minutes": 0.05, "build": screener},
]


def templates() -> list[dict]:
    return [{k: v for k, v in t.items() if k != "build"} | {"graph": t["build"]()} for t in TEMPLATES]
