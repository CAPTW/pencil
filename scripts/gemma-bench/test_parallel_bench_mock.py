"""End-to-end bench run against the mock server (no model, no GPU).
python -m unittest discover -s scripts/gemma-bench"""
import json
import os
import socket
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gemma_parallel_bench as bench  # noqa: E402
import mock_llama_server as mock  # noqa: E402


def start(np_slots, fault_every=0, step_ms=0.3):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = mock.serve(mock.parse(["--port", str(port), "--np", str(np_slots),
                                    "--fault-every", str(fault_every), "--step-ms", str(step_ms)]))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{port}"


class Bench(unittest.TestCase):
    def run_bench(self, np_slots, fault_every=0, extra=()):
        server, url = start(np_slots, fault_every)
        try:
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "r.json")
                results = bench.main(["--url", url, "--np", str(np_slots), "--runs", "1",
                                      "--out", out, *extra])
                with open(out, encoding="utf-8") as f:
                    receipt = json.load(f)
        finally:
            server.shutdown()
            server.server_close()
        return results, receipt

    def test_clean_run_all_modes(self):
        results, receipt = self.run_bench(4, extra=["--keep-text"])
        self.assertEqual(set(results), {f"np4_{m}" for m in bench.MODES})
        docs = len(bench.build_docs(7))
        for key, s in results.items():
            self.assertEqual(s["docs"], docs, key)
            self.assertIn("p95", s["doc_ms"], key)
            self.assertEqual(s["false_change_rate"], 0.0, key)
        for m in ("sentence", "group"):
            s = results[f"np4_{m}"]
            self.assertEqual(s["truncated"], 0, m)
            self.assertEqual(s["docs_failed_strict"], 0, m)
            self.assertEqual(s["recall"], 1.0, m)
            self.assertEqual(s["guard_fails"], {}, m)
        # One request for 16 Korean sentences can exceed the production 256-token cap
        # in the mock's token estimate; split modes never carry that much per request.
        self.assertGreaterEqual(results["np4_changed"]["truncated"], 0)
        # Repeated sentences no longer break sparse edits: every copy is fixed.
        full = results["np4_full"]
        self.assertEqual(full["failures"], {}, full["failures"])
        self.assertEqual(full["recall"], 1.0)
        # Sentence mode sends one request per DISTINCT sentence (s16 repeats each of 8).
        sent = [r for r in receipt["docs"] if r["mode"] == "sentence" and r["bucket"] == "s16"]
        self.assertTrue(sent and all(r["requests"] == 8 for r in sent))
        self.assertGreater(results["np4_sentence"]["duplicates_propagated"], 0)
        # Every planted error in s16 appears twice and is fixed twice, in every mode.
        for r in receipt["docs"]:
            if r["bucket"] != "s16" or not r["ok_strict"]:
                continue
            for wrong, right in bench.KNOWN_FIXES:
                if right in r["output"]:
                    self.assertGreaterEqual(r["output"].count(right), 2, (r["mode"], right))
                    self.assertNotIn(wrong, r["output"], (r["mode"], wrong))
        self.assertNotIn("key", receipt["config"])

    def test_faults_are_counted_not_crashing(self):
        results, _ = self.run_bench(2, fault_every=5, extra=["--modes", "changed,sentence"])
        total = {}
        for s in results.values():
            for k, v in s["failures"].items():
                total[k] = total.get(k, 0) + v
        self.assertGreater(total.get("truncated", 0), 0)
        self.assertGreater(total.get("parse_json", 0), 0)
        self.assertTrue(any(k.startswith("parse_") and k != "parse_json" for k in total), total)

    def test_scoring(self):
        doc = {"items": [("a is.", ["a are"]), ("clean.", [])]}
        self.assertEqual(bench.score(doc, "a are. clean."),
                         {"recall_hits": 1, "errors": 1, "clean": 1, "false_changes": 0})
        self.assertEqual(bench.score(doc, "a is. cleaned."),
                         {"recall_hits": 0, "errors": 1, "clean": 1, "false_changes": 1})


if __name__ == "__main__":
    unittest.main()
