"""
INDICATORS - "volatility_month_end" implementation.

Standard deviation of daily returns over a trailing window, sampled onto the MONTHLY grid that
the scoring blocks use. `volatility_daily` already computes the same quantity but stays on the
daily index, and `asset_scoring.weighted_sum` rejects indicators whose indexes differ, so a
volatility term cannot be added to a monthly score (e.g. `ema_ratio_monthly`) without this.

Anchoring follows `_month_end_common`, so the sampling point matches whatever the rest of the
strategy uses:
  - without `execution_day_of_month`: value at each month end, labelled with the NEXT month's
    start (the old-engine convention, same as `ema_ratio_monthly` in that mode);
  - with it: value on that trading day of the month, keeping that month's label.
Either way the window ends on a session whose close is known at the moment the order is placed,
so the indicator introduces no look-ahead.

Contract: (market_data: MarketData, params: dict) -> pd.DataFrame (index=month starts,
columns=tickers).

params:
    window (int, required)                        - window length in trading days
    annualize (bool, optional, default True)      - scale by sqrt(252)
    execution_day_of_month (int, optional)        - see above; MUST match `data_loader`
"""

from __future__ import annotations

from typing import Any, Dict

import numpy as np

from engine_v2.blocks.indicators import REGISTRY
from engine_v2.blocks.indicators._month_end_common import shift_to_next_month_start
from engine_v2.period_anchor import nth_trading_day_dates
from engine_v2.registry import register
from engine_v2.types import MarketData

_TRADING_DAYS_PER_YEAR = 252


@register(REGISTRY, "volatility_month_end")
def volatility_month_end(market_data: MarketData, params: Dict[str, Any]):
    if "window" not in params:
        raise ValueError("volatility_month_end wymaga params['window'].")

    window = int(params["window"])
    if window < 2:
        raise ValueError("volatility_month_end: window musi byc >= 2.")

    # Zmiennosc liczymy na DZIENNYM panelu cen, nie na `market_data.returns` (ten jest w
    # czestotliwosci strategii, np. miesiecznej - zla podstawa), tak samo jak `volatility_daily`.
    rolling = market_data.prices.pct_change().rolling(window).std()
    if params.get("annualize", True):
        rolling = rolling * np.sqrt(_TRADING_DAYS_PER_YEAR)

    day = params.get("execution_day_of_month")
    if day is None:
        return shift_to_next_month_start(rolling.resample("ME").last())

    anchor_dates = nth_trading_day_dates(market_data.prices.index, int(day))
    sampled = rolling.reindex(anchor_dates.to_numpy())
    sampled.index = anchor_dates.index
    sampled.index.name = "date"
    return sampled.sort_index()
