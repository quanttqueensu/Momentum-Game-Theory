"""QUANTT dynamic final-weight research prototype. No backtest or live orders.

Works *after* the unchanged style/sector selection paths are generated.
Volatility refers to the basket selected at formation, measured using only
returns known by that formation date. Do not confuse this with realized
historical returns of the changing sleeve strategy.

Run from repo root:
    python strategy/sandbox/dynamic_allocation.py --demo
    python strategy/sandbox/dynamic_allocation.py
    python strategy/sandbox/dynamic_allocation.py --refresh
"""
import argparse
from pathlib import Path
import sys

# Import the existing strategy without modifying its source code.
STRATEGY_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STRATEGY_DIR))

import numpy as np
import pandas as pd
import strategy_lib as S


def basket_volatility(weights, end_date, daily_returns, cash_daily_returns,
                      window=63, annualization=252):
    """Trailing annualized vol of an already-selected *candidate basket*.

    Daily basket return is approximated using constant candidate weights over
    the trailing observation window. This is ex-ante basket risk estimation,
    NOT the historical sleeve strategy return. Cash uses lagged T-bill returns.
    Missing security quotes are treated like the repo simulator's T-bill splice.
    """
    weights = pd.Series(weights, dtype=float)
    if weights.empty or not np.isclose(weights.sum(), 1, atol=1e-6):
        raise ValueError('Sleeve must have weights summing to 1.')
    hist = daily_returns.loc[:end_date].tail(window)
    if len(hist) < window:
        return np.nan
    cash = cash_daily_returns.reindex(hist.index).fillna(0.0)
    basket = pd.Series(0.0, index=hist.index)
    for ticker, weight in weights.items():
        if ticker == S.CASH:
            asset_ret = cash
        else:
            if ticker not in hist.columns:
                raise ValueError(f'Missing return data: {ticker}')
            asset_ret = hist[ticker].fillna(cash)
        basket += float(weight) * asset_ret
    return float(basket.std(ddof=1) * np.sqrt(annualization))


def inverse_vol_allocation(style_vol, sector_vol, *, vol_floor=0.02,
                           min_style=0.25, max_style=0.85):
    """Generate bounded style/sector weights from annualized sleeve volatility.

    The 2% vol floor and 25%-85% bounds are RESEARCH assumptions, not QUANTT
    parameters. A defensive CASH sleeve has nearly zero observed volatility;
    these safeguards prevent the method putting almost all capital into cash.
    """
    if not all(np.isfinite(v) and v >= 0 for v in (style_vol, sector_vol)):
        raise ValueError('Volatility inputs must be finite and nonnegative.')
    if vol_floor <= 0:
        raise ValueError("Volatility floor must be positive.")
    if not (0 < min_style < max_style < 1):
        raise ValueError('Expected 0 < min_style < max_style < 1.')
    s = max(float(style_vol), vol_floor)
    q = max(float(sector_vol), vol_floor)
    raw_style = q / (s + q)  # algebraically identical to inverse volatility
    style_weight = float(np.clip(raw_style, min_style, max_style))
    return style_weight, 1 - style_weight


def monthly_dynamic_weights(di, style_path, sector_path, window=63):
    """Return monthly diagnostic table and final monthly target weights.

    ETF selections are frozen by invoking existing strategy functions with
    S.W_STYLE and S.W_SECTOR.  Never change the sector game inputs here.
    """
    common = sorted(set(style_path).intersection(sector_path))
    if not common:
        raise ValueError('No common style and sector formation dates.')
    # Only completed months with enough data/hurdles should be considered.
    last = S.latest_formation(di, style_path, sector_path)
    records, targets = [], {}
    for t in common:
        if t > last:
            continue
        style_vol = basket_volatility(style_path[t], t, di['rets'], di['tb_d'], window)
        sector_vol = basket_volatility(sector_path[t], t, di['rets'], di['tb_d'], window)
        if not np.isfinite(style_vol) or not np.isfinite(sector_vol):
            continue
        style_w, sector_w = inverse_vol_allocation(style_vol, sector_vol)
        combined = style_path[t].mul(style_w).add(sector_path[t].mul(sector_w), fill_value=0)
        combined = combined[combined.abs() > 1e-12]
        if not np.isclose(combined.sum(), 1, atol=1e-6):
            raise AssertionError('Final portfolio target must sum to 100%.')
        targets[t] = combined
        records.append({'month_end': t, 'style_vol_ann': style_vol,
                        'sector_vol_ann': sector_vol, 'style_weight': style_w,
                        'sector_weight': sector_w,
                        'style_holdings': ', '.join(style_path[t].index),
                        'sector_holdings': ', '.join(sector_path[t].index)})
    if not records:
        raise RuntimeError('No months with enough volatility observations. Check cached data and window.')
    return pd.DataFrame(records).set_index('month_end'), targets


def demo():
    print('Hypothetical inputs only; not QUANTT performance results.')
    for style, sector in [(0.12, 0.20), (0.10, 0.25), (0.22, 0.14), (0.0, 0.0)]:
        a, b = inverse_vol_allocation(style, sector)
        print(f'style vol={style:5.1%}, sector vol={sector:5.1%}  -> '
              f'style={a:5.1%}, sector={b:5.1%}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--demo', action='store_true', help='Run without financial data')
    parser.add_argument('--refresh', action='store_true', help='Download current market data')
    parser.add_argument('--window', type=int, default=63)
    args = parser.parse_args()
    if args.demo:
        demo()
        return
    di = S.get_data(refresh=args.refresh)
    style = S.style_weight_path(di)
    sectors = S.sector_weight_path(di, style, w_style=S.W_STYLE, w_sector=S.W_SECTOR)
    diagnostics, targets = monthly_dynamic_weights(di, style, sectors, args.window)
    out = Path(__file__).parent / 'outputs'
    out.mkdir(exist_ok=True)
    diagnostics.to_csv(out / 'monthly_dynamic_weights.csv')
    pd.DataFrame(targets).T.fillna(0).to_csv(out / 'monthly_portfolio_targets.csv')
    print(f'Generated {len(diagnostics)} months of weights. Output: {out}')
    print(diagnostics.tail(10).round(4).to_string())
    print('No backtest performed and no orders submitted.')


if __name__ == '__main__':
    main()
