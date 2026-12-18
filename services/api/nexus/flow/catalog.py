"""Node catalog of the AI Workflow Studio: ports, parameters and help text for every node type.

The UI renders the palette, the connection rules and every parameter form from this file, and the worker validates a
graph against it, so adding a node = one entry here + one function registered with ``@op`` in an ``ops_*`` module.
"""
from __future__ import annotations

from typing import Any

CATEGORIES = [
    {"id": "data", "label": "Data sources", "color": "#60a5fa", "icon": "🗄"},
    {"id": "prep", "label": "Prepare", "color": "#22d3ee", "icon": "🧹"},
    {"id": "feat", "label": "Features", "color": "#a78bfa", "icon": "🧪"},
    {"id": "label", "label": "Targets", "color": "#f472b6", "icon": "🎯"},
    {"id": "split", "label": "Validation", "color": "#94a3b8", "icon": "✂"},
    {"id": "ml", "label": "Machine learning", "color": "#22c55e", "icon": "🌲"},
    {"id": "nn", "label": "Neural networks", "color": "#fb923c", "icon": "🧠"},
    {"id": "cv", "label": "Pretrained vision", "color": "#facc15", "icon": "👁"},
    {"id": "nlp", "label": "Pretrained language", "color": "#fbbf24", "icon": "💬"},
    {"id": "sig", "label": "Signals", "color": "#2dd4bf", "icon": "📶"},
    {"id": "bt", "label": "Backtest", "color": "#f43f5e", "icon": "⏱"},
    {"id": "eval", "label": "Evaluate", "color": "#c084fc", "icon": "📊"},
    {"id": "out", "label": "Output", "color": "#94a3b8", "icon": "📤"},
]

PORTS = {
    "panel": {"label": "Panel (dates × symbols)", "color": "#60a5fa"},
    "table": {"label": "Table", "color": "#fbbf24"},
    "model": {"label": "Trained model", "color": "#22c55e"},
    "nn": {"label": "Network layers", "color": "#fb923c"},
    "images": {"label": "Images", "color": "#facc15"},
    "report": {"label": "Report", "color": "#f43f5e"},
}

UNIVERSE_OPTS = [["nifty50", "NIFTY 50"], ["nifty100", "NIFTY 100"], ["nifty200", "NIFTY 200"], ["nifty500", "NIFTY 500"],
                 ["next50", "NIFTY Next 50"], ["midcap150", "Midcap 150"], ["smallcap250", "Smallcap 250"],
                 ["microcap250", "Microcap 250"], ["bank", "NIFTY Bank"], ["it", "NIFTY IT"], ["fno", "F&O stocks"],
                 ["all", "Everything in the source"], ["custom", "Custom list"]]
ALGOS = [["lightgbm", "LightGBM (gradient boosting)"], ["xgboost", "XGBoost"], ["hist_gbm", "Histogram GBM (scikit-learn)"],
         ["random_forest", "Random forest"], ["extra_trees", "Extra trees"], ["logistic", "Logistic regression (L2)"],
         ["ridge", "Ridge regression"], ["lasso", "Lasso"], ["elasticnet", "Elastic net"], ["knn", "k-nearest neighbours"],
         ["mlp", "MLP (scikit-learn)"], ["naive_bayes", "Gaussian naive Bayes"], ["linear_svm", "Linear SVM"]]
COST_OPTS = [["delivery", "Equity delivery (CNC)"], ["intraday", "Equity intraday (MIS)"], ["futures", "Futures"], ["none", "No costs"]]
ACT = [["relu", "ReLU"], ["gelu", "GELU"], ["tanh", "tanh"], ["sigmoid", "sigmoid"], ["silu", "SiLU"], ["leaky_relu", "Leaky ReLU"], ["none", "linear"]]


def P(id: str, type: str, default: Any, label: str, help: str = "", **kw) -> dict:
    d = {"id": id, "type": type, "default": default, "label": label, "help": help}
    d.update(kw)
    return d


def I(id: str, type: str, label: str, optional: bool = False) -> dict:  # noqa: E743
    return {"id": id, "type": type, "label": label, "optional": optional}


def N(type: str, cat: str, label: str, desc: str, inputs: list, outputs: list, params: list, icon: str = "",
      requires: list | None = None, tags: str = "") -> dict:
    return {"type": type, "cat": cat, "label": label, "desc": desc, "inputs": inputs, "outputs": outputs, "params": params,
            "icon": icon, "requires": requires or [], "tags": tags}


FEATS = P("features", "text", "auto", "Input features",
          "'auto' = every engineered field (not OHLCV, label or predictions). Or a comma-separated list of field names.")

NODES: list[dict] = [
    # ------------------------------------------------------------------ data
    N("src.daily", "data", "Daily prices", "Daily OHLCV for a stock universe, split/bonus adjusted, with NIFTY attached as the benchmark.",
      [], [I("out", "panel", "Panel")], [
          P("source", "select", "hist3y", "Source", "3 years: F&O universe, refreshed daily. Since 2010: ~925 stocks (long export).",
            options=[["hist3y", "Daily · 3 years (F&O)"], ["long", "Daily · since 2010 (925 stocks)"]]),
          P("universe", "select", "fno", "Universe", options=UNIVERSE_OPTS),
          P("custom", "symbols", "RELIANCE, HDFCBANK, INFY, TCS, ICICIBANK", "Symbols", "Comma-separated NSE symbols.", show={"universe": "custom"}),
          P("start", "date", "", "From", "Empty = everything available."),
          P("end", "date", "", "To", "Empty = latest session."),
          P("adjust", "select", "auto", "Corporate actions", options=[["auto", "Auto (Yahoo factors + split repair)"], ["heuristic", "Split/bonus repair only"], ["yahoo", "Yahoo total-return only"], ["none", "Raw (unadjusted)"]]),
          P("min_bars", "int", 120, "Min history (sessions)", "Drop symbols with fewer sessions than this.", min=1, max=5000),
      ], "📈", tags="ohlcv history equities stocks"),
    N("src.index", "data", "Index prices", "Daily OHLC of NSE/BSE indices (NIFTY 50, Bank, VIX, sectors...).",
      [], [I("out", "panel", "Panel")], [
          P("source", "select", "hist3y", "Source", options=[["hist3y", "Daily · 3 years (every F&O index)"], ["long", "Since 2010 (NIFTY 50, INDIA VIX)"]]),
          P("names", "multi", ["NIFTY 50", "INDIA VIX"], "Indices", "Pick one or more.", options="@indices"),
          P("start", "date", "", "From"), P("end", "date", "", "To"),
      ], "🏛", tags="nifty vix banknifty sector"),
    N("src.intraday", "data", "5-minute bars", "Intraday OHLCV (5-minute bars, ~60 days) for F&O stocks.",
      [], [I("out", "panel", "Panel")], [
          P("universe", "select", "nifty50", "Universe", options=UNIVERSE_OPTS),
          P("custom", "symbols", "RELIANCE, HDFCBANK", "Symbols", show={"universe": "custom"}),
          P("days", "int", 30, "Days", min=1, max=90),
      ], "⏲", tags="intraday minute"),
    N("src.news", "data", "News headlines", "Dhan news headlines with the provider's sentiment label, mapped to NSE symbols.",
      [], [I("out", "table", "Headlines")], [
          P("days", "int", 30, "Last N days", min=1, max=3650),
          P("categories", "multi", [], "Categories", "Empty = all.", options=[["COMPANIES", "Companies"], ["MARKETS", "Markets"], ["ECONOMY", "Economy"], ["RESULTS", "Results"], ["IPO", "IPO"], ["COMMODITIES", "Commodities"]]),
          P("sentiment", "select", "any", "Provider sentiment", options=[["any", "Any"], ["positive", "Positive"], ["negative", "Negative"], ["neutral", "Neutral"]]),
          P("mapped_only", "bool", True, "Only headlines about a listed stock"),
      ], "📰", tags="text nlp sentiment"),
    N("src.snapshot", "data", "Live board", "Current live values for every board stock (one row per stock): price, change, RVOL, RSI, VWAP distance, 52-week position...",
      [], [I("out", "panel", "Panel")], [], "📡", tags="live realtime screener"),

    # ------------------------------------------------------------------ prepare
    N("prep.liquidity", "prep", "Liquidity filter", "Point-in-time investable universe: masks a stock on days its trailing traded value or price is too low (no look-ahead).",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("min_value_cr", "float", 5.0, "Min median traded value (₹ cr/day)", min=0, max=10000, step=0.5),
          P("window", "int", 20, "Look-back (sessions)", min=5, max=250),
          P("min_price", "float", 20.0, "Min price (₹)", min=0, max=100000),
          P("top_n", "int", 0, "Keep only the N most liquid each day (0 = all)", min=0, max=2000),
      ], "💧"),
    N("prep.dates", "prep", "Date range", "Keep sessions between two dates.", [I("in", "panel", "Panel")], [I("out", "panel", "Panel")],
      [P("start", "date", "", "From"), P("end", "date", "", "To")], "📅"),
    N("prep.symbols", "prep", "Symbol filter", "Keep or drop symbols by list, sector, size bucket or F&O status.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("mode", "select", "keep", "Mode", options=[["keep", "Keep matching"], ["drop", "Drop matching"]]),
          P("symbols", "symbols", "", "Symbols", "Comma-separated (empty = ignore)."),
          P("sectors", "text", "", "Sectors", "Comma-separated industry names, e.g. 'Financial Services, Information Technology'."),
          P("buckets", "multi", [], "Size buckets", options=[["LARGE", "Large"], ["MID", "Mid"], ["SMALL", "Small"], ["MICRO", "Micro"], ["OTHER", "Other"]]),
          P("fno", "select", "any", "F&O", options=[["any", "Any"], ["yes", "F&O only"], ["no", "Non-F&O only"]]),
          P("sample", "int", 0, "Random sample of N symbols (0 = all)", min=0, max=2000),
          P("seed", "int", 7, "Seed", min=0, max=10**6),
      ], "🔎"),
    N("prep.missing", "prep", "Missing values", "Fill or drop missing values in features.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("method", "select", "ffill", "Method", options=[["ffill", "Forward fill (limit)"], ["cs_median", "Cross-sectional median"], ["zero", "Zero"], ["drop_syms", "Drop symbols with too many gaps"]]),
          P("limit", "int", 5, "Forward-fill limit (sessions)", min=1, max=250, show={"method": "ffill"}),
          P("max_missing", "float", 0.2, "Max missing share", min=0, max=1, step=0.05, show={"method": "drop_syms"}),
          FEATS,
      ], "🩹"),
    N("prep.winsorize", "prep", "Winsorize", "Clip extreme feature values at quantiles (per date or over the whole sample).",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("lower", "float", 0.01, "Lower quantile", min=0, max=0.5, step=0.005), P("upper", "float", 0.99, "Upper quantile", min=0.5, max=1, step=0.005),
          P("scope", "select", "cs", "Scope", options=[["cs", "Per date (cross-section)"], ["global", "Whole sample (uses future data!)"]]), FEATS,
      ], "✂"),
    N("prep.normalize", "prep", "Normalize", "Scale features: cross-sectional rank or z-score per date, or rolling time-series z-score (all point-in-time).",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("method", "select", "rank", "Method", options=[["rank", "Cross-sectional rank (0..1)"], ["zscore", "Cross-sectional z-score"], ["ts_zscore", "Rolling time-series z-score"], ["ts_minmax", "Rolling min-max"]]),
          P("window", "int", 250, "Rolling window", min=10, max=2000, show={"method": ["ts_zscore", "ts_minmax"]}),
          P("suffix", "text", "", "Suffix", "Empty = overwrite; e.g. '_z' keeps the originals."), FEATS,
      ], "⚖"),
    N("prep.resample", "prep", "Resample", "Daily bars -> weekly or monthly bars (OHLCV aggregated; run before feature nodes).",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [P("rule", "select", "W", "Frequency", options=[["W", "Weekly (Friday)"], ["M", "Monthly"]])], "🗓"),
    N("prep.math", "prep", "Formula field", "New field from one or two fields: a+b, a-b, a×b, a÷b, log, abs, lag, diff, pct change, rank, z-score, sign.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("name", "text", "my_feature", "New field name"),
          P("op", "select", "div", "Operation", options=[["add", "a + b"], ["sub", "a − b"], ["mul", "a × b"], ["div", "a ÷ b"], ["log", "log(a)"], ["abs", "|a|"], ["lag", "a lagged k"], ["diff", "a − a[t−k]"], ["pct", "a / a[t−k] − 1"], ["rank", "rank(a) per date"], ["zscore", "z-score(a) per date"], ["sign", "sign(a)"], ["mean", "rolling mean(a, k)"], ["std", "rolling std(a, k)"], ["max", "rolling max(a, k)"], ["min", "rolling min(a, k)"]]),
          P("a", "column", "close", "Field a"), P("b", "column", "", "Field b", show={"op": ["add", "sub", "mul", "div"]}),
          P("k", "int", 1, "k (sessions)", min=1, max=1000, show={"op": ["lag", "diff", "pct", "mean", "std", "max", "min"]}),
      ], "ƒ"),
    N("prep.select", "prep", "Select fields", "Keep or drop fields.", [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
        P("mode", "select", "drop", "Mode", options=[["keep", "Keep only"], ["drop", "Drop"]]), P("fields", "text", "", "Fields (comma-separated)")], "☰"),
    N("prep.merge", "prep", "Merge panels", "Combine the fields of two panels (aligned on dates and symbols).",
      [I("a", "panel", "Panel A"), I("b", "panel", "Panel B")], [I("out", "panel", "Panel")], [
          P("how", "select", "left", "Align on", options=[["left", "A's dates and symbols"], ["inner", "Common dates and symbols"]]),
          P("prefix", "text", "", "Prefix for B's fields", "Avoids name clashes, e.g. 'b_'."),
      ], "⧉"),

    # ------------------------------------------------------------------ features
    N("feat.returns", "feat", "Returns & momentum", "Past returns over several windows; 'skip' builds 12-1 style momentum that ignores the latest month.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("windows", "text", "1,5,20,60,120,250", "Windows (sessions)"), P("skip", "int", 0, "Skip most recent (sessions)", min=0, max=60),
          P("log", "bool", False, "Log returns"), P("excess", "bool", False, "Excess over NIFTY"),
      ], "↗", tags="momentum reversal"),
    N("feat.volatility", "feat", "Volatility", "Realised volatility, ATR %, Parkinson and Garman-Klass range estimators, downside vol.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("windows", "text", "20,60", "Windows"), P("atr", "int", 14, "ATR window (0 = off)", min=0, max=200),
          P("range_est", "bool", True, "Parkinson & Garman-Klass"), P("downside", "bool", True, "Downside volatility"),
      ], "〰"),
    N("feat.technical", "feat", "Technical indicators", "RSI, MACD, Bollinger %b, stochastic, Williams %R, CCI, ADX, MFI, OBV slope, Donchian position, 52-week distance.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("indicators", "multi", ["rsi", "macd", "bbp", "stoch", "adx", "w52"], "Indicators", options=[
              ["rsi", "RSI"], ["macd", "MACD histogram (÷ price)"], ["bbp", "Bollinger %b"], ["stoch", "Stochastic %K"], ["willr", "Williams %R"],
              ["cci", "CCI"], ["adx", "ADX"], ["mfi", "Money flow index"], ["obv", "OBV slope"], ["donchian", "Donchian position"], ["w52", "52-week high/low distance"], ["roc", "Rate of change"]]),
          P("n", "int", 14, "Main window (RSI/stoch/ADX/MFI/CCI)", min=2, max=200), P("bb", "int", 20, "Bollinger / Donchian window", min=5, max=250),
      ], "📐", tags="rsi macd bollinger"),
    N("feat.trend", "feat", "Moving averages", "Price distance to SMA/EMA and fast/slow crossover state.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("windows", "text", "20,50,200", "Windows"), P("kind", "select", "sma", "Type", options=[["sma", "Simple"], ["ema", "Exponential"]]),
          P("cross", "text", "50,200", "Crossover pair (fast,slow; empty = none)"),
      ], "〽"),
    N("feat.volume", "feat", "Volume & liquidity", "Relative volume, traded value, Amihud illiquidity, volume z-score, up-volume share.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [P("window", "int", 20, "Window", min=5, max=250)], "📦"),
    N("feat.beta", "feat", "Beta & idiosyncratic risk", "Rolling beta, correlation and residual volatility versus NIFTY.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [P("window", "int", 120, "Window", min=20, max=750)], "β"),
    N("feat.market", "feat", "Market regime", "Market-wide state broadcast to every stock: NIFTY trend and volatility, breadth, dispersion, INDIA VIX.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [P("window", "int", 50, "Breadth MA window", min=10, max=250)], "🌐"),
    N("feat.relative", "feat", "Relative strength", "Return relative to the cross-section or to the stock's sector (sector-neutral momentum).",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("window", "int", 60, "Window", min=1, max=500), P("vs", "select", "sector", "Relative to", options=[["sector", "Sector average"], ["market", "Cross-section average"]])], "🏁"),
    N("feat.calendar", "feat", "Calendar", "Day of week, month, turn-of-month and month-end distance.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [], "🗓"),
    N("feat.lags", "feat", "Lags", "Lagged copies of fields (e.g. yesterday's RSI).", [I("in", "panel", "Panel")], [I("out", "panel", "Panel")],
      [P("fields", "text", "", "Fields (comma-separated)"), P("lags", "text", "1,2,5", "Lags")], "⏪"),

    # ------------------------------------------------------------------ targets
    N("label.forward", "label", "Forward return target", "What the model predicts: the return over the next h sessions (also writes fwd_ret for IC and backtests).",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("horizon", "int", 5, "Horizon h (sessions)", min=1, max=250),
          P("target", "select", "topq", "Target", options=[["topq", "Top quantile vs rest (cross-section)"], ["up", "Up vs down (beats a hurdle)"], ["excess_up", "Beats NIFTY"], ["return", "Return (regression)"], ["excess", "Excess return over NIFTY (regression)"]]),
          P("quantile", "float", 0.3, "Top share", min=0.05, max=0.5, step=0.05, show={"target": "topq"}),
          P("hurdle_bps", "float", 0, "Hurdle (bps)", min=-500, max=500, show={"target": "up"}),
          P("entry", "select", "close", "Entry price", options=[["close", "Close of the signal day"], ["next_open", "Next day's open"]]),
      ], "🎯"),
    N("label.barrier", "label", "Triple-barrier target", "López de Prado triple barrier: take-profit and stop at multiples of volatility, or a time limit. Stop wins a same-day tie.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("pt", "float", 2.0, "Take-profit (× daily vol × √h)", min=0.1, max=20, step=0.1), P("sl", "float", 1.0, "Stop (× daily vol × √h)", min=0.1, max=20, step=0.1),
          P("horizon", "int", 10, "Time limit (sessions)", min=1, max=250), P("vol_window", "int", 20, "Vol window", min=5, max=250),
          P("timeout", "select", "sign", "Time exit label", options=[["sign", "sign of return (de Prado)"], ["zero", "0 (only take-profit counts)"], ["drop", "unlabelled"]]),
      ], "🚧"),

    # ------------------------------------------------------------------ validation
    N("split.time", "split", "Train / test split", "Chronological split with an embargo gap (no shuffling: the future never trains the past).",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("train_frac", "float", 0.7, "Train share", min=0.1, max=0.95, step=0.05), P("cutoff", "date", "", "Or a cutoff date", "Overrides the share."),
          P("embargo", "int", -1, "Embargo (sessions, −1 = label horizon)", min=-1, max=250),
      ], "✂"),
    N("split.walk", "split", "Walk-forward folds", "Expanding or rolling walk-forward: train on the past, test on the next block, repeat. Every prediction is out-of-sample.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("folds", "int", 5, "Test folds", min=2, max=40), P("min_train", "int", 250, "Min training sessions", min=20, max=5000),
          P("window", "select", "expanding", "Training window", options=[["expanding", "Expanding"], ["rolling", "Rolling"]]),
          P("rolling_len", "int", 750, "Rolling length", min=50, max=5000, show={"window": "rolling"}),
          P("embargo", "int", -1, "Embargo (sessions, −1 = label horizon)", min=-1, max=250),
      ], "🔁"),

    # ------------------------------------------------------------------ machine learning
    N("ml.train", "ml", "Train model", "Fit a classifier or regressor on the features, out-of-sample on every split/fold. Writes score (OOS) and score_live (refit on all labels, for today's rows).",
      [I("in", "panel", "Panel")], [I("model", "model", "Model"), I("pred", "panel", "Predictions")], [
          P("algo", "select", "lightgbm", "Algorithm", options=ALGOS),
          P("task", "select", "auto", "Task", options=[["auto", "Auto from the target"], ["classification", "Classification"], ["regression", "Regression"]]),
          FEATS,
          P("n_estimators", "int", 300, "Trees / iterations", min=10, max=5000, show={"algo": ["lightgbm", "xgboost", "hist_gbm", "random_forest", "extra_trees"]}),
          P("learning_rate", "float", 0.05, "Learning rate", min=0.001, max=1, step=0.005, show={"algo": ["lightgbm", "xgboost", "hist_gbm", "mlp"]}),
          P("max_depth", "int", 6, "Max depth (0 = none)", min=0, max=64, show={"algo": ["lightgbm", "xgboost", "hist_gbm", "random_forest", "extra_trees"]}),
          P("num_leaves", "int", 31, "Leaves", min=4, max=1024, show={"algo": "lightgbm"}),
          P("min_child", "int", 200, "Min samples per leaf", min=1, max=100000, show={"algo": ["lightgbm", "xgboost", "hist_gbm", "random_forest", "extra_trees"]}),
          P("subsample", "float", 0.8, "Row subsample", min=0.1, max=1, step=0.05, show={"algo": ["lightgbm", "xgboost"]}),
          P("colsample", "float", 0.8, "Feature subsample", min=0.1, max=1, step=0.05, show={"algo": ["lightgbm", "xgboost"]}),
          P("alpha", "float", 1.0, "Regularisation (C or α)", min=0.0001, max=1000, step=0.1, show={"algo": ["logistic", "ridge", "lasso", "elasticnet", "linear_svm"]}),
          P("k", "int", 50, "Neighbours", min=1, max=1000, show={"algo": "knn"}),
          P("hidden", "text", "64,32", "Hidden layers", show={"algo": "mlp"}),
          P("early_stop", "bool", True, "Early stopping (last 15% of each training window)", show={"algo": ["lightgbm", "xgboost", "hist_gbm", "mlp"]}),
          P("max_rows", "int", 400000, "Max training rows (random subsample)", min=1000, max=10**7),
          P("refit_live", "bool", True, "Refit on all labels and score the latest rows"),
          P("seed", "int", 42, "Seed", min=0, max=10**6),
      ], "🌲", requires=["sklearn"], tags="classifier regression gbm"),
    N("ml.automl", "ml", "AutoML model zoo", "Try several algorithms on the training window, rank them on an inner validation block and keep the best.",
      [I("in", "panel", "Panel")], [I("model", "model", "Best model"), I("pred", "panel", "Predictions")], [
          P("algos", "multi", ["logistic", "lightgbm", "random_forest", "extra_trees", "hist_gbm"], "Candidates", options=ALGOS),
          P("metric", "select", "auto", "Rank by", options=[["auto", "Within-date AUC (classification) / IC (regression)"], ["auc_wd", "Within-date AUC"], ["auc", "Pooled AUC"], ["ic", "Rank IC"]]),
          FEATS, P("max_rows", "int", 200000, "Max training rows", min=1000, max=10**7), P("seed", "int", 42, "Seed", min=0, max=10**6),
      ], "🏆", requires=["sklearn"]),
    N("ml.ensemble", "ml", "Ensemble", "Average the cross-sectional ranks of up to three prediction panels.",
      [I("a", "panel", "Predictions A"), I("b", "panel", "Predictions B"), I("c", "panel", "Predictions C", optional=True)], [I("pred", "panel", "Predictions")], [
          P("weights", "text", "1,1,1", "Weights")], "🧩"),

    # ------------------------------------------------------------------ neural networks (layer builder)
    N("nn.input", "nn", "Input layer", "Start of a network. Tabular = one row of features; sequence = the last W sessions of each feature (for Conv1D / LSTM / GRU / Transformer).",
      [], [I("out", "nn", "Layers")], [
          P("kind", "select", "sequence", "Input", options=[["tabular", "Tabular (features)"], ["sequence", "Sequence (window × features)"]]),
          P("window", "int", 20, "Window W (sessions)", min=2, max=250, show={"kind": "sequence"}),
      ], "⊙"),
    N("nn.dense", "nn", "Dense", "Fully connected layer (applied per time step on a sequence).", [I("in", "nn", "Layers")], [I("out", "nn", "Layers")],
      [P("units", "int", 64, "Units", min=1, max=4096), P("activation", "select", "relu", "Activation", options=ACT)], "▦"),
    N("nn.conv1d", "nn", "Conv1D", "1-D convolution over time.", [I("in", "nn", "Layers")], [I("out", "nn", "Layers")], [
        P("filters", "int", 32, "Filters", min=1, max=1024), P("kernel", "int", 3, "Kernel", min=1, max=64), P("stride", "int", 1, "Stride", min=1, max=16),
        P("activation", "select", "relu", "Activation", options=ACT)], "⫴"),
    N("nn.pool", "nn", "Pool 1D", "Max or average pooling over time.", [I("in", "nn", "Layers")], [I("out", "nn", "Layers")], [
        P("mode", "select", "max", "Mode", options=[["max", "Max"], ["avg", "Average"]]), P("size", "int", 2, "Size", min=2, max=32)], "⇊"),
    N("nn.lstm", "nn", "LSTM", "Long short-term memory recurrent layer.", [I("in", "nn", "Layers")], [I("out", "nn", "Layers")], [
        P("units", "int", 64, "Units", min=1, max=2048), P("layers", "int", 1, "Stacked layers", min=1, max=8), P("bidirectional", "bool", False, "Bidirectional"),
        P("return_sequences", "bool", False, "Return the whole sequence"), P("dropout", "float", 0.0, "Dropout between layers", min=0, max=0.9, step=0.05)], "↻"),
    N("nn.gru", "nn", "GRU", "Gated recurrent unit layer.", [I("in", "nn", "Layers")], [I("out", "nn", "Layers")], [
        P("units", "int", 64, "Units", min=1, max=2048), P("layers", "int", 1, "Stacked layers", min=1, max=8), P("bidirectional", "bool", False, "Bidirectional"),
        P("return_sequences", "bool", False, "Return the whole sequence")], "↺"),
    N("nn.transformer", "nn", "Transformer encoder", "Self-attention encoder with learned positional embeddings.", [I("in", "nn", "Layers")], [I("out", "nn", "Layers")], [
        P("d_model", "int", 64, "Model width", min=8, max=1024), P("heads", "int", 4, "Heads", min=1, max=16), P("layers", "int", 2, "Layers", min=1, max=12),
        P("ff", "int", 128, "Feed-forward width", min=8, max=4096), P("dropout", "float", 0.1, "Dropout", min=0, max=0.9, step=0.05)], "✶"),
    N("nn.dropout", "nn", "Dropout", "Randomly zero activations while training.", [I("in", "nn", "Layers")], [I("out", "nn", "Layers")],
      [P("p", "float", 0.2, "Rate", min=0, max=0.95, step=0.05)], "⋯"),
    N("nn.norm", "nn", "Normalization", "Batch or layer normalization.", [I("in", "nn", "Layers")], [I("out", "nn", "Layers")],
      [P("kind", "select", "layer", "Type", options=[["layer", "LayerNorm"], ["batch", "BatchNorm"]])], "≡"),
    N("nn.globalpool", "nn", "Global pool", "Collapse the time axis: last step, mean or max.", [I("in", "nn", "Layers")], [I("out", "nn", "Layers")],
      [P("mode", "select", "last", "Mode", options=[["last", "Last time step"], ["avg", "Average"], ["max", "Max"]])], "⊓"),
    N("nn.flatten", "nn", "Flatten", "Time × channels -> one vector.", [I("in", "nn", "Layers")], [I("out", "nn", "Layers")], [], "▭"),
    N("nn.train", "nn", "Train network", "Train the layer stack (PyTorch) on the panel's features and target, out-of-sample per split/fold. A head for the task is added automatically.",
      [I("net", "nn", "Layers"), I("data", "panel", "Data")], [I("model", "model", "Model"), I("pred", "panel", "Predictions")], [
          FEATS,
          P("epochs", "int", 15, "Epochs", min=1, max=500), P("batch", "int", 512, "Batch size", min=16, max=65536),
          P("lr", "float", 0.001, "Learning rate", min=0.00001, max=1, step=0.0001),
          P("optimizer", "select", "adamw", "Optimizer", options=[["adamw", "AdamW"], ["adam", "Adam"], ["sgd", "SGD + momentum"], ["rmsprop", "RMSprop"]]),
          P("weight_decay", "float", 0.0001, "Weight decay", min=0, max=1, step=0.0001),
          P("patience", "int", 3, "Early-stop patience (0 = off)", min=0, max=100),
          P("scheduler", "select", "cosine", "LR schedule", options=[["none", "Constant"], ["cosine", "Cosine"], ["plateau", "Reduce on plateau"]]),
          P("max_rows", "int", 150000, "Max training samples", min=1000, max=5 * 10**6),
          P("device", "select", "auto", "Device", options=[["auto", "Auto (GPU if available)"], ["cpu", "CPU"], ["cuda", "CUDA GPU"]]),
          P("refit_live", "bool", True, "Score the latest rows with the last model"),
          P("seed", "int", 42, "Seed", min=0, max=10**6),
      ], "🔥", requires=["torch"], tags="deep learning pytorch"),

    # ------------------------------------------------------------------ pretrained vision
    N("cv.charts", "cv", "Chart images", "Render each (date, stock) as a price-chart image of the last W sessions (OHLC bars or candles, volume pane) for vision models.",
      [I("in", "panel", "Panel")], [I("images", "images", "Images")], [
          P("window", "int", 20, "Window (sessions)", min=5, max=120), P("size", "int", 64, "Image size (px)", min=32, max=224, step=16),
          P("style", "select", "ohlc", "Style", options=[["ohlc", "OHLC bars"], ["candle", "Candlesticks"], ["line", "Line + MA"]]),
          P("volume", "bool", True, "Volume pane"), P("stride", "int", 5, "Every k-th session", min=1, max=60),
          P("max_images", "int", 30000, "Max images", min=100, max=500000), P("seed", "int", 7, "Seed", min=0, max=10**6),
      ], "🖼"),
    N("cv.embed", "cv", "Pretrained CNN features", "Feed chart images through an ImageNet-pretrained backbone (frozen) and add its embeddings as features (PCA-reduced).",
      [I("images", "images", "Images"), I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("backbone", "select", "resnet18", "Backbone", options=[["resnet18", "ResNet-18"], ["resnet34", "ResNet-34"], ["resnet50", "ResNet-50"], ["efficientnet_b0", "EfficientNet-B0"], ["mobilenet_v3_small", "MobileNetV3-S"], ["convnext_tiny", "ConvNeXt-Tiny"], ["densenet121", "DenseNet-121"], ["vit_b_16", "ViT-B/16"]]),
          P("dims", "int", 16, "PCA dimensions", min=2, max=256), P("batch", "int", 128, "Batch", min=8, max=2048),
          P("device", "select", "auto", "Device", options=[["auto", "Auto"], ["cpu", "CPU"], ["cuda", "CUDA GPU"]]),
      ], "🧬", requires=["torch", "torchvision"]),
    N("cv.finetune", "cv", "Fine-tune pretrained CNN", "Fine-tune an ImageNet backbone on the chart images to predict the target (last block + head trained), out-of-sample per split.",
      [I("images", "images", "Images"), I("in", "panel", "Panel")], [I("model", "model", "Model"), I("pred", "panel", "Predictions")], [
          P("backbone", "select", "resnet18", "Backbone", options=[["resnet18", "ResNet-18"], ["resnet34", "ResNet-34"], ["efficientnet_b0", "EfficientNet-B0"], ["mobilenet_v3_small", "MobileNetV3-S"], ["convnext_tiny", "ConvNeXt-Tiny"]]),
          P("train_last", "select", "last_block", "Trainable", options=[["head", "Head only"], ["last_block", "Last block + head"], ["all", "Everything"]]),
          P("epochs", "int", 3, "Epochs", min=1, max=100), P("batch", "int", 128, "Batch", min=8, max=2048), P("lr", "float", 0.0003, "Learning rate", min=0.000001, max=0.1, step=0.0001),
          P("device", "select", "auto", "Device", options=[["auto", "Auto"], ["cpu", "CPU"], ["cuda", "CUDA GPU"]]), P("seed", "int", 42, "Seed", min=0, max=10**6),
      ], "🎛", requires=["torch", "torchvision"]),

    # ------------------------------------------------------------------ pretrained language
    N("nlp.sentiment", "nlp", "Sentiment model", "Score each headline with a pretrained financial sentiment model (FinBERT and others), or a no-download lexicon.",
      [I("in", "table", "Headlines")], [I("out", "table", "Scored")], [
          P("model", "select", "ProsusAI/finbert", "Model", options=[["ProsusAI/finbert", "FinBERT (ProsusAI)"], ["yiyanghkust/finbert-tone", "FinBERT-tone"],
                                                                   ["mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis", "DistilRoBERTa financial news"],
                                                                   ["lexicon", "Finance lexicon (no download)"], ["provider", "Provider label (Dhan)"]]),
          P("text", "select", "title", "Text", options=[["title", "Headline"], ["title_summary", "Headline + summary"]]),
          P("batch", "int", 32, "Batch", min=1, max=512),
      ], "😊", requires=["transformers"], tags="finbert nlp"),
    N("nlp.zeroshot", "nlp", "Event classifier (zero-shot)", "Tag each headline with an event type using a pretrained NLI model; labels are editable.",
      [I("in", "table", "Headlines")], [I("out", "table", "Tagged")], [
          P("model", "select", "typeform/distilbert-base-uncased-mnli", "Model", options=[["typeform/distilbert-base-uncased-mnli", "DistilBERT-MNLI (small)"], ["facebook/bart-large-mnli", "BART-large-MNLI (1.6 GB)"]]),
          P("labels", "text", "order win, earnings results, merger or acquisition, management change, rating change, regulatory action, fund raising, dividend or buyback, plant or capacity, legal dispute",
            "Event labels (comma-separated)"),
          P("max_rows", "int", 1500, "Max headlines", min=10, max=100000),
      ], "🏷", requires=["transformers"]),
    N("nlp.embed", "nlp", "Text embeddings", "Sentence embeddings from a pretrained encoder (MiniLM) reduced with PCA; adds emb_* columns.",
      [I("in", "table", "Headlines")], [I("out", "table", "Embedded")], [
          P("model", "select", "sentence-transformers/all-MiniLM-L6-v2", "Model", options=[["sentence-transformers/all-MiniLM-L6-v2", "all-MiniLM-L6-v2"], ["sentence-transformers/all-mpnet-base-v2", "all-mpnet-base-v2"]]),
          P("dims", "int", 8, "PCA dimensions", min=2, max=128)], "🔡", requires=["transformers"]),
    N("nlp.to_panel", "nlp", "News -> features", "Aggregate scored headlines into per-stock daily features (count, mean sentiment, decayed sentiment). After-hours news counts for the next session.",
      [I("news", "table", "Scored headlines"), I("in", "panel", "Panel")], [I("out", "panel", "Panel")], [
          P("score", "text", "sent", "Score column", "sent (from Sentiment model) or any numeric column."), P("halflife", "float", 3.0, "Decay half-life (sessions)", min=0.5, max=60, step=0.5)], "🔗"),
    N("nlp.event_study", "nlp", "News event study", "Average abnormal return (vs NIFTY) from 5 sessions before to 10 after each headline, by sentiment.",
      [I("news", "table", "Scored headlines"), I("in", "panel", "Prices")], [I("report", "report", "Report")], [
          P("group", "text", "sentiment", "Group by column"), P("pre", "int", 5, "Sessions before", min=0, max=60), P("post", "int", 10, "Sessions after", min=1, max=120)], "🔬"),

    # ------------------------------------------------------------------ signals
    N("sig.rank", "sig", "Rank -> portfolio", "Turn a score into portfolio weights: top-N long, long-short quantiles or a threshold; equal, score or inverse-vol weights; rebalance every k sessions.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Weights")], [
          P("field", "column", "score", "Score field"),
          P("mode", "select", "top", "Construction", options=[["top", "Long top N"], ["topq", "Long top quantile"], ["ls", "Long-short quantiles"], ["bottom", "Long bottom N (contrarian)"], ["threshold", "Long above threshold"]]),
          P("n", "int", 20, "N", min=1, max=1000, show={"mode": ["top", "bottom"]}), P("q", "float", 0.1, "Quantile", min=0.01, max=0.5, step=0.01, show={"mode": ["topq", "ls"]}),
          P("threshold", "float", 0.55, "Threshold", show={"mode": "threshold"}),
          P("weighting", "select", "equal", "Weights", options=[["equal", "Equal"], ["score", "Score-proportional"], ["invvol", "Inverse volatility"]]),
          P("rebalance", "int", 5, "Rebalance every (sessions)", min=1, max=250), P("max_weight", "float", 0.1, "Max weight", min=0.01, max=1, step=0.01),
          P("gross", "float", 1.0, "Gross exposure", min=0.1, max=3, step=0.1),
      ], "🏅"),
    N("sig.rules", "sig", "Rule builder", "Entry/exit rules on any fields (e.g. RSI < 30 and close above SMA 200). Equal weight across active positions.",
      [I("in", "panel", "Panel")], [I("out", "panel", "Weights")], [
          P("entry", "rules", [{"a": "rsi", "op": "<", "b": "30"}, {"a": "sma_200_dist", "op": ">", "b": "0"}], "Entry when ALL"),
          P("exit", "rules", [{"a": "rsi", "op": ">", "b": "55"}], "Exit when ANY"),
          P("side", "select", "long", "Side", options=[["long", "Long"], ["short", "Short"]]), P("max_hold", "int", 20, "Max holding (sessions, 0 = none)", min=0, max=500),
          P("max_pos", "int", 20, "Max positions", min=1, max=500),
      ], "⚙"),
    N("sig.combine", "sig", "Combine signals", "Blend two weight panels (average, AND, OR).", [I("a", "panel", "Weights A"), I("b", "panel", "Weights B")], [I("out", "panel", "Weights")], [
        P("how", "select", "avg", "How", options=[["avg", "Average"], ["and", "Both agree (AND)"], ["or", "Either (OR)"]])], "➕"),

    # ------------------------------------------------------------------ backtests
    N("bt.portfolio", "bt", "Portfolio backtest", "Daily portfolio simulation of the weights: trades at the next open or close, Dhan charges + slippage, NIFTY benchmark, full statistics.",
      [I("in", "panel", "Weights")], [I("report", "report", "Report")], [
          P("capital", "float", 5000000, "Capital (₹)", min=10000, max=10**10, step=100000), P("costs", "select", "delivery", "Charges", options=COST_OPTS),
          P("slippage_bps", "float", 5, "Slippage (bps per side)", min=0, max=500), P("execution", "select", "next_open", "Execution", options=[["next_open", "Next open"], ["next_close", "Next close"]]),
          P("allow_short", "bool", False, "Allow shorts (futures only in reality)"),
      ], "⏱"),
    N("bt.trades", "bt", "Trade backtest (stops & targets)", "Trade-by-trade simulation of entries: ATR stop, target, time exit, risk-based sizing and Dhan charges.",
      [I("in", "panel", "Weights / entries")], [I("report", "report", "Report")], [
          P("capital", "float", 5000000, "Capital (₹)", min=10000, max=10**10, step=100000), P("risk_pct", "float", 0.5, "Risk per trade (% of capital)", min=0.05, max=10, step=0.05),
          P("stop_atr", "float", 2.0, "Stop (× ATR)", min=0.2, max=20, step=0.1), P("target_atr", "float", 3.0, "Target (× ATR, 0 = none)", min=0, max=50, step=0.1),
          P("max_hold", "int", 10, "Max holding (sessions)", min=1, max=500), P("max_pos", "int", 10, "Max open positions", min=1, max=500),
          P("costs", "select", "delivery", "Charges", options=COST_OPTS), P("slippage_bps", "float", 5, "Slippage (bps per side)", min=0, max=500),
      ], "🎟"),
    N("bt.options", "bt", "Options strategy backtest", "Index option strategies priced with Black-Scholes on INDIA VIX (model prices: no smile, no real bid-ask), entered on a schedule and held to expiry or exit rules.",
      [I("in", "panel", "Index panel (NIFTY 50 + INDIA VIX)")], [I("report", "report", "Report")], [
          P("strategy", "select", "iron_condor", "Strategy", options=[["short_straddle", "Short straddle"], ["short_strangle", "Short strangle"], ["iron_condor", "Iron condor"], ["iron_fly", "Iron butterfly"], ["long_straddle", "Long straddle"], ["bull_put", "Bull put spread"], ["bear_call", "Bear call spread"], ["covered_call", "Covered call (on the index)"], ["protective_put", "Protective put"]]),
          P("dte", "int", 7, "Days to expiry at entry", min=1, max=90), P("every", "int", 5, "Enter every (sessions)", min=1, max=60),
          P("otm", "float", 1.0, "Short strike distance (× expected move)", min=0, max=5, step=0.1), P("wing", "float", 1.0, "Wing width (× expected move)", min=0.1, max=5, step=0.1),
          P("take_profit", "float", 50, "Take profit (% of max profit, 0 = hold)", min=0, max=100), P("stop", "float", 200, "Stop (% of credit, 0 = none)", min=0, max=1000),
          P("lots", "int", 1, "Lots", min=1, max=100), P("lot_size", "int", 75, "Lot size", min=1, max=10000), P("iv_mult", "float", 1.0, "IV = VIX ×", min=0.3, max=3, step=0.05),
          P("cost_per_leg", "float", 40, "Charges + slippage per leg per lot (₹)", min=0, max=10000),
      ], "🧮"),

    # ------------------------------------------------------------------ evaluation
    N("eval.classify", "eval", "Classification report", "AUC (pooled and within-date), accuracy, log-loss, Brier, calibration, ROC and per-fold/per-year AUC on out-of-sample rows.",
      [I("in", "panel", "Predictions")], [I("report", "report", "Report")], [P("field", "column", "score", "Score field")], "🎚"),
    N("eval.ic", "eval", "Information coefficient", "Daily rank IC of the score against forward returns, IC t-stat on non-overlapping periods, decile returns and long-short spread.",
      [I("in", "panel", "Predictions")], [I("report", "report", "Report")], [
          P("field", "column", "score", "Score field"), P("ret", "column", "fwd_ret", "Forward return field"), P("buckets", "int", 10, "Buckets", min=3, max=20)], "📈"),
    N("eval.importance", "eval", "Feature importance", "Which inputs the model relies on: gain (trees), |coefficient| (linear) or permutation importance.",
      [I("model", "model", "Model")], [I("report", "report", "Report")], [P("top", "int", 25, "Show top", min=3, max=200)], "🔑"),
    N("eval.compare", "eval", "Compare", "Side-by-side metrics and equity curves of up to four reports.",
      [I("a", "report", "Report A"), I("b", "report", "Report B"), I("c", "report", "Report C", optional=True), I("d", "report", "Report D", optional=True)],
      [I("report", "report", "Report")], [], "⚖"),
    N("eval.stats", "eval", "Field statistics", "Distribution, missing share and correlation of fields.", [I("in", "panel", "Panel")], [I("report", "report", "Report")],
      [FEATS, P("corr", "bool", True, "Correlation matrix")], "Σ"),

    # ------------------------------------------------------------------ outputs
    N("out.table", "out", "Table view", "Show the latest cross-section (or one symbol's history) as a sortable table.",
      [I("in", "panel", "Panel")], [], [
          P("mode", "select", "latest", "Show", options=[["latest", "Latest date, every symbol"], ["symbol", "One symbol's history"]]),
          P("symbol", "text", "RELIANCE", "Symbol", show={"mode": "symbol"}), P("fields", "text", "", "Fields (empty = all)"),
          P("sort", "column", "", "Sort by", show={"mode": "latest"}), P("rows", "int", 100, "Rows", min=5, max=2000)], "▤"),
    N("out.chart", "out", "Chart", "Line chart of fields for chosen symbols, or the cross-sectional mean.",
      [I("in", "panel", "Panel")], [], [P("fields", "text", "close", "Fields"), P("symbols", "text", "RELIANCE", "Symbols (empty = cross-sectional mean)"),
                                        P("normalize", "bool", False, "Rebase to 100")], "📉"),
    N("out.publish", "out", "Publish to recommendations", "Publish the latest scores (score_live) as a named signal. The Agentic Recommendations desk shows it as a model vote (paper/research only).",
      [I("in", "panel", "Predictions")], [], [P("name", "text", "my_model", "Signal name"), P("horizon", "int", 5, "Horizon (sessions)", min=1, max=250),
                                               P("field", "column", "score_live", "Score field")], "🚀"),
    N("out.csv", "out", "Export CSV", "Write the panel (long format) or table to data/flow/exports.", [I("in", "panel", "Panel", optional=True), I("table", "table", "Table", optional=True)], [],
      [P("name", "text", "export", "File name"), P("last_n", "int", 250, "Last N sessions (panels)", min=1, max=100000)], "💾"),
    N("out.text_table", "out", "Table (headlines)", "Show a table input (e.g. scored headlines).", [I("in", "table", "Table")], [],
      [P("rows", "int", 200, "Rows", min=5, max=5000), P("sort", "text", "", "Sort by column")], "🗒"),
]

BY_TYPE = {n["type"]: n for n in NODES}


def catalog() -> dict:
    return {"categories": CATEGORIES, "ports": PORTS, "nodes": NODES}


def defaults(ntype: str) -> dict:
    return {p["id"]: p["default"] for p in BY_TYPE[ntype]["params"]}
