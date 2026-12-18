// Mirrors services/api/nexus/contracts.py (contract version 1). Keep in sync.

export type DataStatus = "LIVE" | "DELAYED" | "CLOSED" | "STALE" | "SIMULATED" | "UNAVAILABLE";

export interface Provenance {
  provider: string;
  status: DataStatus;
  observed_at: string;
  exchange_ts?: string | null;
  note?: string | null;
}

export interface Instrument {
  key: string;
  provider: string;
  segment: string;
  security_id: string;
  symbol: string;
  name: string;
  isin?: string | null;
  exchange: string;
  instrument_type: string;
  currency: string;
  lot_size?: number | null;
  sector?: string | null;
  universe?: string | null;
  asm_gsm?: string | null;
}

export interface Quote {
  key: string;
  symbol: string;
  currency: string;
  last?: number | null;
  prev_close?: number | null;
  change?: number | null;
  change_pct?: number | null;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  volume?: number | null;
  prov: Provenance;
}

export interface Candle { t: number; o: number; h: number; l: number; c: number; v?: number | null; oi?: number | null }

export interface CandleSeries {
  key: string;
  interval: string;
  tz: string;
  adjusted: string;
  candles: Candle[];
  prov: Provenance;
}

export interface NewsItem {
  id: string;
  title: string;
  summary?: string | null;
  published_at?: string | null;
  received_at: string;
  category?: string | null;
  sentiment?: string | null;
  sentiment_source?: string | null;
  symbols: string[];
  instrument_keys: string[];
  source: string;
  simulated: boolean;
}

export interface Mover { key: string; symbol: string; name: string; last?: number | null; change_pct?: number | null; volume?: number | null; prov: Provenance }

export interface SectorPerf { sector: string; change_pct: number | null; weight: number; members: number; covered: number; leaders: string[]; prov: Provenance }

export interface MacroItem { id: string; label: string; value: number | null; unit: string; change?: number | null; prov: Provenance; source_note?: string | null }

export interface RibbonItem { id: string; label: string; key?: string | null; value?: number | null; change_pct?: number | null; unit: string; prov: Provenance }

export interface SessionInfo { market: string; tz: string; local_time: string; state: string; is_open: boolean; next_change?: string | null; holiday_calendar_loaded: boolean; note?: string | null }

export interface Sessions { IN: SessionInfo; US: SessionInfo; simulated_clock?: { IN: string; US: string } }

export type CapabilityState = "documented" | "configured" | "verified" | "unauthorized" | "unsupported" | "degraded" | "unavailable" | "simulated";

export interface Capability { id: string; provider: string; label: string; state: CapabilityState; pro_only: boolean; limit?: string | null; last_probe?: string | null; error?: string | null; note?: string | null }

export interface ProviderHealth {
  mode: string;
  provider: Record<string, unknown> & { provider: string; token_expires_at?: string | null; configured?: boolean; auth_failed?: boolean; simulated_clock?: Record<string, string>; stream?: Record<string, unknown>; rate_limits?: Record<string, unknown> | null };
  capabilities: Capability[];
  hub: { active_keys: number; connections: number; polls: number; last_poll_ok: string | null; last_error: string | null; dropped_sends: number };
  catalog: { instruments: number; status: string };
  storage: { engine: string; bytes: number | null };
  alerts: { rules: number; listeners: number };
  sockets?: { limit: number; held: string[]; free: number; refused: Record<string, number> };
  macro?: { source: string; fred_configured: boolean; calls: number; last_error: string | null };
  token?: TokenStatus | null;
  uptime_s: number;
}

export interface TokenStatus {
  auto_renew: boolean; expires_at: string | null; hours_left: number | null; renews_when_hours_left: number;
  can_generate_after_expiry: boolean; renewals: number; env_reloads: number; last_method: string | null;
  last_success: string | null; last_attempt: string | null; last_error: string | null;
}

export interface Job {
  id: number; kind: string; params: Record<string, string>; state: string; total: number; done: number; failed: number;
  skipped: number; created_at: string; started_at: string | null; finished_at: string | null; error: string | null;
}

export interface StoreOverview {
  stats: { bars: number; keys: number; first_day: string | null; last_day: string | null; keys_by_source: Record<string, number> };
  universes: { name: string; label: string; members: number; stored: number }[];
  jobs: Job[];
  running: number | null;
  source: string;
}

export type AlertCondition = "price_above" | "price_below" | "cross_above" | "cross_below" | "pct_change_above" | "pct_change_below";

export interface AlertRuleIn {
  instrument_key: string;
  condition: AlertCondition;
  threshold: number;
  cooldown_s: number;
  repeat: boolean;
  hysteresis_pct: number;
  session_only: boolean;
  note?: string | null;
}

export interface AlertRule extends AlertRuleIn {
  id: number;
  enabled: boolean;
  created_at: string;
  state: { armed: boolean; last_value: number | null; last_fired_at: string | null; fire_count: number; evaluations: number; skips: Record<string, number> };
}

export interface AlertEvent {
  id: number;
  rule_id: number;
  dedupe_key: string;
  fired_at: string;
  instrument_key: string;
  symbol: string;
  condition: AlertCondition;
  threshold: number;
  value: number | null;
  message: string;
  simulated: boolean;
  acknowledged_at: string | null;
}

export interface Watchlist { id: number; name: string; keys: string[] }

export interface OptionGreeks { iv?: number | null; delta?: number | null; gamma?: number | null; theta?: number | null; vega?: number | null }
export interface OptionSide {
  security_id?: string | null; last?: number | null; bid?: number | null; ask?: number | null; bid_qty?: number | null; ask_qty?: number | null;
  volume?: number | null; oi?: number | null; oi_change?: number | null; prev_close?: number | null; avg_price?: number | null;
  provider: OptionGreeks; model: OptionGreeks;
}
export interface OptionRow { strike: number; call?: OptionSide | null; put?: OptionSide | null }
export interface OptionChain {
  underlying_key: string; underlying_symbol: string; spot: number | null; expiry: string; expiries: string[];
  days_to_expiry: number | null; atm_strike: number | null; rows: OptionRow[]; strikes_total: number;
  pcr_oi: number | null; pcr_volume: number | null; pcr_scope: string; max_pain: number | null; max_pain_note: string;
  total_call_oi: number | null; total_put_oi: number | null;
  assumptions: { style: string; model: string; rate: number; dividend_yield: number; day_count: string; iv_source: string; lot_size: number | null; lot_size_source: string };
  prov: Provenance;
}
export interface OptionUnderlying { key: string; symbol: string; exchange: string; step: number; master_expiries: number }
export interface StrategyLeg { kind: "C" | "P"; strike: number; lots: number; premium: number; iv: number | null }
export interface StrategyOut {
  grid: number[]; expiry_pnl: number[]; now_pnl: number[]; breakevens: number[]; max_profit: number | null; max_loss: number | null;
  profit_unbounded: boolean; loss_unbounded: boolean; net_premium: number; days_to_expiry: number; notes: string[];
}

// ------------------------------------------------------------------ strategy desk
export interface DeskSummary {
  n: number; verdict: string; win_rate?: number; avg_r?: number; sd_r?: number; t?: number; hurdle_t?: number;
  net_pnl?: number; avg_pnl?: number; profit_factor?: number | null; max_dd?: number; max_dd_pct?: number; return_pct?: number;
}
export interface DeskStrategy {
  id: string; name: string; bucket: "intraday" | "swing"; family: string; thesis: string; source: string; kind: string; segment: string;
  allow_short: boolean; status: string; multiplier: number; p_positive?: number | null; live: DeskSummary; shadow_n: number; shadow_pnl: number;
  today_pnl: number; unrealised: number; open: number; pending: number; replay?: DeskSummary | null; replay_equity: [number, number][];
}
export interface DeskPosition {
  id: number; strategy: string; bucket: string; key: string; symbol: string; side: number; qty: number; status: string; shadow: number;
  entry_ts: string | null; entry_px: number | null; stop: number | null; target: number | null; last_px: number | null; signal_ts: string;
  reason: string; unrealised: number; r_now: number | null;
}
export interface DeskTrade {
  id: number; strategy: string; bucket: string; symbol: string; side: number; qty: number; entry_ts: string; entry_px: number;
  exit_ts: string; exit_px: number; exit_reason: string; net_pnl: number; r_mult: number; net_bps: number; shadow: number; reason: string;
}
export interface DeskEvent { ts: string; kind: string; text: string; strategy?: string; key?: string; symbol?: string }
export interface DeskBoard {
  asof: string; market_time: string; session_open: boolean; regime: { label: string; market_up?: boolean; vol_level?: number | null; breadth?: number | null };
  limits: { enabled: boolean; capital_per_strategy: number; max_multiplier: number; max_drawdown_pct: number; daily_loss_stop_pct: number };
  halted: boolean; today_pnl: number; capital_total: number; last_scan: string | null;
  buckets: Record<"intraday" | "swing", DeskSummary>; strategies: DeskStrategy[]; positions: DeskPosition[]; recent: DeskTrade[];
  events: DeskEvent[]; equity: { d: string; total: number; by: Record<string, number> }[]; replay_asof: string | null;
  replay_bars: { daily: number; intraday_days: number } | null; demo: boolean;
}
export interface LiveAlert {
  id: number; ts: string; category: string; severity: number; bucket: string | null; direction: number | null; key: string | null;
  symbol: string | null; title: string; note: string; data: Record<string, unknown>;
}
export interface TickerItem {
  label: string; value: number; change_pct: number | null; change_abs?: number | null; unit: string; group: "INDIA" | "MCX" | "GLOBAL";
  source: string; status: DataStatus; asof: string; key: string | null;
}
export interface EconLine { text: string; tone: "positive" | "negative" | "neutral"; sectors: string[] }
export interface EconCard {
  id: string; label: string; region: string; available: boolean; stale?: boolean; age_days?: number; note?: string; date?: string; value?: number; units?: string; freq?: string;
  transform?: string; prev?: number | null; m1?: number | null; m3?: number | null; y1?: number | null; spark?: [string, number][];
  lines?: EconLine[]; source?: string;
}
export interface EconomyOut {
  asof: string; cards: EconCard[]; india_live: { key: string; label: string; value: number; change_pct: number | null; status: DataStatus; lines: EconLine[] }[];
  summary: { stance: string; score: number; text: string; lines: (EconLine & { label: string })[] }; note: string; source: string;
}
export interface Opportunity { key: string; symbol: string; setup: string; strategy: string; detail: string; score: number }
export interface LabOut {
  opportunities: Opportunity[];
  allocations: { id: number; ts: string; strategy: string; context: string; n: number; mean: number | null; p_positive: number | null; weight: number; status: string; note: string | null }[];
  feedback: { id: number; strategy: string; symbol: string; side: number; exit_ts: string; net_pnl: number; r_mult: number; exit_reason: string; shadow: number; context_json: string }[];
  events: DeskEvent[]; state: Record<string, { status: string; multiplier: number; p_positive?: number; n?: number; mean_r?: number }>;
  regime: { label: string }; registry: { loaded: boolean; path: string; note?: string; [k: string]: unknown };
}
export interface VolOut {
  key: string; symbol: string; spot: number | null; term: { expiry: string; dte: number | null; atm_iv: number | null }[]; skew: number | null;
  pcr_oi: number | null; max_pain: number | null; front_expiry: string | null; dte: number | null; bars: number; status: string;
  rv20_cc?: number; rv20_gk?: number; har_vol?: number | null; har_horizon_sessions?: number; vrp: number | null; india_vix: number | null;
  gate: { name: string; ok: boolean | null; detail: string }[]; note: string;
}
