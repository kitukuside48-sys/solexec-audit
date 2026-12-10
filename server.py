#!/usr/bin/env python3
"""SolExec Audit server. Python stdlib only.

Modes:
  - Demo (default): serves the bundled real-data snapshot in data/fixtures.json
    (captured from the CoinGecko API), so judges can run it with no key.
  - Live: set COINGECKO_API_KEY in the environment; any Solana wallet address
    can then be audited against live CoinGecko Analyst endpoints.
The key is read from the environment only and never logged or returned.
"""
import json
import os
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import engine

ROOT = os.path.dirname(os.path.abspath(__file__))
FIXTURES = json.load(open(os.path.join(ROOT, "data", "fixtures.json")))
API_BASE = "https://pro-api.coingecko.com/api/v3"
API_KEY = os.environ.get("COINGECKO_API_KEY", "")


def cg_get(path, params=None):
    url = API_BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={
        "Accept": "application/json", "x-cg-pro-api-key": API_KEY})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def live_audit(address):
    trades = [x["attributes"] for x in
              cg_get(f"/onchain/networks/solana/wallets/{address}/trades",
                     {"page": 1}).get("data", [])]
    pnl = cg_get(f"/onchain/wallets/{address}/pnl",
                 {"networks": "solana"})["data"]["attributes"]
    windows = {}
    for t in trades[:40]:
        c = engine._ts(t["block_timestamp"])
        key = engine.window_key(t["pool_address"], c)
        if key in windows:
            continue
        rows = cg_get(
            f"/onchain/networks/solana/pools/{t['pool_address']}/trades/range",
            {"from": c - 60, "to": c + 60}).get("data", [])
        windows[key] = [x["attributes"] for x in rows]
    return engine.audit_wallet(trades, windows, pnl)


def live_pools(mint):
    pools = []
    for p in cg_get(f"/onchain/networks/solana/tokens/{mint}/pools",
                    {"page": 1}).get("data", []):
        a = p["attributes"]
        reserve = engine._f(a.get("reserve_in_usd"))
        if 10_000 < reserve < 5e7:
            pools.append({"address": a["address"], "name": a.get("name"),
                          "reserve_in_usd": reserve,
                          "dex": p["relationships"]["dex"]["data"]["id"]})
    return sorted(pools, key=lambda x: -x["reserve_in_usd"])[:5]


class Handler(BaseHTTPRequestHandler):
    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/":
                body = open(os.path.join(ROOT, "public", "index.html"), "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/api/examples":
                self._json({
                    "live_mode": bool(API_KEY),
                    "captured_at": FIXTURES["captured_at"],
                    "examples": [{"label": w["label"], "address": w["address"]}
                                 for w in FIXTURES["wallets"]],
                    "presets": FIXTURES["presets"],
                })
            elif u.path == "/api/audit":
                address = (q.get("address") or [""])[0].strip()
                for w in FIXTURES["wallets"]:
                    if w["address"] == address:
                        result = engine.audit_wallet(w["trades"], w["vwap_windows"], w["pnl"])
                        result["mode"] = "demo snapshot"
                        result["address"] = address
                        return self._json(result)
                if not API_KEY:
                    return self._json({"error": "Live audit needs COINGECKO_API_KEY "
                                        "in the server environment; demo wallets work without it."}, 400)
                result = live_audit(address)
                result["mode"] = "live"
                result["address"] = address
                self._json(result)
            elif u.path == "/api/impact":
                amount = float((q.get("amount") or ["0"])[0])
                reserve = float((q.get("reserve") or ["0"])[0])
                mint = (q.get("mint") or [""])[0].strip()
                pool = None
                if mint and API_KEY:
                    pools = live_pools(mint)
                    if pools:
                        pool = pools[0]
                        reserve = pool["reserve_in_usd"]
                result = engine.price_impact(amount, reserve)
                if not result:
                    return self._json({"error": "amount and reserve must be positive"}, 400)
                result["pool"] = pool
                self._json(result)
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:  # surfaced to the UI, never with the key
            self._json({"error": f"{type(e).__name__}: {e}"}, 502)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8788"))
    print(f"SolExec Audit on http://0.0.0.0:{port} "
          f"({'live' if API_KEY else 'demo snapshot'} mode)")
    ThreadingHTTPServer(("", port), Handler).serve_forever()
