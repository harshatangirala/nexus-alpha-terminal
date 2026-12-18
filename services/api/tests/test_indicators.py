import math

import pytest

from nexus.indicators import atr, bollinger, ema, macd, rsi, sma


def test_sma_alignment_and_values():
    assert sma([1, 2, 3, 4, 5], 3) == [None, None, 2, 3, 4]
    with pytest.raises(ValueError):
        sma([1, 2], 0)


def test_ema_seeded_with_sma():
    # alpha = 0.5; seed = mean(10, 11, 9) = 10; then 0.5*12+0.5*10 = 11; 0.5*13+0.5*11 = 12
    assert ema([10, 11, 9, 12, 13], 3) == [None, None, 10, 11, 12]
    assert ema([1, 2], 3) == [None, None]


def test_rsi_wilder_hand_computed():
    out = rsi([44, 45, 44, 46, 47, 46], 2)
    assert out[:2] == [None, None]
    assert out[2] == pytest.approx(50.0)
    assert out[3] == pytest.approx(100 - 100 / 6)   # RS = 1.25 / 0.25 = 5
    assert out[4] == pytest.approx(90.0)            # RS = 1.125 / 0.125 = 9
    assert out[5] == pytest.approx(50.0)


def test_rsi_edge_cases():
    assert rsi([5] * 20, 14)[-1] == 50.0            # no movement -> neutral by convention
    assert rsi(list(range(20)), 14)[-1] == 100.0    # no losses


def test_bollinger_population_sd():
    mid, up, lo = bollinger([1, 2, 3, 4, 5], 5, 2.0)
    assert mid[-1] == 3
    assert up[-1] == pytest.approx(3 + 2 * math.sqrt(2))
    assert lo[-1] == pytest.approx(3 - 2 * math.sqrt(2))
    assert up[3] is None


def test_atr_wilder():
    out = atr([10, 11, 12], [9, 10, 11], [9.5, 10.5, 11.5], 2)
    assert out == [None, pytest.approx(1.25), pytest.approx(1.375)]


def test_macd_warmup():
    vals = [100 + math.sin(i / 3) * 5 + i * 0.1 for i in range(60)]
    line, sig, hist = macd(vals)
    assert line[24] is None and line[25] is not None
    assert sig[32] is None and sig[33] is not None
    assert hist[33] == pytest.approx(line[33] - sig[33])
