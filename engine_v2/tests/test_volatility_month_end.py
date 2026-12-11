"""
Regression tests for INDICATORS ("volatility_month_end").

Run: .venv/bin/pytest engine_v2/tests/test_volatility_month_end.py -v
"""

import numpy as np
import pandas as pd
import pytest

from engine_v2.blocks.indicators import REGISTRY as INDICATORS_REGISTRY
from engine_v2.types import MarketData

volatility_month_end = INDICATORS_REGISTRY["volatility_month_end"]


def _market(days=120, seed=0):
    idx = pd.bdate_range("2021-01-01", periods=days)
    rng = np.random.default_rng(seed)
    prices = pd.DataFrame({"a": 100 * np.cumprod(1 + rng.normal(0, 0.01, days))}, index=idx)
    return MarketData(prices=prices, returns=pd.DataFrame())


def test_requires_window():
    with pytest.raises(ValueError, match="window"):
        volatility_month_end(_market(), {})


def test_rejects_window_below_two():
    with pytest.raises(ValueError, match="window"):
        volatility_month_end(_market(), {"window": 1})


def test_execution_day_samples_on_that_trading_day():
    md = _market()
    out = volatility_month_end(md, {"window": 10, "annualize": False, "execution_day_of_month": 10})

    rolling = md.prices.pct_change().rolling(10).std()
    for label, value in out["a"].items():
        month = md.prices.index[md.prices.index.to_period("M") == label.to_period("M")]
        anchor = month[month.day >= 10][0]
        assert value == pytest.approx(rolling.loc[anchor, "a"], nan_ok=True)


def test_execution_day_keeps_month_start_labels():
    out = volatility_month_end(_market(), {"window": 10, "execution_day_of_month": 10})
    assert (out.index.day == 1).all()
    assert out.index.is_monotonic_increasing


def test_without_execution_day_value_is_shifted_to_next_month():
    """Month-end mode must label a value with the FOLLOWING month's start, so a signal built
    from data up to the end of month M is only used from the start of M+1 (no look-ahead)."""
    md = _market()
    out = volatility_month_end(md, {"window": 10, "annualize": False})

    rolling = md.prices.pct_change().rolling(10).std()
    month_end = rolling.resample("ME").last()
    for label, value in out["a"].items():
        source = (label.to_period("M") - 1).to_timestamp(how="end").normalize()
        expected = month_end["a"].loc[month_end.index.normalize() == source]
        assert value == pytest.approx(expected.iloc[0], nan_ok=True)


def test_annualize_scales_by_sqrt_252():
    md = _market()
    params = {"window": 10, "execution_day_of_month": 10}
    plain = volatility_month_end(md, {**params, "annualize": False})
    scaled = volatility_month_end(md, params)
    pd.testing.assert_frame_equal(scaled, plain * np.sqrt(252))
