from datetime import date

import pytest

from nexus_research.costs import execution_cost_fraction, india_trade_costs, us_trade_costs
from nexus_research.costs.india import round_trip_bps


def test_delivery_buy_matches_hand_computed_contract_note():
    f = india_trade_costs("buy", 100, 1000.0, "delivery", "NSE")
    # turnover 1,00,000: STT 0.1% = 100; NSE 0.0030699% = 3.07; SEBI 0.0001% = 0.10; IPFT 0.00;
    # stamp 0.015% = 15; GST 18% of (0 + 3.07 + 0.10 + 0.00) = 0.57; DP only on sells
    assert (f.brokerage, f.stt, f.exchange, f.sebi, f.ipft, f.stamp, f.gst, f.dp) == (0.0, 100.0, 3.07, 0.10, 0.0, 15.0, 0.57, 0.0)
    assert f.total == pytest.approx(118.74)


def test_delivery_sell_includes_dp_with_gst_and_no_stamp():
    f = india_trade_costs("sell", 100, 1000.0, "delivery", "NSE")
    assert f.stamp == 0.0 and f.dp == pytest.approx(14.75)        # Rs 12.50 + 18% GST
    assert f.total == pytest.approx(118.49)
    assert round_trip_bps(1000.0, 100) == pytest.approx(23.723, abs=1e-3)


def test_intraday_brokerage_cap_and_sell_side_stt():
    b = india_trade_costs("buy", 100, 1000.0, "intraday")
    assert b.brokerage == 20.0 and b.stt == 0.0 and b.stamp == 3.0 and b.gst == pytest.approx(4.17)
    small = india_trade_costs("buy", 10, 100.0, "intraday")          # 0.03% of 1,000 = 0.30 < Rs 20
    assert small.brokerage == 0.30
    s = india_trade_costs("sell", 100, 1000.0, "intraday")
    assert s.stt == 25.0 and s.stamp == 0.0 and s.dp == 0.0


def test_bse_rate_and_rejections():
    assert india_trade_costs("buy", 100, 1000.0, exchange="BSE").exchange == pytest.approx(3.75)
    with pytest.raises(ValueError):
        india_trade_costs("buy", 100, 0.0)
    with pytest.raises(ValueError):
        india_trade_costs("buy", 0, 10.0)


def test_us_regulatory_fees_and_taf_pause():
    paused = us_trade_costs("sell", 100, 50.0, trade_date=date(2026, 11, 15))
    assert paused.sec_fee == pytest.approx(0.103) and paused.finra_taf == 0.0
    live = us_trade_costs("sell", 100, 50.0, trade_date=date(2027, 1, 5))
    assert live.finra_taf == pytest.approx(0.0195)
    assert us_trade_costs("buy", 100, 50.0).total == 0.0


def test_execution_cost_components_and_stress():
    assert execution_cost_fraction(10) == pytest.approx(0.0005)
    assert execution_cost_fraction(10, stress=2) == pytest.approx(0.001)
    assert execution_cost_fraction(10, 1_000, 100_000, 0.02, eta=1.0) == pytest.approx(0.0005 + 0.002)
