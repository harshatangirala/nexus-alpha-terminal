import math
from datetime import timedelta

from nexus.catalog import InstrumentCatalog
from nexus.demo import DemoMarket, register_demo_instruments

from .conftest import FIXED

REL, NIFTY, VIX = "dhan:NSE_EQ:2885", "dhan:IDX_I:13", "dhan:IDX_I:21"


def market():
    cat = InstrumentCatalog.curated()
    register_demo_instruments(cat)
    return DemoMarket(cat)


def test_curated_fixture_has_real_ids():
    cat = InstrumentCatalog.curated()
    assert cat.get(REL).symbol == "RELIANCE" and cat.get(NIFTY).name == "NIFTY 50"
    assert len(cat.universe("IN_LARGECAP_CURATED")) == 50 and len(cat.universe("US_CURATED")) == 10
    assert cat.search("TCS NSE")[0].key == "dhan:NSE_EQ:11536"
    assert cat.search("nifty")[0].segment == "IDX_I"


def test_determinism_across_instances():
    a, b = market(), market()
    assert a.quote(REL, FIXED) == b.quote(REL, FIXED)
    assert a.candles(REL, "5", FIXED) == b.candles(REL, "5", FIXED)
    assert a.news(FIXED) == b.news(FIXED)


def test_simulated_time_is_never_in_the_future():
    m = market()
    for minutes in range(0, 24 * 60, 37):
        now = FIXED + timedelta(minutes=minutes)
        for mk in ("IN", "US"):
            assert m.sim_time(mk, now) < now
        q = m.quote(REL, now)
        assert q.prov.status.value == "SIMULATED" and q.prov.exchange_ts < now


def test_candle_invariants_all_intervals():
    m = market()
    for key in (REL, NIFTY, "dhan:INX_EQ:10000025", "demo:GLOBAL:SPX"):
        for iv in ("1", "5", "15", "60", "D"):
            cs = m.candles(key, iv, FIXED)
            assert cs.candles, (key, iv)
            ts = [c.t for c in cs.candles]
            assert ts == sorted(ts) and len(set(ts)) == len(ts)
            for c in cs.candles:
                assert c.l > 0 and c.h >= max(c.o, c.c) - 1e-9 and c.l <= min(c.o, c.c) + 1e-9


def test_last_intraday_bar_matches_quote_and_hourly_alignment():
    m = market()
    q = m.quote(REL, FIXED)
    assert m.candles(REL, "1", FIXED).candles[-1].c == q.last
    hourly = m.candles(REL, "60", FIXED).candles
    assert all(((c.t - (3 * 3600 + 45 * 60)) % 3600) == 0 for c in hourly)   # 09:15 IST = 03:45 UTC


def test_recent_daily_bar_aggregates_intraday_path():
    m = market()
    daily = m.candles(REL, "D", FIXED).candles[-2]           # yesterday (completed)
    today_open = m.candles(REL, "1", FIXED, days=1).candles[0].t
    minutes = [c for c in m.candles(REL, "1", FIXED, days=2).candles if c.t < today_open]
    assert math.isclose(daily.o, minutes[0].o) and math.isclose(daily.c, minutes[-1].c)
    assert math.isclose(daily.h, max(c.h for c in minutes)) and math.isclose(daily.l, min(c.l for c in minutes))


def test_india_vix_moves_against_the_index():
    m = market()
    n_o, n_c = m._daily_series(m.catalog.get(NIFTY))
    v_o, v_c = m._daily_series(m.catalog.get(VIX))
    rn = [math.log(n_c[i] / n_c[i - 1]) for i in range(1, 400)]
    rv = [math.log(v_c[i] / v_c[i - 1]) for i in range(1, 400)]
    mn, mv = sum(rn) / len(rn), sum(rv) / len(rv)
    cov = sum((a - mn) * (b - mv) for a, b in zip(rn, rv))
    assert cov < 0


def test_demo_news_is_labelled_and_past():
    m = market()
    items = m.news(FIXED)
    assert items and all(n.simulated and n.title.startswith("DEMO FEED") for n in items)
    assert all(n.published_at <= FIXED for n in items)
    only = m.news(FIXED, keys={items[0].instrument_keys[0]})
    assert only and all(items[0].instrument_keys[0] in n.instrument_keys for n in only)


def test_sectors_and_movers_consistent_with_quotes():
    m = market()
    gainers = m.movers(FIXED, "gainers", 5)
    assert [g.change_pct for g in gainers] == sorted([g.change_pct for g in gainers], reverse=True)
    assert gainers[0].change_pct == m.quote(gainers[0].key, FIXED).change_pct
    sectors = m.sectors(FIXED)
    assert sum(s.members for s in sectors) == 50 and all(s.covered == s.members for s in sectors)
