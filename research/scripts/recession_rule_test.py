"""
recession_rule_test.py -- the "recession rule" for the 65% STYLE sleeve: in-sample 2002-2018, holdout 2019-01..2026-10,
and US long history 1974-2026. Charts and tables for the result pre-registered as R14 CONFIRM
(research/sandbox/r14/PREREG.md in the signal-hunt worktree).

Rule (fixed before running; nothing re-tuned). Each month, using only data published by then (a month's unemployment
rate and excess bond premium are used from the 8th of the following month):
  - Unemployment benign (US unemployment rate NOT above the average of its last 12 monthly readings): no exit. If
    production would go to IEF/cash, hold the top-ranked style ETF instead ("growth-trend timing", Livermore 2016).
  - Unemployment rising AND credit stress (Fed excess bond premium, Gilchrist-Zakrajsek, above the average of its
    last 12 readings): faster exit. A style ETF must pass the usual 12m-or-6m T-bill hurdle AND have a 3-month total
    return above the 3-month T-bill.
  - Unemployment rising, credit calm: production unchanged.
Everything else is production: composite score, top-1 with incumbency buffer, IEF/cash defensive pick, 35% sector
sleeve built on the PRODUCTION style path (only the 65% sleeve changes), 65/35, 10 bps, simulator.

Pre-registered pass bar (all four passed, 2026-12-02; research/sandbox/r14/REPORT.md, medians over all 21 rebalance days):
  (a) 2002-18 Sharpe >= prod + 0.03 and CAGR >= prod   (0.825 vs 0.727; 11.71% vs 10.76%)
  (b) 2019-26 Sharpe >= prod - 0.03 and CAGR >= prod - 0.5 pp   (0.798 vs 0.811; 14.13% vs 13.68%)
  (c) 2002-18 max drawdown not worse than production   (-20.3% vs -33.0%)
  (d) US long history: Sharpe >= production in 1974-98 and 1999-2018   (0.581 vs 0.555; 0.585 vs 0.551)
Caveats (why it is a paper-trade candidate, not adopted): it was shaped by an earlier version's 2023-25 failure, so
2019-26 is not an independent test; the fast-exit part's mechanism was not supported historically; the gain is lumpy
(2008, 2016, 2019 good; 2001-02, 2020 in the ETF run, 2025 bad); the excess bond premium is a model estimate that may
have been revised since, so live results can differ.
This script reproduces the ETF part at rebalance offsets 0/5/10/15 (plus the 4-tranche NAV average) and the long
history; rerunning it is not a new trial.

Run:  python research/scripts/recession_rule_test.py
Out:  research/results/recession_rule_insample.png, recession_rule_holdout.png, recession_rule_long_history.png
      research/tables/recession_rule/insample.csv, holdout.csv, tranche.csv, long_history.csv, regimes.csv,
      months_differ.csv
Data: research/data/macro/UNRATE.csv (FRED), research/data/macro/ebp.csv (Federal Reserve, excess bond premium),
      research/data/long_history/us7_monthly.csv (French 6 size/value portfolios + market, 1926-),
      research/data/long_history/ust10_proxy_monthly.csv (10-year Treasury return proxy)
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
DATA = os.path.join(HERE, "..", "data")
TABLES = os.path.join(HERE, "..", "tables", "recession_rule")
RESULTS = os.path.join(HERE, "..", "results")
os.makedirs(TABLES, exist_ok=True)

RAW = S.load_prices()
DI0 = S.get_data()
TB = DI0["tbill_m"]
OFFS = [0, 5, 10, 15]
IS0, IS1 = pd.Timestamp("2002-01-31"), pd.Timestamp("2018-12-31")
HO0, HO1 = pd.Timestamp("2019-01-31"), pd.Timestamp("2026-10-31")
LIVE = pd.Timestamp("2001-01-31")          # rule switched on from here in the ETF test (signals need history)
_DIK = {}


# ---- macro signals (true calendar dates) ----
def _monthly(path, col):
    d = pd.read_csv(path)
    d[d.columns[0]] = pd.to_datetime(d[d.columns[0]])
    s = d.set_index(d.columns[0])[col].astype(float)
    s.index = s.index.to_period("M")
    return s


UNRATE = _monthly(os.path.join(DATA, "macro", "UNRATE.csv"), "UNRATE")
EBP = _monthly(os.path.join(DATA, "macro", "ebp.csv"), "ebp")


def macro_month(td):
    """Latest month whose value is published by date td (month M usable from the 8th of month M+1)."""
    return (pd.Timestamp(td) - pd.Timedelta(days=7)).to_period("M") - 1


def unemployment_rising(td):
    x = UNRATE.loc[:macro_month(td)].iloc[-12:]
    return bool(len(x) == 12 and x.iloc[-1] > x.mean())


def credit_stress(td):
    x = EBP.loc[:macro_month(td)].iloc[-12:]
    return bool(len(x) == 12 and x.iloc[-1] > x.mean())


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


def style_path(DI, ck, k, rule=False, log=None):
    """Copy of S.style_weight_path; rule=False reproduces production; rule=True applies the recession rule."""
    scores = S.composite(DI["monthly"], S.STYLES)
    tot3 = S.mom(DI["monthly"], 0, 3)
    tb3 = (1 + DI["tbill_m"]).rolling(3).apply(np.prod, raw=True) - 1
    out, cur_held = {}, set()
    for t in scores.index:
        row = scores.loc[t].dropna()
        if len(row) < 3:
            continue
        i = ck.index.searchsorted(t, side="right") - 1
        td = RAW.index[max(i - k, 0)]                       # true calendar date of this formation
        live = rule and t >= LIVE
        rising = live and unemployment_rising(td)
        stress = live and credit_stress(td)
        recession = rising and stress
        tb12, tb6 = DI["tbill12"].get(t, np.nan), DI["tbill6"].get(t, np.nan)
        passing = set()
        for a in row.index:
            p12 = (not np.isnan(tb12)) and (DI["tot12"].loc[t, a] > tb12)
            p6 = (not np.isnan(tb6)) and (DI["tot6"].loc[t, a] > tb6)
            ok = p12 or p6
            if recession:                                    # faster exit: also need 3m return > 3m T-bill
                ok = ok and (not np.isnan(tb3.get(t, np.nan))) and tot3.loc[t, a] > tb3[t]
            if ok:
                passing.add(a)
        ranked = row.rank(ascending=False)
        entry = {a for a in row.index if ranked[a] <= S.STYLE_K and a in passing}
        hold = {a for a in row.index if ranked[a] <= S.STYLE_K + S.STYLE_BUFFER and a in passing}
        held = sorted((cur_held & hold) | entry, key=lambda a: ranked[a])[:S.STYLE_K]
        if live and not held and not rising:                 # benign unemployment: no exit
            held = [row.idxmax()]
        w = (pd.Series(1.0 / S.STYLE_K, index=held, dtype=float) if held else pd.Series(dtype=float))
        def_wt = 1.0 - float(w.sum())
        if def_wt > 1e-9:
            d = S.pick_defensive(DI, t)
            w[d] = w.get(d, 0.0) + def_wt
        out[t] = w
        cur_held = set(held)
        if log is not None and live:
            log[t] = dict(unemployment_rising=rising, credit_stress=stress,
                          regime="recession (fast exit)" if recession else ("unemployment rising, credit calm" if rising else "benign (no exit)"),
                          holding=max(w.index, key=lambda c: w[c]))
    return out


def run(ps, ps_prod, di, ck):
    """Full book: 65% style path ps + 35% sector sleeve built on the production style path."""
    p6 = S.sector_weight_path(di, ps_prod)
    w = S.combine_paths([(ps, S.W_STYLE), (p6, S.W_SECTOR)])
    tl = S.latest_formation(di, ps_prod, p6)
    w = {t: x for t, x in w.items() if t <= tl}
    _, st = S.simulate(w, di)
    nav = st["nav"].copy()
    nav.index = RAW.index[ck.index.get_indexer(nav.index)]
    return nav.resample("ME").last().pct_change().dropna()


def mx(r):
    e = (1 + r).cumprod()
    return (e / e.cummax() - 1).min()


VARS = ["Production", "Recession rule"]
res, regimes, paths0 = {}, {}, {}
for k in OFFS:
    print(f"[offset {k}] running ...", flush=True)
    di, ck = di_k(k)
    prod = style_path(di, ck, k, rule=False)
    lg = {} if k == 0 else None
    rule = style_path(di, ck, k, rule=True, log=lg)
    res["Production", k] = run(prod, prod, di, ck)
    res["Recession rule", k] = run(rule, prod, di, ck)
    if k == 0:
        regimes, paths0 = lg, {"Production": prod, "Recession rule": rule}

ref = S.style_weight_path(DI0)
same = all(set(ref[t].index) == set(paths0["Production"][t].index) for t in ref)
prod_full, _ = S.build_strategy(DI=DI0)
j = res["Production", 0].index.intersection(prod_full.index)
print("  production style path copy == S.style_weight_path:", same)
print("  production offset-0 vs build_strategy, max abs diff:", float((res["Production", 0][j] - prod_full[j]).abs().max()))


def table(a, b, label):
    rows = []
    for n in VARS:
        rs = [res[n, k].loc[a:b] for k in OFFS]
        ms = [S.metrics(r, rf=TB) for r in rs]
        rows.append(dict(period=label, variant=n, months=len(rs[0]), sharpe=np.mean([m["sharpe"] for m in ms]),
                         cagr=np.mean([m["ann_ret"] for m in ms]), max_dd=np.mean([mx(r) for r in rs]),
                         sharpe_by_offset=" ".join(f"{m['sharpe']:.3f}" for m in ms),
                         cagr_by_offset=" ".join(f"{m['ann_ret']:.2%}" for m in ms)))
    print("\n" + "=" * 96)
    print(f"{label}  -- mean over 4 rebalance offsets (the pre-registered bar used medians over all 21)")
    print("=" * 96)
    print(f"  {'variant':<18}{'Sharpe':>8}{'CAGR':>9}{'MaxDD':>9}   Sharpe by offset")
    for r in rows:
        print(f"  {r['variant']:<18}{r['sharpe']:>8.3f}{r['cagr']:>9.2%}{r['max_dd']:>9.1%}   {r['sharpe_by_offset']}")
    return pd.DataFrame(rows)


table(IS0, IS1, "IN-SAMPLE 2002-2018").to_csv(os.path.join(TABLES, "insample.csv"), index=False)
table(HO0, HO1, "HOLDOUT 2019-01..2026-10").to_csv(os.path.join(TABLES, "holdout.csv"), index=False)


def tranche(n, a, b):
    navs = [(1 + res[n, k].loc[a:b]).cumprod() for k in OFFS]
    nav = pd.concat(navs, axis=1).dropna().mean(axis=1)
    return nav.pct_change().fillna(nav.iloc[0] - 1)


tr = []
for lab, (a, b) in {"IN-SAMPLE 2002-2018": (IS0, IS1), "HOLDOUT 2019-01..2026-10": (HO0, HO1), "FULL 2002-01..2026-10": (IS0, HO1)}.items():
    for n in VARS:
        r = tranche(n, a, b); m = S.metrics(r, rf=TB)
        tr.append(dict(period=lab, variant=n, sharpe=m["sharpe"], cagr=m["ann_ret"], max_dd=mx(r)))
tr = pd.DataFrame(tr); tr.to_csv(os.path.join(TABLES, "tranche.csv"), index=False)
print("\n4 weekly tranches (offsets 0/5/10/15, NAV-averaged):")
print(tr.to_string(index=False, formatters={"sharpe": "{:.3f}".format, "cagr": "{:.2%}".format, "max_dd": "{:.1%}".format}))

rg = pd.DataFrame(regimes).T; rg.index.name = "formation"; rg.to_csv(os.path.join(TABLES, "regimes.csv"))
m0, ts = DI0["monthly"], sorted(paths0["Production"])
diff = []
for i, t in enumerate(ts[:-1]):
    p, q = paths0["Production"][t], paths0["Recession rule"][t]
    if set(p.index) == set(q.index) or t < LIVE:
        continue
    n = ts[i + 1]
    def ret(w):
        a = max(w.index, key=lambda c: w[c]); return a, (TB.get(n, 0.0) if a == "CASH" else m0.loc[n, a])
    (ap, rp), (aq, rq) = ret(p), ret(q)
    diff.append(dict(formed=t.strftime("%Y-%m"), held_month=n.strftime("%Y-%m"), regime=regimes[t]["regime"],
                     production_holds=ap, rule_holds=aq, production_return=rp, rule_return=rq, difference=rq - rp))
pd.DataFrame(diff).to_csv(os.path.join(TABLES, "months_differ.csv"), index=False)
print(f"\nMonths the rule holds something different (offset 0): {len(diff)} -> tables/recession_rule/months_differ.csv")


# ---- charts: growth, drawdown, regime strip (rebalance offset 0) ----
def growth(x):
    """Growth of $1 starting at 1.0 at the end of the month BEFORE the first return, so every line starts at $1."""
    eq = (1 + x).cumprod()
    return pd.concat([pd.Series([1.0], index=[x.index[0] - pd.offsets.MonthEnd(1)]), eq])


def chart(a, b, title, fname):
    spy = DI0["monthly"]["SPY"].loc[a:b]
    agg = DI0["monthly"]["AGG"].where(DI0["monthly"]["AGG"].notna(), DI0["tbill_m"])
    bal = (0.6 * DI0["monthly"]["SPY"] + 0.4 * agg).dropna().loc[a:b]
    fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(13, 11), gridspec_kw={"height_ratios": [2.2, 1, 0.45]})
    for label, x, c, lw in [("Production", res["Production", 0].loc[a:b], "#1f77b4", 2.4),
                            ("Recession rule", res["Recession rule", 0].loc[a:b], "#2ca02c", 2.0),
                            ("SPY", spy, "#d62728", 1.2), ("60/40", bal, "#ff7f0e", 1.2)]:
        ax1.plot(growth(x), label=label, color=c, lw=lw)
    ax1.set_yscale("log")
    ax1.set_title(title + "\n(net 10 bps; rebalance offset 0 of 4, single offset; the tables average over 4)")
    ax1.set_ylabel("Growth of $1"); ax1.legend(loc="upper left"); ax1.grid(alpha=0.3)
    for label, x, c in [("Production", res["Production", 0].loc[a:b], "#b0b0b0"),
                        ("Recession rule", res["Recession rule", 0].loc[a:b], "#2ca02c")]:
        eq = growth(x); dd = eq / eq.cummax() - 1
        if label == "Production":
            ax2.fill_between(eq.index, dd, 0, color=c, alpha=0.7, label=label)
        else:
            ax2.plot(eq.index, dd, color=c, lw=1.8, label=label)
    ax2.set_title("Drawdown: production (grey area) vs recession rule (line); rebalance offset 0 of 4")
    ax2.legend(loc="lower left"); ax2.grid(alpha=0.3)
    ax2.yaxis.set_major_formatter(mtick.FuncFormatter(lambda v, _: f"{v:.0%}"))
    col = {"recession (fast exit)": "#d62728", "unemployment rising, credit calm": "#ff7f0e", "benign (no exit)": "#d9d9d9"}
    for t, r in rg.loc[a - pd.offsets.MonthEnd(1):b].iterrows():
        ax3.axvspan(t, t + pd.offsets.MonthEnd(1), color=col[r["regime"]], lw=0)
    ax3.set_yticks([]); ax3.set_xlim(ax1.get_xlim())
    ax3.set_title("Regime each month: red = recession (fast exit), orange = unemployment rising but credit calm "
                  "(production), grey = benign (no exit)")
    plt.tight_layout()
    out = os.path.join(RESULTS, fname)
    plt.savefig(out, dpi=150)
    plt.close(fig)
    print(f"Saved -> {out}")


chart(IS0, IS1, "Recession rule vs production -- IN-SAMPLE 2002-2018 (style sleeve rule; full strategy)",
      "recession_rule_insample.png")
chart(HO0, HO1, "Recession rule vs production -- HOLDOUT 2019-01 to 2026-10 (style sleeve rule; full strategy)",
      "recession_rule_holdout.png")


# ---- US long history 1974-2026: 65% style sleeve only, French size/value portfolios + market, monthly ----
u = pd.read_csv(os.path.join(DATA, "long_history", "us7_monthly.csv"), index_col=0, parse_dates=True)
u.index = u.index + pd.offsets.MonthEnd(0)
u = u.loc[:"2026-09-30"]
rf = u.pop("RF"); r7 = u
px = pd.read_csv(os.path.join(DATA, "long_history", "ust10_proxy_monthly.csv"), index_col=0, parse_dates=True)["UST10_proxy_dgs10"]
px.index = px.index + pd.offsets.MonthEnd(0); px = px.reindex(r7.index)


def cum(x, h): return (1 + x).rolling(h).apply(np.prod, raw=True) - 1


rf12, rf6, rf3, px12 = cum(rf, 12), cum(rf, 6), cum(rf, 3), cum(px, 12)
sc = S.composite(r7, list(r7.columns))
el = S.mom(r7, 0, 12).gt(rf12, axis=0) | S.mom(r7, 0, 6).gt(rf6, axis=0)
p3 = S.mom(r7, 0, 3).gt(rf3, axis=0)
L0 = pd.Timestamp("1974-02-28")
rising = pd.Series({t: unemployment_rising(t) if t >= L0 else False for t in r7.index})
stress = pd.Series({t: credit_stress(t) if t >= L0 else False for t in r7.index})


def pick_path(score, eligible):
    """Top-1 with production incumbency buffer (enter at rank 1, hold while rank <= 2), eligible = passes hurdle."""
    out, cur = {}, None
    for t in score.index:
        row = score.loc[t].dropna()
        if len(row) < 3:
            continue
        rk = row.rank(ascending=False); ok = {a for a in row.index if bool(eligible.loc[t, a])}
        entry = [a for a in row.index if rk[a] <= 1 and a in ok]
        hold = {a for a in row.index if rk[a] <= 2 and a in ok}
        cand = sorted(set(([cur] if cur in hold else []) + entry), key=lambda a: rk[a])
        cur = cand[0] if cand else None; out[t] = cur
    return pd.Series(out, dtype=object)


rec_mask = pd.DataFrame(np.repeat((rising & stress).values[:, None], el.shape[1], axis=1), index=el.index, columns=el.columns)
lp_prod = pick_path(sc, el)
lp_rule = pick_path(sc, el.where(~rec_mask, el & p3))
top = sc.idxmax(axis=1)
fr, rff, pxf = r7.shift(-1), rf.shift(-1), px.shift(-1)


def sleeve(rule):
    out, prev = {}, None
    for t in r7.loc[L0:"2026-08-31"].index:
        a = (lp_rule if rule else lp_prod).get(t)
        if rule and a is None and not rising[t]:
            a = top.get(t)
        if a is None:
            a = "UST" if (pd.notna(px12.get(t)) and px12[t] > rf12[t]) else "RF"
        r_ = fr.loc[t, a] if a in r7.columns else (pxf[t] if a == "UST" else rff[t])
        if pd.isna(r_):
            continue
        out[t] = r_ - (0.0 if prev is None or prev == a else 0.002); prev = a   # 10 bps x 2 per full switch
    s = pd.Series(out); s.index += pd.offsets.MonthEnd(1)
    return s


LH = {"Production": sleeve(False), "Recession rule": sleeve(True)}
rfe = rff.copy(); rfe.index += pd.offsets.MonthEnd(1)
lrows = []
for lab, (a, b) in {"1974-1998": ("1974-03-31", "1998-12-31"), "1999-2018": ("1999-01-31", "2018-12-31"),
                    "2019-2026": ("2019-01-31", "2026-09-30"), "1974-2026": ("1974-03-31", "2026-09-30")}.items():
    for n, s in LH.items():
        x = s.loc[a:b]; ex = (x - rfe.reindex(x.index)).dropna()
        lrows.append(dict(period=lab, variant=n, cagr=(1 + x).prod() ** (12 / len(x)) - 1, sharpe=ex.mean() / ex.std() * np.sqrt(12), max_dd=mx(x)))
lt = pd.DataFrame(lrows); lt.to_csv(os.path.join(TABLES, "long_history.csv"), index=False)
print("\nUS LONG HISTORY (65% style sleeve only, French size/value + market, monthly):")
print(lt.to_string(index=False, formatters={"sharpe": "{:.3f}".format, "cagr": "{:.2%}".format, "max_dd": "{:.1%}".format}))

fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(13, 11), gridspec_kw={"height_ratios": [2.2, 1, 0.45]})
for n, c, lw in [("Production", "#1f77b4", 2.2), ("Recession rule", "#2ca02c", 1.8)]:
    eq = growth(LH[n])
    ax1.plot(eq, label=f"{n} (${eq.iloc[-1]:,.0f})", color=c, lw=lw)
    dd = eq / eq.cummax() - 1
    if n == "Production":
        ax2.fill_between(eq.index, dd, 0, color="#b0b0b0", alpha=0.7, label=n)
    else:
        ax2.plot(eq.index, dd, color=c, lw=1.5, label=n)
ax1.set_yscale("log")
ax1.set_title("Recession rule vs production -- US LONG HISTORY 1974-2026 (65% style sleeve only; French size/value "
              "portfolios + market stand in for the 7 ETFs)\n(monthly, 20 bps per full switch; starts 1974 because the "
              "excess bond premium starts 1973)")
ax1.set_ylabel("Growth of $1"); ax1.legend(loc="upper left"); ax1.grid(alpha=0.3)
ax2.set_title("Drawdown: production (grey area) vs recession rule (line)")
ax2.legend(loc="lower left"); ax2.grid(alpha=0.3)
ax2.yaxis.set_major_formatter(mtick.FuncFormatter(lambda v, _: f"{v:.0%}"))
for t in r7.loc[L0:"2026-09-30"].index:
    c = "#d62728" if (rising[t] and stress[t]) else ("#ff7f0e" if rising[t] else "#d9d9d9")
    ax3.axvspan(t, t + pd.offsets.MonthEnd(1), color=c, lw=0)
ax3.set_yticks([]); ax3.set_xlim(ax1.get_xlim())
ax3.set_title("Regime each month: red = recession (fast exit), orange = unemployment rising but credit calm "
              "(production), grey = benign (no exit)")
plt.tight_layout()
out = os.path.join(RESULTS, "recession_rule_long_history.png")
plt.savefig(out, dpi=150); plt.close(fig)
print(f"Saved -> {out}")
