"""SolExec Audit engine.

Execution-cost model (public, deterministic):
  For each wallet swap, the executed price of the received token is
      exec_price = volume_in_usd / to_token_amount
  The benchmark is the volume-weighted average price (VWAP) of the same
  received token in the same pool over a +/-60 second window around the
  trade, computed from every other trade in that window:
      vwap = sum(volume_in_usd) / sum(amount of received token)
  Slippage (basis points, positive = paid above the window VWAP):
      slippage_bps = (exec_price - vwap) / vwap * 10_000
  Hidden cost in USD:
      cost_usd = (exec_price - vwap) * to_token_amount
  Trades whose window has no comparable trades are reported as
  "no benchmark" and excluded from cost totals (never guessed).
  Trades CoinGecko flags is_anomalous (verified field name 2026-12-10;
  wallet trades from/to must be paired, window <= 30 days, pagination via
  meta.next_cursor) are highlighted, excluded from cost totals, and never
  used as VWAP benchmark input.
"""
import datetime
from collections import defaultdict

PNL_ABS_LIMIT = 1_000_000      # USD; beyond this the wallet is treated as bot/MEV noise
PNL_TOKEN_LIMIT = 5_000        # distinct tokens; beyond this PnL aggregates are unreliable


def _ts(iso):
    return int(datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def window_key(pool_address, epoch):
    return f"{pool_address}|{epoch // 120}"


def vwap_for(trade, window_trades):
    """VWAP of the received token from other trades in the window."""
    token = trade["to_token_address"]
    own = trade["tx_hash"]
    vol = amt = 0.0
    n = 0
    for r in window_trades:
        if r.get("tx_hash") == own or r.get("is_anomalous"):
            continue
        if r.get("to_token_address") == token:
            a = _f(r.get("to_token_amount"))
        elif r.get("from_token_address") == token:
            a = _f(r.get("from_token_amount"))
        else:
            continue
        if a <= 0:
            continue
        vol += _f(r.get("volume_in_usd"))
        amt += a
        n += 1
    if amt <= 0 or n == 0:
        return None, 0
    return vol / amt, n


def audit_wallet(trades, vwap_windows, pnl=None, max_audited=40):
    rows = []
    for i, t in enumerate(trades):
        vol = _f(t.get("volume_in_usd"))
        to_amt = _f(t.get("to_token_amount"))
        row = {
            "tx_hash": t.get("tx_hash"),
            "time": t.get("block_timestamp"),
            "dex": t.get("pool_dex") or "unknown",
            "pool": t.get("pool_address"),
            "kind": t.get("kind"),
            "volume_usd": round(vol, 4),
            "from_token": t.get("from_token_address"),
            "to_token": t.get("to_token_address"),
            "benchmarked": False,
            "is_anomalous": bool(t.get("is_anomalous")),
        }
        if i < max_audited and to_amt > 0 and not row["is_anomalous"]:
            key = window_key(t["pool_address"], _ts(t["block_timestamp"]))
            vwap, n = vwap_for(t, vwap_windows.get(key, []))
            if vwap and vwap > 0:
                exec_price = vol / to_amt
                row.update({
                    "benchmarked": True,
                    "exec_price": exec_price,
                    "vwap": vwap,
                    "window_trades": n,
                    "slippage_bps": round((exec_price - vwap) / vwap * 10_000, 2),
                    "cost_usd": round((exec_price - vwap) * to_amt, 4),
                })
        rows.append(row)

    bench = [r for r in rows if r["benchmarked"]]
    total_volume = sum(r["volume_usd"] for r in rows)
    bench_volume = sum(r["volume_usd"] for r in bench)
    net_cost = sum(r["cost_usd"] for r in bench)
    adverse_cost = sum(r["cost_usd"] for r in bench if r["cost_usd"] > 0)

    by_dex = defaultdict(lambda: {"trades": 0, "volume_usd": 0.0, "cost_usd": 0.0, "benchmarked": 0})
    by_hour = defaultdict(lambda: {"trades": 0, "volume_usd": 0.0, "cost_usd": 0.0})
    for r in rows:
        d = by_dex[r["dex"]]
        d["trades"] += 1
        d["volume_usd"] += r["volume_usd"]
        if r["benchmarked"]:
            d["benchmarked"] += 1
            d["cost_usd"] += r["cost_usd"]
        hour = int(r["time"][11:13]) if r["time"] and len(r["time"]) > 13 else 0
        h = by_hour[hour]
        h["trades"] += 1
        h["volume_usd"] += r["volume_usd"]
        if r["benchmarked"]:
            h["cost_usd"] += r["cost_usd"]

    return {
        "summary": {
            "trades": len(rows),
            "total_volume_usd": round(total_volume, 2),
            "benchmarked_trades": len(bench),
            "anomalous_trades": sum(1 for r in rows if r["is_anomalous"]),
            "anomalous_volume_usd": round(sum(r["volume_usd"] for r in rows
                                              if r["is_anomalous"]), 2),
            "benchmarked_volume_usd": round(bench_volume, 2),
            "net_hidden_cost_usd": round(net_cost, 4),
            "adverse_cost_usd": round(adverse_cost, 4),
            "adverse_bps_of_benchmarked_volume":
                round(adverse_cost / bench_volume * 10_000, 2) if bench_volume else None,
            "worst_trade": max(bench, key=lambda r: r["cost_usd"], default=None),
            "pnl": sanity_filter_pnl(pnl),
        },
        "by_dex": {k: {kk: (round(vv, 4) if isinstance(vv, float) else vv)
                       for kk, vv in v.items()} for k, v in sorted(by_dex.items())},
        "by_hour_utc": {str(k): {kk: (round(vv, 4) if isinstance(vv, float) else vv)
                                 for kk, vv in v.items()} for k, v in sorted(by_hour.items())},
        "trades": rows,
        "formula": ("exec_price = volume_in_usd / to_token_amount; "
                    "vwap = sum(volume_in_usd)/sum(received amount) over other trades "
                    "in the same pool within +/-60s; "
                    "slippage_bps = (exec_price-vwap)/vwap*10000; "
                    "cost_usd = (exec_price-vwap)*to_token_amount"),
    }


def sanity_filter_pnl(pnl):
    """Bot/MEV wallets return absurd PnL aggregates; never display them raw."""
    if not pnl:
        return None
    realized = _f(pnl.get("total_realized_pnl_usd"))
    unrealized = _f(pnl.get("total_unrealized_pnl_usd"))
    tokens = int(_f(pnl.get("total_tokens")))
    if abs(realized) > PNL_ABS_LIMIT or abs(unrealized) > PNL_ABS_LIMIT or tokens > PNL_TOKEN_LIMIT:
        return {"reliable": False,
                "note": ("PnL aggregate withheld: values exceed sanity limits "
                         f"(|PnL| > ${PNL_ABS_LIMIT:,} or > {PNL_TOKEN_LIMIT:,} tokens), "
                         "typical of bot/MEV wallets. Execution audit below is unaffected.")}
    return {"reliable": True,
            "realized_pnl_usd": round(realized, 2),
            "unrealized_pnl_usd": round(unrealized, 2),
            "total_tokens": tokens}


def price_impact(amount_usd, reserve_in_usd):
    """Constant-product approximation.

    One side of the pool is approximated as reserve/2. Buying x USD of the
    token moves the price by roughly x / (depth + x). This is a planning
    estimate, not a quote: concentrated-liquidity pools differ.
    """
    if amount_usd <= 0 or reserve_in_usd <= 0:
        return None
    depth = reserve_in_usd / 2
    impact = amount_usd / (depth + amount_usd)
    # splits needed to keep per-trade impact under 0.5% / 1%
    def splits(target):
        n = 1
        while (amount_usd / n) / (depth + amount_usd / n) > target and n < 1000:
            n += 1
        return n
    return {
        "amount_usd": amount_usd,
        "reserve_in_usd": reserve_in_usd,
        "approx_depth_usd": round(depth, 2),
        "estimated_impact_pct": round(impact * 100, 4),
        "estimated_cost_usd": round(amount_usd * impact, 4),
        "splits_for_under_1pct": splits(0.01),
        "splits_for_under_0_5pct": splits(0.005),
        "model": "constant-product approximation, depth = reserve_in_usd/2; planning estimate, not a quote",
    }
