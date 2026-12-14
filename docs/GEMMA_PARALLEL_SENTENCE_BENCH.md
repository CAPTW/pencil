# Gemma sentence-parallel / changed-only latency experiment (handoff)

Status: candidate branch, experiment only. Nothing here is wired into the
product. `src-tauri/`, `control/` and the pinned governance files are
unchanged. Adoption into `main` needs its own task packet and path claims
under `docs/control/MULTI_AGENT_CONTRACT.md`.

## Hypothesis

Decode on the local 12B QAT model is memory-bandwidth bound: every output
token reads the weights once, so latency grows with the number of tokens the
model emits, and one long document produces one long tail. Two changes
attack that directly:

1. **Changed sentences only.** Number the sentences and let the model return
   only the ones it changes. Clean text costs a few tokens instead of a full
   copy, and the 256-token cap is far less likely to cut a response.
2. **Sentence-parallel batching.** Send each sentence (or a small group) as
   its own request to `llama-server -np N`. Continuous batching decodes the
   slots together for roughly the cost of one, so document latency tends
   toward the slowest single sentence rather than the sum of all of them.
   Neighbouring sentences are passed as read-only context.

Expected effect: p95 and the p95-p50 spread shrink most for 8-16 sentence
documents, with little change for one sentence. Risks to measure: per-token
slowdown under concurrency, extra VRAM for more slots and context, and
quality loss from narrower context.

## Files

| Path | Role |
|---|---|
| `scripts/gemma-bench/sentence_protocol.py` | Exact-roundtrip sentence splitter, four prompt/schema builders, fail-closed parsers, cheap guards |
| `scripts/gemma-bench/gemma_parallel_bench.py` | Launches llama-server per `-np`, runs modes `full`/`changed`/`sentence`/`group` interleaved, writes a JSON receipt |
| `scripts/gemma-bench/mock_llama_server.py` | Deterministic mock with slot queueing, batch slowdown, max_tokens truncation and fault injection |
| `scripts/gemma-bench/test_sentence_protocol.py` | Splitter, parser rejection and prompt tests |
| `scripts/gemma-bench/test_parallel_bench_mock.py` | End-to-end runs against the mock, including injected faults |
| `scripts/gemma-bench/README.ko.md` | Run guide for the owner (Korean) |

Standard library only; Python 3.11 works.

## Steps for the local agent

1. Offline check (any machine):
   `py -m unittest discover -s scripts\gemma-bench` must report 25 tests OK.
2. On the Windows GPU machine, stop Pencil's Gemma broker first so nothing
   else holds VRAM. Use `local\runtime\llama-server.exe` and
   `local\gemma-4-12b-it-qat-q4_0.gguf` from the installed bundle (see
   `scripts/package/Start-Grammar.ps1` for the layout). Never commit those
   paths, the model or receipts.
3. Run the five commands in `README.ko.md` (np sweep 1,2,4,8; `--lean`;
   `--cache-prompt`; group sizes 2/4/8; `--intent paraphrase`). Write
   receipts to `$env:TEMP`.
4. If a flag is rejected by build b11461, check `llama-server.exe --help`
   and pass the right spelling through `--extra`. Record what you changed.
5. Record the results table (below) in a new section of this file and commit
   it on this branch. Synthetic text only; no machine paths.

## What to record

For each `np` x mode (and for `--lean` / `--cache-prompt` variants):

- document latency p50 / p95 / p99 / max and p95-p50, overall and per bucket
  (`s1`, `s3`, `s8`, `s16`)
- truncations (`finish_reason=length`) and strict document failures, with
  the failure reasons from `failures`
- `decode_ms_per_token` p50/p95 (slowdown from concurrent slots)
- output tokens per document, max output tokens per request
- quality: `recall` on planted errors, `false_change_rate` on clean
  sentences, `guard_fails` counts
- VRAM before / peak / delta per server configuration, server load seconds

## Suggested adoption bar

Adopt a mode only if, against `full` at `np=1` on the same run:

- p95 for `s8` and `s16` is at most 0.6x, and p95-p50 is at most half
- zero truncations at the production 256-token cap
- recall is not lower, false-change rate not higher, no new guard failures
- VRAM peak grows by no more than about 1 GiB at the chosen `np`

If only `changed` passes, it can ship without `-np` changes (single request,
smaller output). If `sentence` or `group` passes, the runtime changes below
are needed.

## Single-slot assumptions in the product code

Line numbers are for commit `93c2cbf`.

- `src-tauri/src/local_gemma.rs` launch args (around lines 1147-1168):
  `-np 1` and `-c 4096` are fixed. Parallel modes need `-np N` and
  `-c` = per-slot context x N.
- `slot_metrics` (line 48) only reads metrics when `/slots` has exactly one
  entry.
- `slot_processing` (line 692) returns `gemma_slot_invalid` unless there is
  exactly one slot with id 0. `confirm_idle` / `wait_idle` (lines 1327-1333),
  warm-up (around line 1225) and supersession in `recommend_mode` (line 1357,
  drain path around line 1395) all depend on it. With N slots, idle means
  every slot idle, and supersession must track the requests it owns.
- `recommend_mode` sets `ready = false` for the whole request and treats any
  error other than the reusable ones as fatal (`self.stop()` around line
  1494). Fan-out inside one admitted request would let a failed sentence
  degrade to "unchanged" instead of stopping the engine.
- `complete_json` (line 1276) fixes `max_tokens` 256 and `cache_prompt`
  false; per-sentence requests want a smaller cap and may benefit from
  prompt caching of the shared instruction prefix.
- `completion_text`: anything other than `finish_reason: stop` is
  `gemma_incomplete_output`; with the length cutoff this is today's main
  engine-stopping path for long text.
- `local_gemma_service.rs` (line 39): one owner task, `mpsc` capacity 4,
  one request at a time; a controlled cancel calls `engine.stop()` (around
  line 89) and a stopped engine ends the service (line 99). Per-sentence
  requests make soft cancellation cheaper: drop the pending sentences and
  let the in-flight ones finish.
- `local_prompt` (line 984): sparse `edits` for grammar sources over 64
  bytes. See "Repeated sentences" below for the apply rule.
- StyleAlign is out of scope: its anchors span paragraphs.

## Repeated sentences

Rule: when the same sentence appears more than once, every copy gets the same
correction, and a span that merely also appears inside a *different* sentence
is never changed by accident.

Bench implementation (`sentence_protocol.py`):

- `edit_spans` / `parse_edits`: a `src` that occurs once is applied there.
  A `src` that occurs several times is applied to every occurrence only when
  each occurrence sits at the same offset inside identical sentence text
  (the sentence, or run of sentences, it touches). Otherwise the response is
  rejected as `edit_ambiguous`, as today. Also rejected: self-overlapping
  occurrences (`aa` in `aaa`), overlapping or nested spans across edits
  (`edit_overlap`), the same `src` with two different fixes
  (`edit_conflict`), no-op edits and more than 16 edits. Identical duplicate
  pairs collapse into one.
- The edits prompt now says one edit fixes every identical copy.
- `unify_duplicates`: for `changed`, `sentence` and `group`, identical source
  sentences end up identical; the earliest changed copy wins and the receipt
  counts `duplicates_propagated` and `duplicate_conflicts` (the model fixed
  the same sentence two different ways).
- `sentence` mode sends one request per distinct sentence and reuses the
  answer for copies, so repeated sentences also cost no extra requests.
- Tests: `Duplicates` in `test_sentence_protocol.py` (identical sentence twice
  and three times, repeated multi-sentence span, span inside a different
  sentence, different offsets, overlapping and nested spans, duplicate and
  conflicting pairs, edit limit, sentence-level unification) and the s16
  checks in `test_parallel_bench_mock.py`.

Production change needed (not made on this branch):
`edited_replacement` in `src-tauri/src/local_gemma.rs` (line 750) returns
`gemma_ambiguous_edit` whenever `source.rfind(&before) != Some(start)`. Port
`edit_spans`: collect every occurrence, reject self-overlap, compare the
sentence context of each occurrence, push one range per occurrence, keep the
existing overlap, `MAX_TEXT` and empty-result checks, and keep the 16-edit cap
counted per model edit. Update the sparse prompt in `local_prompt`
(line 984) with the same sentence about identical copies, and add Rust unit
tests mirroring `Duplicates`.

## Integration sketch if adopted

Keep one admitted request per user action. Inside the engine, split with an
exact-roundtrip splitter, fan out to N slots, apply only parsed changes,
run the existing guards per changed sentence, and fall back to the original
sentence for any sentence that failed. Keep the 15 s deadline for the whole
document and the `MAX_TEXT` bound for the source.
