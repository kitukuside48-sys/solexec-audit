import json
import os
import unittest

import engine

ROOT = os.path.dirname(os.path.abspath(__file__))
FIX = json.load(open(os.path.join(ROOT, "data", "fixtures.json")))


class AuditTest(unittest.TestCase):
    def test_examples_audit(self):
        for w in FIX["wallets"]:
            r = engine.audit_wallet(w["trades"], w["vwap_windows"], w["pnl"])
            s = r["summary"]
            self.assertEqual(s["trades"], 100)
            self.assertGreater(s["benchmarked_trades"], 0)
            self.assertTrue(s["pnl"]["reliable"])
            for t in r["trades"]:
                if t["benchmarked"]:
                    # cost sign must match slippage sign
                    self.assertTrue(abs(t["cost_usd"]) < 0.0001 or (t["cost_usd"] > 0) == (t["slippage_bps"] > 0))

    def test_anomalous_excluded_and_highlighted(self):
        w = FIX["wallets"][0]
        trades = [dict(t) for t in w["trades"]]
        trades[0]["is_anomalous"] = True
        r = engine.audit_wallet(trades, w["vwap_windows"], w["pnl"])
        self.assertEqual(r["summary"]["anomalous_trades"], 1)
        self.assertTrue(r["trades"][0]["is_anomalous"])
        self.assertFalse(r["trades"][0]["benchmarked"])
        # anomalous window trades never feed the VWAP benchmark
        t = {"tx_hash": "own", "to_token_address": "A"}
        win = [{"tx_hash": "x", "to_token_address": "A",
                "to_token_amount": "10", "volume_in_usd": "100",
                "is_anomalous": True}]
        self.assertEqual(engine.vwap_for(t, win), (None, 0))

    def test_pnl_sanity_filter(self):
        absurd = {"total_realized_pnl_usd": "67383557.5",
                  "total_unrealized_pnl_usd": "-32198289.3",
                  "total_tokens": 1143693}
        self.assertFalse(engine.sanity_filter_pnl(absurd)["reliable"])

    def test_impact(self):
        r = engine.price_impact(5000, 14_626_695)
        self.assertGreater(r["estimated_impact_pct"], 0)
        self.assertLess(r["estimated_impact_pct"], 0.1)
        big = engine.price_impact(500_000, 372_000)
        self.assertGreater(big["estimated_impact_pct"], 50)
        self.assertGreater(big["splits_for_under_0_5pct"], 100)


if __name__ == "__main__":
    unittest.main()
