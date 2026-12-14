#!/usr/bin/env python3
"""Deterministic stand-in for llama-server, for tests only (no model).

Answers /health, /slots and /v1/chat/completions in the four protocols of
sentence_protocol.py by applying gemma_parallel_bench.KNOWN_FIXES. Latency is
simulated as prefill + output_tokens * step_ms, with the step slowing as more
slots decode at once, and at most --np requests are processed concurrently
(the rest queue, like llama-server). --fault-every N injects, in rotation,
a length truncation, non-JSON content and an out-of-range sentence index.

  python mock_llama_server.py --port 18080 --np 4
"""
import argparse
import http.server
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gemma_parallel_bench import KNOWN_FIXES  # noqa: E402


def fix(text):
    for wrong, right in KNOWN_FIXES:
        text = text.replace(wrong, right)
    return text


def answer(prompt, schema):
    payload = json.loads(prompt.rsplit("\n", 1)[1])
    keys = set(schema.get("properties", {}))
    if keys == {"replacement"}:
        new = fix(payload)
        return {"replacement": None if new == payload else new}
    if keys == {"edits"}:
        return {"edits": [[w, r] for w, r in KNOWN_FIXES if w in payload]}
    if keys == {"changes"}:
        return {"changes": [{"i": s["i"], "text": fix(s["text"])} for s in payload["sentences"]
                            if fix(s["text"]) != s["text"]]}
    if keys == {"text"}:
        new = fix(payload["target"])
        return {"text": None if new == payload["target"] else new}
    return {"replacement": None}


def make_handler(cfg):
    lock = threading.Lock()
    state = {"active": 0, "count": 0}
    slots = threading.Semaphore(cfg.np)

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, value):
            data = json.dumps(value, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/health":
                self.send(200, {"status": "ok"})
            elif self.path == "/slots":
                self.send(200, [{"id": i, "is_processing": i < state["active"]} for i in range(cfg.np)])
            else:
                self.send(404, {})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = body["messages"][0]["content"]
            schema = body.get("response_format", {}).get("schema", {})
            with slots:
                with lock:
                    state["active"] += 1
                    state["count"] += 1
                    n = state["count"]
                try:
                    content = json.dumps(answer(prompt, schema), ensure_ascii=False) if schema else "OK"
                    finish = "stop"
                    fault = None
                    if cfg.fault_every and schema and n % cfg.fault_every == 0:
                        fault = ("truncate", "junk", "bad_index")[(n // cfg.fault_every) % 3]
                    if fault == "truncate":
                        content, finish = content[: len(content) // 2], "length"
                    elif fault == "junk":
                        content = "not json"
                    elif fault == "bad_index":
                        content = json.dumps({"changes": [{"i": 999, "text": "x"}]}) if "changes" in schema.get("properties", {}) else "{"
                    prompt_n = max(1, len(prompt.encode()) // 3)
                    out_n = max(1, len(content.encode()) // 3)
                    limit = body.get("max_tokens", 256)
                    if out_n > limit:  # llama-server stops at max_tokens
                        out_n, finish = limit, "length"
                        content = content[: limit * 3]
                    prefill = prompt_n * cfg.prefill_ms
                    step = cfg.step_ms * (1 + cfg.batch_penalty * (state["active"] - 1))
                    time.sleep((prefill + out_n * step) / 1000)
                    self.send(200, {"choices": [{"finish_reason": finish,
                                                 "message": {"role": "assistant", "content": content}}],
                                    "timings": {"prompt_n": prompt_n, "prompt_ms": round(prefill, 2),
                                                "predicted_n": out_n,
                                                "predicted_ms": round(out_n * step, 2), "cache_n": 0}})
                finally:
                    with lock:
                        state["active"] -= 1

    return H


def serve(cfg):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", cfg.port), make_handler(cfg))
    server.daemon_threads = True
    return server


def parse(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--np", type=int, default=4)
    ap.add_argument("--prefill-ms", type=float, default=0.01, help="per prompt token")
    ap.add_argument("--step-ms", type=float, default=0.3, help="per output token, one active slot")
    ap.add_argument("--batch-penalty", type=float, default=0.1, help="extra step cost per extra active slot")
    ap.add_argument("--fault-every", type=int, default=0)
    return ap.parse_args(argv)


if __name__ == "__main__":
    serve(parse()).serve_forever()
