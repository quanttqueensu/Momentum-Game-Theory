"""
switch_band_fix_test.py -- switch band WITH a crash fix (T2F) for the 65% STYLE sleeve: in-sample 2002-2018 and
holdout 2019-01..2026-10. Charts and tables for the result pre-registered in research/swarm/PREREG/A5_BAND_FIX.md.

Rule (fixed before running; nothing re-tuned):
  T2 (switch band): keep the current style ETF (if it passes the T-bill hurdle) unless the new #1's composite score
  beats it by MORE THAN 0.5 (z units).
  T2F (band + crash fix): same as T2, except the band is switched OFF in any month when the current ETF's own 3-month
  total return (ending at the formation date, no skip) is negative; that month the pick is production's (the new #1).
  The fix targets T2's one known weakness: in a slow tech crash (dot-com replay) T2 held a fading leader ~3 months
  longer than production. Everything else is production (hurdle, defensive pick, 35% sector sleeve via
  S.sector_weight_path on the new path, 65/35, 10 bps, simulator).

Pre-registered pass bar (all four passed, 2026-11-29; research/sandbox/next/a5_band_fix/REPORT.md):
  (a) vs production 2002-18: style switches >= 25% lower, CAGR >= prod - 0.25 pp, Sharpe >= prod - 0.02, max DD not
      worse by > 2 pp (21 offsets: switches -31%, Sharpe 0.737 vs 0.727);
  (b) dot-com proxy replay max DD <= production + 1 pp (T2F -24.8% vs -29.5%; leaves tech 2000-08 like production);
  (c) keeps >= 75% of T2's switch reduction (83%);
  (d) US long history 1964-2018 CAGR not lower by > 0.5 pp (+0.22 pp).
  This script reproduces the ETF part at offsets 0/5/10/15 (plus 4-tranche NAV average); rerunning it is not a new trial.

Run:  python research/scripts/switch_band_fix_test.py
Out:  research/results/switch_band_fix_insample.png, switch_band_fix_holdout.png, switch_band_fix_offsets.png,
      switch_band_fix_tranches.png (full period, 4 weekly tranches)
      research/tables/switch_band_fix/insample.csv, holdout.csv, tranche.csv
"""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "strategy"))  # for strategy_lib
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import warnings
warnings.filterwarnings("ignore")

import strategy_lib as S

HERE = os.path.dirname(os.path.abspath(__file__))
TABLES = os.path.join(HERE, "..", "tables", "switch_band_fix")
RESULTS = os.path.join(HERE, "..", "results")
os.makedirs(TABLES, exist_ok=True)

RAW = S.load_prices()
DI0 = S.get_data()
TB = DI0["tbill_m"]
OFFS = [0, 5, 10, 15]
IS0, IS1, MID = pd.Timestamp("2002-01-31"), pd.Timestamp("2018-12-31"), pd.Timestamp("2009-12-31")
HO0, HO1 = pd.Timestamp("2019-01-31"), pd.Timestamp("2026-10-31")
BAND = 0.5
_DIK = {}


def di_k(k):
    """Data built as if every month ended k trading days earlier (same harness as the other experiments)."""
    if k in _DIK:
        return _DIK[k]
    ck = RAW if k == 0 else RAW.iloc[:-k].copy()
    if k:
        ck.index = RAW.index[k:]
    orig = S.load_prices
    S.load_prices = lambda refresh=False: ck
    try:
        di = S.build_data()
    finally:
        S.load_prices = orig
    _DIK[k] = (di, ck)
    return _DIK[k]


def style_path(DI, band=None, fix=False):
    """Copy of S.style_weight_path; band=None reproduces production; band=0.5 = T2; fix=True adds the crash fix (T2F)."""
    scores = S.composite(DI["monthly"], S.STYLES)
    tot3 = S.mom(DI["monthly"], 0, 3)
    out, cur_held = {}, set()
    for t in scores.index:
        row = scores.loc[t].dropna()
        if len(row) < 3:
            continue
        tb12, tb6 = DI["tbill12"].get(t, np.nan), DI["tbill6"].get(t, np.nan)
        passing = set()
        for a in row.index:
            p12 = (not np.isnan(tb12)) and (DI["tot12"].loc[t, a] > tb12)
            p6 = (not np.isnan(tb6)) and (DI["tot6"].loc[t, a] > tb6)
            if p12 or p6:
                passing.add(a)
        ranked = row.rank(ascending=False)
        entry = {a for a in row.index if ranked[a] <= S.STYLE_K and a in passing}
        hold = {a for a in row.index if ranked[a] <= S.STYLE_K + S.STYLE_BUFFER and a in passing}
        held = sorted((cur_held & hold) | entry, key=lambda a: ranked[a])[:S.STYLE_K]
        inc = next(iter(cur_held)) if cur_held else None
        r3 = tot3.loc[t, inc] if (inc is not None and inc in tot3.columns) else np.nan
        band_on = not (fix and not np.isnan(r3) and r3 < 0)   # crash fix: band off if the holding's 3m return < 0
        if band is not None and band_on and inc is not None and inc in passing and entry:
            new = next(iter(entry))
            if new != inc and not (row[new] - row[inc] > band):
                held = [inc]                      # lead too small: keep the current ETF
        w = (pd.Series(1.0 / S.STYLE_K, index=held, dtype=float) if held else pd.Series(dtype=float))
        def_wt = 1.0 - float(w.sum())
        if def_wt > 1e-9:
            d = S.pick_defensive(DI, t)
            w[d] = w.get(d, 0.0) + def_wt
        out[t] = w
        cur_held = set(held)
    return out


def run(ps, di, ck):
    p6 = S.sector_weight_path(di, ps)
    w = S.combine_paths([(ps, S.W_STYLE), (p6, S.W_SECTOR)])
    tl = S.latest_formation(di, ps, p6)
    w = {t: x for t, x in w.items() if t <= tl}
    _, st = S.simulate(w, di)
    nav = st["nav"].copy()
    nav.index = RAW.index[ck.index.get_indexer(nav.index)]
    return nav.resample("ME").last().pct_change().dropna()


def style_trades(ps):
    """One-way style-sleeve turnover per formation (sum |dw| / 2); 1.0 = one full ETF switch."""
    ts = sorted(ps)
    out = {}
    for a, b in zip(ts[:-1], ts[1:]):
        out[b] = sum(abs(ps[b].get(k, 0) - ps[a].get(k, 0)) for k in set(ps[a].index) | set(ps[b].index)) / 2
    return pd.Series(out)


def mx(r):
    e = (1 + r).cumprod()
    return (e / e.cummax() - 1).min()


VARS = {"Production": (None, False), "Switch band 0.5": (BAND, False), "Band + crash fix (T2F)": (BAND, True)}
res, trades = {}, {}
for k in OFFS:
    print(f"[offset {k}] running ...", flush=True)
    di, ck = di_k(k)
    for n, (band, fix) in VARS.items():
        ps = style_path(di, band, fix)
        res[n, k] = run(ps, di, ck)
        trades[n, k] = style_trades(ps)

ref = S.style_weight_path(DI0)
mine = style_path(DI0, None)
same = all(set(ref[t].index) == set(mine[t].index) and np.allclose(ref[t].values, mine[t][ref[t].index].values) for t in ref)
prod_full, _ = S.build_strategy(DI=DI0)
j = res["Production", 0].index.intersection(prod_full.index)
print("  production style path copy == S.style_weight_path:", same)
print("  production offset-0 vs build_strategy, max abs diff:",
      float((res["Production", 0][j] - prod_full[j]).abs().max()))


def table(a, b, label, halves):
    rows, st = [], {}
    for n in VARS:
        rs = [res[n, k].loc[a:b] for k in OFFS]
        ms = [S.metrics(r, rf=TB) for r in rs]
        yrs = (b - a).days / 365.25
        turn = np.mean([trades[n, k].loc[a:b].sum() / yrs for k in OFFS])
        st[n] = dict(sharpe=np.mean([m["sharpe"] for m in ms]), cagr=np.mean([m["ann_ret"] for m in ms]),
                     max_dd=np.mean([mx(r) for r in rs]), style_turnover=turn)
        row = dict(period=label, variant=n, months=len(rs[0]), **st[n],
                   sharpe_by_offset=" ".join(f"{m['sharpe']:.3f}" for m in ms),
                   cagr_by_offset=" ".join(f"{m['ann_ret']:.2%}" for m in ms))
        if halves:
            for nm, (x, y) in {"d_cagr_2002_09": (a, MID), "d_cagr_2010_18": (MID + pd.offsets.MonthEnd(1), b)}.items():
                row[nm] = np.mean([S.metrics(res[n, k].loc[x:y], rf=TB)["ann_ret"] -
                                   S.metrics(res["Production", k].loc[x:y], rf=TB)["ann_ret"] for k in OFFS])
        rows.append(row)
    P = st["Production"]
    for row in rows:
        row["turnover_change"] = row["style_turnover"] / P["style_turnover"] - 1
        c1 = row["turnover_change"] <= -0.25
        c2 = row["cagr"] >= P["cagr"] - 0.0025 and row["sharpe"] >= P["sharpe"] - 0.02
        c3 = (not halves) or (row["d_cagr_2002_09"] >= -0.005 and row["d_cagr_2010_18"] >= -0.005)
        c4 = row["max_dd"] >= P["max_dd"] - 0.02
        row["verdict"] = "baseline" if row["variant"] == "Production" else ("PASS" if (c1 and c2 and c3 and c4) else "fail")
    print("\n" + "=" * 104)
    print(f"{label}  -- mean over 4 rebalance offsets")
    print("=" * 104)
    print(f"  {'variant':<20}{'Sharpe':>8}{'CAGR':>8}{'MaxDD':>8}{'style switches/yr':>19}{'change':>8}   verdict   Sharpe by offset")
    for r in rows:
        print(f"  {r['variant']:<20}{r['sharpe']:>8.3f}{r['cagr']:>8.2%}{r['max_dd']:>8.1%}{r['style_turnover']:>19.2f}"
              f"{r['turnover_change']:>+8.0%}   {r['verdict']:<9} {r['sharpe_by_offset']}")
    return pd.DataFrame(rows)


ins = table(IS0, IS1, "IN-SAMPLE 2002-2018", halves=True)
ins.to_csv(os.path.join(TABLES, "insample.csv"), index=False)
ho = table(HO0, HO1, "HOLDOUT 2019-01..2026-10", halves=False)
ho.to_csv(os.path.join(TABLES, "holdout.csv"), index=False)
v = ho.set_index("variant").loc["Band + crash fix (T2F)", "verdict"]
print(f"  HOLDOUT (T2F, informational): {'CONFIRMED' if v == 'PASS' else 'NOT CONFIRMED'}")


# ---- charts: growth, drawdown (production vs switch band only), cumulative style switches ----
def chart(a, b, title, fname):
    spy = DI0["monthly"]["SPY"].loc[a:b]
    agg = DI0["monthly"]["AGG"].where(DI0["monthly"]["AGG"].notna(), DI0["tbill_m"])
    bal = (0.6 * DI0["monthly"]["SPY"] + 0.4 * agg).dropna().loc[a:b]
    fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(13, 11), gridspec_kw={"height_ratios": [2.2, 1, 1]})
    for label, x, c, lw in [("Production", res["Production", 0].loc[a:b], "#1f77b4", 2.4),
                            ("Switch band 0.5", res["Switch band 0.5", 0].loc[a:b], "#9467bd", 1.4),
                            ("Band + crash fix (T2F)", res["Band + crash fix (T2F)", 0].loc[a:b], "#2ca02c", 2.0),
                            ("SPY", spy, "#d62728", 1.2), ("60/40", bal, "#ff7f0e", 1.2)]:
        ax1.plot((1 + x).cumprod(), label=label, color=c, lw=lw)
    ax1.set_yscale("log")
    ax1.set_title(title + "\n(net 10 bps; rebalance offset 0 of 4, single offset; the tables average over 4)")
    ax1.set_ylabel("Growth of $1"); ax1.legend(loc="upper left"); ax1.grid(alpha=0.3)
    for label, x, c in [("Production", res["Production", 0].loc[a:b], "#b0b0b0"),
                        ("Band + crash fix (T2F)", res["Band + crash fix (T2F)", 0].loc[a:b], "#2ca02c")]:
        eq = (1 + x).cumprod()
        dd = eq / eq.cummax() - 1
        if label == "Production":
            ax2.fill_between(eq.index, dd, 0, color=c, alpha=0.7, label=label)
        else:
            ax2.plot(eq.index, dd, color=c, lw=1.8, label=label)
    ax2.set_title("Drawdown: production (grey area) vs band + crash fix (line); rebalance offset 0 of 4")
    ax2.legend(loc="lower left"); ax2.grid(alpha=0.3)
    ax2.yaxis.set_major_formatter(mtick.FuncFormatter(lambda v, _: f"{v:.0%}"))
    for label, c in [("Production", "#1f77b4"), ("Switch band 0.5", "#9467bd"), ("Band + crash fix (T2F)", "#2ca02c")]:
        cum = trades[label, 0].loc[a:b].cumsum()
        ax3.step(cum.index, cum.values, where="post", color=c, lw=2, label=f"{label} ({cum.iloc[-1]:.0f} total)")
    ax3.set_title("Cumulative style-sleeve trading (1 = one full switch of the 65% sleeve); rebalance offset 0 of 4")
    ax3.set_ylabel("Full switches"); ax3.legend(loc="upper left"); ax3.grid(alpha=0.3)
    plt.tight_layout()
    out = os.path.join(RESULTS, fname)
    plt.savefig(out, dpi=150)
    plt.close(fig)
    print(f"Saved -> {out}")


chart(IS0, IS1, "Switch band + crash fix (T2F) vs production -- IN-SAMPLE 2002-2018 (style sleeve rule; full strategy)",
      "switch_band_fix_insample.png")
chart(HO0, HO1, "Switch band + crash fix (T2F) vs production -- HOLDOUT 2019-01 to 2026-10 (style sleeve rule; full strategy)",
      "switch_band_fix_holdout.png")


# ---- 4-tranche (offsets 0/5/10/15, normalized NAVs averaged) and Sharpe by rebalance day ----
def tranche(n, a, b):
    navs = [(1 + res[n, k].loc[a:b]).cumprod() for k in OFFS]
    nav = pd.concat(navs, axis=1).dropna().mean(axis=1)
    r = nav.pct_change()
    r.iloc[0] = nav.iloc[0] - 1
    return r


trows = []
for lab, (a, b) in {"IN-SAMPLE 2002-2018": (IS0, IS1), "HOLDOUT 2019-01..2026-10": (HO0, HO1)}.items():
    for n in VARS:
        r = tranche(n, a, b)
        m = S.metrics(r, rf=TB)
        trows.append(dict(period=lab, variant=n, sharpe=m["sharpe"], cagr=m["ann_ret"], max_dd=mx(r)))
tr = pd.DataFrame(trows)
tr.to_csv(os.path.join(TABLES, "tranche.csv"), index=False)
print("\n4-tranche (offsets 0/5/10/15, NAV-averaged):")
print(tr.round(4).to_string(index=False))

fig, axes = plt.subplots(1, 2, figsize=(13, 4.8), sharey=True)
for ax, (lab, (a, b)) in zip(axes, {"In-sample 2002-2018": (IS0, IS1), "Holdout 2019-01 to 2026-10": (HO0, HO1)}.items()):
    xs = np.arange(len(OFFS))
    wdt = 0.27
    for i, (n, c) in enumerate([("Production", "#1f77b4"), ("Switch band 0.5", "#9467bd"), ("Band + crash fix (T2F)", "#2ca02c")]):
        vals = [S.metrics(res[n, k].loc[a:b], rf=TB)["sharpe"] for k in OFFS]
        ax.bar(xs + (i - 1) * wdt, vals, wdt, color=c, label=n)
    ax.set_xticks(xs)
    ax.set_xticklabels([f"offset {k}" for k in OFFS])
    ax.set_title(f"Sharpe by rebalance day -- {lab}")
    ax.grid(alpha=0.3, axis="y")
axes[0].set_ylabel("Sharpe (full strategy)")
axes[0].set_ylim(0.5, 1.0)
handles, labels = axes[0].get_legend_handles_labels()
fig.legend(handles, labels, loc="lower center", ncol=3, frameon=False)
plt.tight_layout(rect=(0, 0.07, 1, 1))
out = os.path.join(RESULTS, "switch_band_fix_offsets.png")
plt.savefig(out, dpi=150)
plt.close(fig)
print(f"Saved -> {out}")


# ---- full-period 4-tranche backtest chart (2002-01 .. 2026-10) ----
# 4 weekly tranches = 1/4 of the money rebalances at each of offsets 0/5/10/15; tranche NAVs averaged (no
# cross-tranche rebalancing). Shown for production and T2F, with production at offset 0 (the headline) for reference.
A, B = IS0, HO1
spy = DI0["monthly"]["SPY"].loc[A:B]
agg = DI0["monthly"]["AGG"].where(DI0["monthly"]["AGG"].notna(), DI0["tbill_m"])
bal = (0.6 * DI0["monthly"]["SPY"] + 0.4 * agg).dropna().loc[A:B]
series = {"Production, 4 tranches": tranche("Production", A, B),
          "T2F, 4 tranches": tranche("Band + crash fix (T2F)", A, B),
          "Production, offset 0 only (headline)": res["Production", 0].loc[A:B]}
fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(13, 11), gridspec_kw={"height_ratios": [2.2, 1, 1]})
for label, x, c, lw, ls in [("Production, 4 tranches", series["Production, 4 tranches"], "#1f77b4", 2.4, "-"),
                            ("T2F, 4 tranches", series["T2F, 4 tranches"], "#2ca02c", 2.0, "-"),
                            ("Production, offset 0 only (headline)", series["Production, offset 0 only (headline)"], "#7f7f7f", 1.2, "--"),
                            ("SPY", spy, "#d62728", 1.2, "-"), ("60/40", bal, "#ff7f0e", 1.2, "-")]:
    m = S.metrics(x.loc[A:B], rf=TB)
    ax1.plot((1 + x).cumprod(), label=f"{label}  (Sharpe {m['sharpe']:.2f}, CAGR {m['ann_ret']:.1%}, max DD {mx(x):.0%})",
             color=c, lw=lw, ls=ls)
ax1.axvline(HO0, color="k", ls=":", lw=1)
ax1.text(HO0, ax1.get_ylim()[0] * 1.05, " 2019+ = holdout", fontsize=9)
ax1.set_yscale("log")
ax1.set_title("4 weekly tranches (offsets 0/5/10/15, NAVs averaged) -- production vs switch band + crash fix (T2F), "
              "2002-01 to 2026-10\n(full strategy, net 10 bps; stats in the legend are for the whole period)")
ax1.set_ylabel("Growth of $1"); ax1.legend(loc="upper left", fontsize=9); ax1.grid(alpha=0.3)
for label, c in [("Production, 4 tranches", "#b0b0b0"), ("T2F, 4 tranches", "#2ca02c")]:
    eq = (1 + series[label]).cumprod(); dd = eq / eq.cummax() - 1
    if c == "#b0b0b0":
        ax2.fill_between(eq.index, dd, 0, color=c, alpha=0.7, label=label)
    else:
        ax2.plot(eq.index, dd, color=c, lw=1.8, label=label)
ax2.axvline(HO0, color="k", ls=":", lw=1)
ax2.set_title("Drawdown: production 4 tranches (grey area) vs T2F 4 tranches (line)")
ax2.legend(loc="lower left"); ax2.grid(alpha=0.3)
ax2.yaxis.set_major_formatter(mtick.FuncFormatter(lambda v, _: f"{v:.0%}"))
for label, n, c in [("Production", "Production", "#1f77b4"), ("T2F", "Band + crash fix (T2F)", "#2ca02c")]:
    cum = pd.concat([trades[n, k].loc[A:B] for k in OFFS], axis=1).fillna(0).mean(axis=1).cumsum()
    ax3.step(cum.index, cum.values, where="post", color=c, lw=2, label=f"{label} ({cum.iloc[-1]:.0f} full switches, avg per tranche)")
ax3.axvline(HO0, color="k", ls=":", lw=1)
ax3.set_title("Cumulative style-sleeve trading, average tranche (1 = one full switch of that tranche's 65% sleeve)")
ax3.set_ylabel("Full switches"); ax3.legend(loc="upper left"); ax3.grid(alpha=0.3)
plt.tight_layout()
out = os.path.join(RESULTS, "switch_band_fix_tranches.png")
plt.savefig(out, dpi=150)
plt.close(fig)
print(f"Saved -> {out}")
print("Full period 2002-01..2026-10:")
for label, x in series.items():
    m = S.metrics(x, rf=TB)
    print(f"  {label:<38} Sharpe {m['sharpe']:.3f}  CAGR {m['ann_ret']:.2%}  max DD {mx(x):.1%}")
