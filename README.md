# SolExec Audit — Solana execution quality & hidden slippage auditor

Most Solana traders watch book PnL and never see what slippage, thin pools and
bad timing quietly took. SolExec Audit replays a wallet's swaps and measures
the **hidden execution cost** of each one against the same pool's
volume-weighted price in the same minute — then, before the next trade,
estimates position impact and suggests how to split the order.

Built for the CoinGecko × Superteam **Long Tail** hackathon, Trading &
Financial Markets track. Numbers first, formula public, risk visible.
No profit claims: this is an audit tool, not a signal.

![Wallet audit](screenshots/1-wallet-audit.png)
![Impact calculator](screenshots/2-impact-calculator.png)

## Run it

Python 3.10+ standard library only — nothing to install.

```bash
python3 server.py
# open http://127.0.0.1:8788
```

Out of the box it runs in **demo mode** on a bundled snapshot of real
CoinGecko API data (`data/fixtures.json`, captured 2026-12-10): three real
Solana wallets with sane PnL, one click each, no login, no key.

For **live mode** (audit any wallet), provide your own key via environment:

```bash
cp .env.example .env   # then set COINGECKO_API_KEY in your shell env
COINGECKO_API_KEY=<your key> python3 server.py
```

Tests: `python3 -m unittest test_engine -v`

## What it does

1. **Per-swap execution audit.** For each of the wallet's latest 100 swaps,
   the first 40 are benchmarked: executed price of the received token versus
   the same pool's VWAP over a ±60 second window (other trades only).
   Output per trade: slippage in basis points, hidden cost in USD, window
   trade count, and a Solscan link to the transaction.
2. **Execution health summary.** Total volume, benchmarked volume, adverse
   hidden cost (and bps of benchmarked volume), net cost versus VWAP, book
   PnL, cost by DEX, and volume by hour (UTC).
3. **Pre-trade impact calculator.** Pick a token pool (SOL, USDC, BONK
   presets from live reserves, or any mint in live mode), enter an amount,
   get estimated price impact, estimated cost, and a split suggestion to
   keep each slice under 0.5% / 1% impact.

### Formula (public, deterministic)

```
exec_price   = volume_in_usd / to_token_amount
vwap         = sum(volume_in_usd) / sum(received-token amount)
               over other trades in the same pool within +/-60s
slippage_bps = (exec_price - vwap) / vwap * 10_000   (positive = paid above VWAP)
cost_usd     = (exec_price - vwap) * to_token_amount
```

Trades with no comparable pool trades in the window are labelled
"no benchmark" and excluded from cost totals — never estimated.

### Risk honesty

- **PnL sanity filter.** Bot/MEV wallets return absurd PnL aggregates from
  the API (we observed realized PnL in the tens of millions on wallets with
  a few thousand dollars of volume). Aggregates beyond |PnL| > $1,000,000 or
  > 5,000 distinct tokens are withheld with an explanation; the execution
  audit itself is unaffected.
- **Impact model disclosed.** Constant-product approximation with
  depth = reserve/2. Concentrated-liquidity pools differ; it is a risk
  gauge, not a quote.
- **Snapshot labelled.** Demo data carries its capture timestamp in the UI
  and API response; live mode is labelled as live.

## How CoinGecko API is used

CoinGecko Analyst data is the product, not a decoration:

- `GET /onchain/networks/solana/wallets/{address}/trades` — the wallet's
  swaps with pool, DEX, kind, tx hash, both token amounts and USD prices.
  Verified live 2026-12-10: `from`/`to` must be paired (single-sided is
  HTTP 400), the window cannot exceed 30 days (31 days is HTTP 400), omitting
  both returns the last 7 days, and pagination is via `meta.next_cursor`.
  Each trade carries `is_anomalous`; flagged trades are highlighted in the
  UI, excluded from cost totals, and never used as VWAP benchmark input.
- `GET /onchain/networks/solana/pools/{pool}/trades/range?from&to` — pool
  trades in the ±60s window around each swap, the VWAP benchmark source.
- `GET /onchain/wallets/{address}/pnl?networks=solana` — realized /
  unrealized PnL shown next to execution cost (after the sanity filter).
- `GET /onchain/networks/solana/tokens/{mint}/pools` — pool reserves behind
  the impact calculator.

Data by [CoinGecko API](https://www.coingecko.com/en/api), attributed in the
UI footer and screenshots. The API key is read from the environment only,
never committed, logged, or returned to the browser.

## How Solana is used

Everything audited is Solana onchain activity: swaps across Raydium, Orca
and other Solana DEXes, identified by pool address and transaction hash,
with per-trade drill-down to Solscan. The impact calculator works on live
Solana pool reserves. Wallet connection is read-only by design — the tool
never asks for a signature, because an auditor should not need custody.

## Verified numbers (demo snapshot, 2026-12-10)

| Example wallet | Trades | Benchmarked | Volume | Adverse cost | Net vs VWAP |
|---|---|---|---|---|---|
| Active Raydium trader `Jn9fkJcm…` | 100 | 40 | $23,230.10 | $5.0349 (5.52 bps) | −$1.1586 |
| Small retail swapper `6vsQbHpa…` | 100 | 32 | $559.43 | $0.0777 (4.81 bps) | +$0.0415 |
| Second active trader `2fcY9Umy…` | 100 | 40 | $22,978.49 | $5.1257 (5.68 bps) | −$2.2290 |

Impact example: a $5,000 BONK buy into the Bonk/USDC pool
(reserve ≈ $186k) estimates 5.09% impact ≈ $254.53, suggesting 11 slices
to stay under 0.5% each; the same $5,000 into SOL/USDC
(reserve ≈ $14.6M) estimates 0.068%.

## Layout

- `engine.py` — audit math, PnL sanity filter, impact model (pure, tested)
- `server.py` — stdlib HTTP server, demo + live modes
- `public/index.html` — single-page UI
- `data/fixtures.json` — real-data snapshot for keyless demo
- `test_engine.py` — unit tests over the snapshot and models
- `screenshots/` — report and calculator captures

Not financial advice.
