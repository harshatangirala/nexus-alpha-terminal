"""Versioned API contracts shared by providers, the gateway and the web client.

Every market value carries :class:`Provenance` so the UI can always show source,
timestamps and a data-status label (live / closed / stale / simulated / unavailable).
Missing values are ``None`` - never zero.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field

CONTRACT_VERSION = "1"


class DataStatus(str, Enum):
    LIVE = "LIVE"
    DELAYED = "DELAYED"
    CLOSED = "CLOSED"
    STALE = "STALE"
    SIMULATED = "SIMULATED"
    UNAVAILABLE = "UNAVAILABLE"


class Provenance(BaseModel):
    provider: str
    status: DataStatus
    observed_at: datetime                 # when this backend generated/received the value (UTC)
    exchange_ts: datetime | None = None   # exchange/provider timestamp when supplied
    note: str | None = None


class Instrument(BaseModel):
    key: str                              # canonical: "<provider>:<segment>:<security_id>"
    provider: str = "dhan"
    segment: str
    security_id: str
    symbol: str
    name: str
    isin: str | None = None
    exchange: str
    instrument_type: str
    currency: str
    lot_size: int | None = None
    tick_size_raw: float | None = None    # as published in the Dhan master (unit unverified)
    sector: str | None = None
    size_tier: int | None = None
    universe: str | None = None
    asm_gsm: str | None = None


class Quote(BaseModel):
    key: str
    symbol: str
    currency: str
    last: float | None = None
    prev_close: float | None = None
    change: float | None = None
    change_pct: float | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    volume: int | None = None
    prov: Provenance


class Candle(BaseModel):
    t: int                                # bar start, UTC epoch seconds
    o: float
    h: float
    l: float
    c: float
    v: float | None = None
    oi: float | None = None


class CandleSeries(BaseModel):
    key: str
    interval: str                         # "1" "5" "15" "60" minutes or "D"
    tz: str                               # exchange time zone used for display
    adjusted: str = "unknown"             # corporate-action adjustment status
    candles: list[Candle]
    prov: Provenance


class NewsItem(BaseModel):
    id: str
    title: str
    summary: str | None = None
    published_at: datetime | None = None
    received_at: datetime
    category: str | None = None
    sentiment: str | None = None          # provider label, lower-cased
    sentiment_source: str | None = None   # e.g. "dhan" or "demo-rule"
    symbols: list[str] = Field(default_factory=list)
    instrument_keys: list[str] = Field(default_factory=list)
    source: str
    simulated: bool = False


class Mover(BaseModel):
    key: str
    symbol: str
    name: str
    last: float | None = None
    change_pct: float | None = None
    volume: int | None = None
    prov: Provenance


class SectorPerf(BaseModel):
    sector: str
    change_pct: float | None
    weight: float
    members: int
    covered: int
    leaders: list[str] = Field(default_factory=list)
    prov: Provenance


class MacroItem(BaseModel):
    id: str
    label: str
    value: float | None
    unit: str
    change: float | None = None
    prov: Provenance
    source_note: str | None = None


class RibbonItem(BaseModel):
    id: str
    label: str
    key: str | None = None
    value: float | None = None
    change_pct: float | None = None
    unit: str = ""
    prov: Provenance


class SessionInfo(BaseModel):
    market: str
    tz: str
    local_time: str
    state: str
    is_open: bool
    next_change: str | None = None
    holiday_calendar_loaded: bool = False
    note: str | None = None


class OptionGreeks(BaseModel):
    iv: float | None = None        # decimal (0.137 = 13.7%)
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None     # per calendar day, in premium points
    vega: float | None = None      # per 1 volatility point


class OptionSide(BaseModel):
    security_id: str | None = None
    last: float | None = None
    bid: float | None = None
    ask: float | None = None
    bid_qty: int | None = None
    ask_qty: int | None = None
    volume: int | None = None
    oi: int | None = None
    oi_change: int | None = None
    prev_close: float | None = None
    avg_price: float | None = None
    provider: OptionGreeks = Field(default_factory=OptionGreeks)
    model: OptionGreeks = Field(default_factory=OptionGreeks)


class OptionRow(BaseModel):
    strike: float
    call: OptionSide | None = None
    put: OptionSide | None = None


class OptionAssumptions(BaseModel):
    style: str = "European, cash-settled (index options)"
    model: str = "Black-Scholes-Merton, continuous dividend yield"
    rate: float
    dividend_yield: float
    day_count: str = "ACT/365 calendar time to 15:30 IST on expiry"
    iv_source: str = "solved from bid/ask mid when both present, else last price"
    lot_size: int | None = None
    lot_size_source: str = "unknown"


class OptionChainOut(BaseModel):
    underlying_key: str
    underlying_symbol: str
    spot: float | None
    expiry: str
    expiries: list[str]
    days_to_expiry: float | None
    atm_strike: float | None
    rows: list[OptionRow]
    strikes_total: int
    pcr_oi: float | None
    pcr_volume: float | None
    pcr_scope: str
    max_pain: float | None
    max_pain_note: str = "Estimate: strike minimising option-holder payout if OI were unchanged to expiry. Not a forecast."
    total_call_oi: int | None
    total_put_oi: int | None
    assumptions: OptionAssumptions
    prov: Provenance


class StrategyLeg(BaseModel):
    kind: str = Field(pattern="^[CP]$")
    strike: float = Field(gt=0, allow_inf_nan=False)
    lots: int = Field(ge=-500, le=500)
    premium: float = Field(ge=0, allow_inf_nan=False)
    iv: float | None = Field(None, gt=0, le=5)


class StrategyIn(BaseModel):
    underlying_key: str
    expiry: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    spot: float = Field(gt=0, allow_inf_nan=False)
    lot_size: int = Field(ge=1, le=100_000)
    legs: list[StrategyLeg] = Field(min_length=1, max_length=12)


class StrategyOut(BaseModel):
    grid: list[float]
    expiry_pnl: list[float]
    now_pnl: list[float]
    breakevens: list[float]
    max_profit: float | None
    max_loss: float | None
    profit_unbounded: bool
    loss_unbounded: bool
    net_premium: float
    days_to_expiry: float
    notes: list[str]


class DepthLevel(BaseModel):
    price: float
    qty: int
    orders: int


class DepthSnapshot(BaseModel):
    key: str
    symbol: str
    depth: int
    bids: list[DepthLevel]
    asks: list[DepthLevel]
    metrics: dict
    prov: Provenance
    note: str = ("Displayed limit-order depth only: hidden/iceberg liquidity is not visible, depth is not "
                 "trade-level aggressor data, and it cannot show intent.")


class CapabilityState(str, Enum):
    DOCUMENTED = "documented"
    CONFIGURED = "configured"
    VERIFIED = "verified"
    UNAUTHORIZED = "unauthorized"
    UNSUPPORTED = "unsupported"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"
    SIMULATED = "simulated"


class Capability(BaseModel):
    id: str
    provider: str
    label: str
    state: CapabilityState
    pro_only: bool = False
    limit: str | None = None
    last_probe: datetime | None = None
    error: str | None = None
    note: str | None = None
