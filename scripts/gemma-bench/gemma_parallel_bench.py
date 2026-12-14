#!/usr/bin/env python3
"""Sentence-parallel / changed-sentences-only latency benchmark for local Gemma.

Question this answers: does splitting a text into sentences, sending them as
concurrent requests to llama-server slots (-np N), and asking the model to
return only the sentences it changed make document latency shorter and,
above all, NARROWER than today's single-slot whole-text request?

Modes (all run on the same synthetic documents, interleaved per document):
  full      production-like single request (replacement, or sparse edits for
            grammar sources over 64 bytes) -- the baseline
  changed   single request, numbered sentences, returns only changed ones
  sentence  one request per distinct sentence, concurrent, neighbours read-only
  group     consecutive groups of --group-size sentences, concurrent, each
            group in changed-only form with one read-only neighbour each side

Per (np, mode) it reports document wall latency p50/p95/p99/max/stdev overall
and per length bucket, output/prompt tokens, decode ms/token under
concurrency, truncations (finish_reason=length), parse failures by reason,
guard failures, correction recall and false-change rate on planted errors,
and VRAM peak per server configuration (nvidia-smi).

Only built-in synthetic text is used; no user document is read or written.
Standard library only. Run guide: README.ko.md next to this file.

  py gemma_parallel_bench.py --server <llama-server.exe> --model <gguf> --np-list 1,2,4,8
  py gemma_parallel_bench.py --url http://127.0.0.1:8080 --key <k> --np 4
"""
import argparse
import concurrent.futures as cf
import json
import os
import random
import shlex
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sentence_protocol as sp  # noqa: E402

MODES = ("full", "changed", "sentence", "group")
LEAN = ["-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "-ub", "256"]

# (sentence, [accepted fix substrings]); an empty list means the sentence is clean.
KO_POOL = [
    ("내일 오전 회의 자료는 오늘 안에 공유해 주세요.", []),
    ("검토가 끝나기 전에는 보고서를 외부로 보내면 안됩니다.", ["안 됩니다"]),
    ("학생들은 저녁 점호 전까지 생활관에 복귀해야 합니다.", []),
    ("예산은 120만 원으로 유지되며 추가 요청은 승인 후에만 가능합니다.", []),
    ("선박 보조보일러의 누설 경보는 운전 조건에 따라 오탐이 발생할수 있습니다.", ["발생할 수"]),
    ("회의록은 금요일 까지 팀 공유 폴더에 올려 주세요.", ["금요일까지"]),
    ("이번 점검에서 문제가 없을 경우 다음 단계로 진행 할 예정입니다.", ["진행할"]),
    ("PDF 파일은 열람 권한이 있는 사람만 확인할 수 있습니다.", []),
]
EN_POOL = [
    ("Please send me the updated report before the meeting tomorrow.", []),
    ("The results is preliminary and must not be published yet.", ["results are"]),
    ("We may need more time, but we cannot move the deadline.", []),
    ("Each student have to return to the dormitory before 22:00.", ["student has"]),
    ("The boiler leak alarm can trigger falsely depending on load conditions.", []),
    ("She don't know whether the shipment arrived on time.", ["doesn't", "does not"]),
    ("There is three open issues in the tracker.", ["There are"]),
    ("The reviewer approved version 2.4 on Monday.", []),
]
# Repeated sentences in s8/s16 documents exercise the "same sentence twice"
# rule: every copy must receive the same correction in every mode.
# Mock server only: how a "perfect" model would fix the planted errors.
KNOWN_FIXES = [("안됩니다", "안 됩니다"), ("발생할수", "발생할 수"), ("금요일 까지", "금요일까지"),
               ("진행 할", "진행할"), ("results is", "results are"), ("student have", "student has"),
               ("don't know", "doesn't know"), ("There is three", "There are three")]
BUCKETS = (("s1", 1), ("s3", 3), ("s8", 8), ("s16", 16))


def build_docs(seed):
    rnd = random.Random(seed)
    docs = []
    for bucket, n in BUCKETS:
        for lang, pool in (("ko", KO_POOL), ("en", EN_POOL)):
            order = pool[:]
            rnd.shuffle(order)
            picks = [order[i % len(order)] for i in range(n)]
            parts = []
            for k, (s, _) in enumerate(picks):
                parts.append(s)
                if k < n - 1:
                    parts.append("\n\n" if n >= 8 and k % 4 == 3 else " ")
            docs.append({"bucket": bucket, "lang": lang, "n": n, "text": "".join(parts),
                         "items": picks})
    return docs


def score(doc, output):
    """Recall on planted errors and false changes on clean sentences (whole-text level)."""
    hits = errors = clean = false_changes = 0
    for sentence, fixes in doc["items"]:
        if fixes:
            errors += 1
            hits += any(f in output for f in fixes)
        else:
            clean += 1
            false_changes += sentence not in output
    return {"recall_hits": hits, "errors": errors, "clean": clean, "false_changes": false_changes}


# ---------------------------------------------------------------- transport

def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def post(url, key, body, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


class Gpu(threading.Thread):
    QUERY = "memory.used,memory.total,utilization.gpu,clocks.sm,pstate"

    def __init__(self, interval=0.25):
        super().__init__(daemon=True)
        self.interval, self.samples, self.stop_flag = interval, [], threading.Event()

    @staticmethod
    def once():
        try:
            out = subprocess.run(["nvidia-smi", f"--query-gpu={Gpu.QUERY}",
                                  "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=5)
            used, total, util, clock, pstate = [x.strip() for x in out.stdout.strip().splitlines()[0].split(",")]
            return {"used": float(used), "total": float(total), "util": float(util),
                    "clock": float(clock), "pstate": pstate}
        except Exception:
            return None

    def run(self):
        while not self.stop_flag.is_set():
            s = self.once()
            if s:
                self.samples.append(s)
            self.stop_flag.wait(self.interval)

    def summary(self, before):
        used = [s["used"] for s in self.samples]
        return {"vram_before_mib": before["used"] if before else None,
                "vram_peak_mib": max(used) if used else None,
                "vram_delta_mib": (max(used) - before["used"]) if used and before else None,
                "vram_total_mib": self.samples[0]["total"] if self.samples else None,
                "util_max": max((s["util"] for s in self.samples), default=None),
                "pstates_seen": sorted({s["pstate"] for s in self.samples})}


class Server:
    """Owns one llama-server process (or wraps --url)."""

    def __init__(self, a, np_slots):
        self.proc, self.args, self.load_s = None, [], None
        if a.url:
            self.base, self.key = a.url.rstrip("/"), a.key
            return
        port, self.key = free_port(), uuid.uuid4().hex
        ctx = max(a.min_ctx, a.ctx_per_slot * np_slots)
        self.args = ["-c", str(ctx), "-ngl", str(a.ngl), "-np", str(np_slots),
                     "--reasoning", "off", "--cache-ram", "0"]
        if a.lean:
            self.args += LEAN
        self.args += shlex.split(a.extra, posix=False)
        cmd = [a.server, "-m", a.model, "--host", "127.0.0.1", "--port", str(port),
               "--offline", "--no-webui"] + self.args
        print("command:", " ".join([cmd[0], "-m", "<model>"] + cmd[3:]), flush=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("LLAMA_")}
        env["LLAMA_API_KEY"] = self.key
        t0 = time.time()
        self.proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.base = f"http://127.0.0.1:{port}"
        self.wait_health(300)
        self.load_s = round(time.time() - t0, 2)

    def wait_health(self, limit):
        end = time.time() + limit
        while time.time() < end:
            if self.proc.poll() is not None:
                raise SystemExit(f"llama-server exited early (code {self.proc.returncode}); "
                                 "check flags with --help")
            try:
                req = urllib.request.Request(self.base + "/health",
                                             headers={"Authorization": f"Bearer {self.key}"})
                with urllib.request.urlopen(req, timeout=1) as r:
                    if r.status == 200:
                        return
            except Exception:
                pass
            time.sleep(0.1)
        raise SystemExit("llama-server did not become healthy in time")

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def complete(server, a, prompt, schema, max_tokens):
    body = {"messages": [{"role": "user", "content": prompt}], "temperature": 0, "seed": 42,
            "max_tokens": max_tokens, "stream": False, "cache_prompt": a.cache_prompt,
            "response_format": {"type": "json_object", "schema": schema}}
    row = {}
    t = time.perf_counter()
    try:
        resp = post(server.base + "/v1/chat/completions", server.key, body, a.timeout)
        row["http_ms"] = round((time.perf_counter() - t) * 1000, 1)
        for k, v in resp.get("timings", {}).items():
            if k in ("prompt_n", "prompt_ms", "predicted_n", "predicted_ms", "cache_n") and isinstance(v, (int, float)):
                row[k] = v
        choice = resp["choices"][0]
        row["finish"] = choice.get("finish_reason")
        row["content"] = choice["message"]["content"]
    except (urllib.error.URLError, TimeoutError, OSError, KeyError, IndexError, ValueError) as e:
        row["error"] = type(e).__name__
        row["http_ms"] = round((time.perf_counter() - t) * 1000, 1)
    return row


# ---------------------------------------------------------------- modes

def run_doc(mode, doc, server, a, pool):
    """Returns a per-document record. Strict = any failed request fails the
    document (today's behaviour). Degraded = failed sentences stay unchanged."""
    text, intent = doc["text"], a.intent
    segments = sp.split_sentences(text)
    sentences = [segments[k][0] for k in sp.sentence_indices(segments)]
    jobs = []  # (ordinals, prompt, schema, max_tokens, kind)
    if mode == "full":
        prompt, schema, kind = sp.full_request(text, intent)
        jobs.append((None, prompt, schema, a.max_tokens, kind))
    elif mode == "changed":
        prompt, schema, kind = sp.changed_request(sentences, intent)
        jobs.append((list(range(len(sentences))), prompt, schema, a.max_tokens, kind))
    elif mode == "sentence":
        # One request per distinct sentence; repeated sentences reuse its answer.
        first = {}
        for k, s in enumerate(sentences):
            if s in first:
                continue
            first[s] = k
            prompt, schema, kind = sp.sentence_request(
                s, intent, sentences[k - 1] if k else "", sentences[k + 1] if k + 1 < len(sentences) else "")
            jobs.append(([k], prompt, schema, a.sentence_max_tokens, kind))
    elif mode == "group":
        for g in sp.groups(len(sentences), a.group_size):
            before = sentences[g[0] - 1:g[0]] if g[0] else []
            after = sentences[g[-1] + 1:g[-1] + 2]
            prompt, schema, kind = sp.changed_request([sentences[k] for k in g], intent, before, after)
            jobs.append((g, prompt, schema, a.max_tokens, kind))
    t = time.perf_counter()
    rows = list(pool.map(lambda j: complete(server, a, j[1], j[2], j[3]), jobs))
    changes, failures, output = {}, {}, None
    for (ordinals, _, _, _, kind), row in zip(jobs, rows):
        reason = None
        if row.get("error"):
            reason = "transport_" + row["error"]
        elif row.get("finish") != "stop":
            reason = "truncated" if row.get("finish") == "length" else "finish_" + str(row.get("finish"))
        else:
            try:
                if kind == "replacement":
                    output = sp.parse_full(row["content"], text)
                elif kind == "edits":
                    output = sp.parse_edits(row["content"], text)
                elif kind == "changes":
                    local = sp.parse_changes(row["content"], [sentences[k] for k in ordinals])
                    changes.update({ordinals[i]: v for i, v in local.items()})
                else:
                    new = sp.parse_sentence(row["content"], sentences[ordinals[0]])
                    if new != sentences[ordinals[0]]:
                        changes[ordinals[0]] = new
            except sp.ProtocolError as e:
                reason = "parse_" + str(e)
        if reason:
            failures[reason] = failures.get(reason, 0) + 1
    propagated = conflicts = 0
    if mode != "full":
        changes, propagated, conflicts = sp.unify_duplicates(sentences, changes)
        output = sp.apply_sentence_changes(segments, changes)
    doc_ms = round((time.perf_counter() - t) * 1000, 1)
    ok_strict = not failures
    guard_fails = []
    if mode == "full":
        if output is not None and output != text:
            guard_fails = sp.guard(text, output, intent)
    else:
        for k, new in changes.items():
            guard_fails += sp.guard(sentences[k], new, intent)
    final = (output if output is not None else text) if mode == "full" else output
    if mode == "full" and not ok_strict:
        final = text  # whole request failed: nothing usable
    rec = {"mode": mode, "bucket": doc["bucket"], "lang": doc["lang"], "n_sent": len(sentences),
           "doc_ms": doc_ms, "requests": len(jobs), "ok_strict": ok_strict, "failures": failures,
           "guard_fails": guard_fails,
           "req_ms": [r.get("http_ms") for r in rows],
           "out_tokens": sum(r.get("predicted_n", 0) for r in rows),
           "max_out_tokens": max((r.get("predicted_n", 0) for r in rows), default=0),
           "prompt_tokens": sum(r.get("prompt_n", 0) for r in rows),
           "decode_ms_per_token": [round(r["predicted_ms"] / r["predicted_n"], 2) for r in rows
                                   if r.get("predicted_n")],
           "changed_sentences": len(changes) if mode != "full" else None,
           "duplicates_propagated": propagated, "duplicate_conflicts": conflicts}
    rec.update(score(doc, final))
    if a.keep_text:
        rec["output"] = final
    return rec


# ---------------------------------------------------------------- summary

def pct(values, p):
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def stats(vals):
    vals = [x for x in vals if x is not None]
    if not vals:
        return {}
    return {"n": len(vals), "p50": pct(vals, 50), "p95": pct(vals, 95), "p99": pct(vals, 99),
            "max": round(max(vals), 1), "spread_p95_p50": round(pct(vals, 95) - pct(vals, 50), 1),
            "stdev": round(statistics.pstdev(vals), 1) if len(vals) > 1 else 0.0}


def summarize(recs):
    out = {"doc_ms": stats([r["doc_ms"] for r in recs]),
           "doc_ms_strict_ok": stats([r["doc_ms"] for r in recs if r["ok_strict"]]),
           "by_bucket": {b: stats([r["doc_ms"] for r in recs if r["bucket"] == b]) for b, _ in BUCKETS},
           "requests_per_doc": stats([r["requests"] for r in recs]),
           "out_tokens_per_doc": stats([r["out_tokens"] for r in recs]),
           "max_out_tokens_per_request": stats([r["max_out_tokens"] for r in recs]),
           "prompt_tokens_per_doc": stats([r["prompt_tokens"] for r in recs]),
           "decode_ms_per_token": stats([x for r in recs for x in r["decode_ms_per_token"]]),
           "docs": len(recs),
           "docs_failed_strict": sum(not r["ok_strict"] for r in recs),
           "failures": {}, "guard_fails": {}}
    for r in recs:
        for k, v in r["failures"].items():
            out["failures"][k] = out["failures"].get(k, 0) + v
        for g in r["guard_fails"]:
            out["guard_fails"][g] = out["guard_fails"].get(g, 0) + 1
    out["duplicates_propagated"] = sum(r["duplicates_propagated"] for r in recs)
    out["duplicate_conflicts"] = sum(r["duplicate_conflicts"] for r in recs)
    errors = sum(r["errors"] for r in recs)
    clean = sum(r["clean"] for r in recs)
    out["truncated"] = out["failures"].get("truncated", 0)
    out["recall"] = round(sum(r["recall_hits"] for r in recs) / errors, 3) if errors else None
    out["false_change_rate"] = round(sum(r["false_changes"] for r in recs) / clean, 3) if clean else None
    return out


def table(results):
    lines = ["np  mode      p50     p95     p99     max   p95-p50  trunc fail recall falsechg vram_peak"]
    for key, s in results.items():
        d = s["doc_ms"]
        lines.append(f"{s['np']:<3} {s['mode']:<8} {d.get('p50','-'):>7} {d.get('p95','-'):>7} "
                     f"{d.get('p99','-'):>7} {d.get('max','-'):>7} {d.get('spread_p95_p50','-'):>8} "
                     f"{s['truncated']:>5} {s['docs_failed_strict']:>4} {s['recall']!s:>6} "
                     f"{s['false_change_rate']!s:>8} {s['gpu'].get('vram_peak_mib')!s:>9}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", help="llama-server.exe path (omit with --url)")
    ap.add_argument("--model", help=".gguf path")
    ap.add_argument("--url", help="existing server, e.g. http://127.0.0.1:8080 (started with -np N)")
    ap.add_argument("--key", default="", help="bearer key for --url")
    ap.add_argument("--np", type=int, default=4, help="slots of the --url server (concurrency)")
    ap.add_argument("--np-list", default="1,2,4,8", help="slot counts to launch (own-server mode)")
    ap.add_argument("--modes", default=",".join(MODES))
    ap.add_argument("--intent", default="grammar", choices=sorted(sp.RULES))
    ap.add_argument("--group-size", type=int, default=4)
    ap.add_argument("--ctx-per-slot", type=int, default=2048)
    ap.add_argument("--min-ctx", type=int, default=4096, help="production -c")
    ap.add_argument("--ngl", type=int, default=99)
    ap.add_argument("--lean", action="store_true", help="add -fa on -ctk q8_0 -ctv q8_0 -ub 256")
    ap.add_argument("--extra", default="", help="extra llama-server flags, appended last")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--max-tokens", type=int, default=256, help="full/changed/group; production 256")
    ap.add_argument("--sentence-max-tokens", type=int, default=128)
    ap.add_argument("--cache-prompt", action="store_true", help="production uses false")
    ap.add_argument("--idle-gap", type=float, default=0.0)
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--keep-text", action="store_true", help="store synthetic outputs in the receipt")
    ap.add_argument("--out", help="JSON receipt path")
    a = ap.parse_args(argv)
    modes = [m for m in a.modes.split(",") if m]
    for m in modes:
        if m not in MODES:
            ap.error(f"unknown mode {m}")
    if not a.url and not (a.server and a.model):
        ap.error("--server and --model are required unless --url is given")
    np_list = [a.np] if a.url else [int(x) for x in a.np_list.split(",") if x]
    docs = build_docs(a.seed)
    results, all_recs = {}, []
    for np_slots in np_list:
        before = Gpu.once()
        server = Server(a, np_slots)
        gpu = Gpu()
        gpu.start()
        recs = []
        try:
            warm = {"messages": [{"role": "user", "content": "Reply with OK."}], "temperature": 0,
                    "seed": 42, "max_tokens": 1, "stream": False, "cache_prompt": False}
            post(server.base + "/v1/chat/completions", server.key, warm, a.timeout)
            with cf.ThreadPoolExecutor(max_workers=np_slots) as pool:
                for run in range(a.runs):
                    order = docs[:]
                    random.Random(a.seed + run).shuffle(order)
                    for doc in order:
                        for mode in random.Random(a.seed * 31 + run + len(recs)).sample(modes, len(modes)):
                            if a.idle_gap:
                                time.sleep(a.idle_gap)
                            rec = run_doc(mode, doc, server, a, pool)
                            rec.update(np=np_slots, run=run)
                            recs.append(rec)
                            print(f"np={np_slots} {mode:8} {doc['bucket']:3} {doc['lang']} "
                                  f"{rec['doc_ms']:>8} ms req={rec['requests']:<2} "
                                  f"out_tok={rec['out_tokens']:<4} fail={rec['failures'] or '-'}", flush=True)
        finally:
            gpu.stop_flag.set()
            gpu.join(timeout=2)
            server.close()
        g = gpu.summary(before)
        for mode in modes:
            s = summarize([r for r in recs if r["mode"] == mode])
            s.update(np=np_slots, mode=mode, gpu=g,
                     server={"args": server.args, "load_seconds": server.load_s})
            results[f"np{np_slots}_{mode}"] = s
        all_recs += recs
    config = {k: v for k, v in vars(a).items() if k not in ("key", "server", "model")}
    print(table(results))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"config": config, "results": results, "docs": all_recs}, f,
                      indent=2, ensure_ascii=False)
    return results


if __name__ == "__main__":
    main()
