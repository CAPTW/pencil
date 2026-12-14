# Gemma 문장 병렬·바뀐 문장만 출력 벤치마크

로컬 Gemma 지연 시간을 **짧고 좁게** 만들 수 있는지 확인하는 실험용 도구입니다.
제품 코드(`src-tauri`)는 바꾸지 않습니다. 결과를 보고 채택 여부를 정합니다.

## 비교하는 방식 네 가지

| 모드 | 요청 | 모델 출력 |
|---|---|---|
| `full` | 문서 전체 1건 (지금 제품과 같은 형식) | 전체 문장 또는 `edits` |
| `changed` | 문서 전체 1건, 문장에 번호 | 바뀐 문장만 `{"changes":[{"i":3,"text":"..."}]}` |
| `sentence` | 서로 다른 문장마다 1건, 동시에 전송 (`-np N` 슬롯) | 그 문장만, 안 바뀌면 `{"text":null}` |
| `group` | 문장 N개씩 묶어 동시에 전송 | 묶음 안에서 바뀐 문장만 |

`sentence`와 `group`은 앞뒤 문장을 **읽기 전용 문맥**으로만 넘깁니다. 모델이 고칠 수 있는 범위는 맡은 문장뿐입니다.

같은 문장이 문서에 여러 번 나오면 모든 모드에서 모두 같은 방식으로 고칩니다. 같은 구간이 다른 문장 안에만 들어 있으면 그 문장은 건드리지 않고 응답을 거부합니다. `sentence` 모드는 같은 문장을 한 번만 요청합니다.

## 1. 모델 없이 먼저 확인

```powershell
py -m unittest discover -s scripts\gemma-bench
```

25개 테스트가 통과해야 합니다. 모의 서버(`mock_llama_server.py`)로 네 모드, 잘림, 잘못된 JSON, 범위 밖 번호 처리, 같은 문장이 반복될 때 모두 같게 고치는지를 확인합니다.

## 2. GPU 컴퓨터에서 실제 측정

먼저 Pencil(로컬 Gemma 브로커)을 끄세요. 같은 GPU를 두 프로세스가 쓰면 측정이 흔들립니다.
설치 폴더의 `local\runtime\llama-server.exe`와 `local\gemma-4-12b-it-qat-q4_0.gguf`를 씁니다.

```powershell
$srv = "<설치 폴더>\local\runtime\llama-server.exe"
$gguf = "<설치 폴더>\local\gemma-4-12b-it-qat-q4_0.gguf"

# 기본: 슬롯 1, 2, 4, 8개를 차례로 띄워 네 모드 비교 (약 수십 분)
py scripts\gemma-bench\gemma_parallel_bench.py --server $srv --model $gguf `
   --np-list 1,2,4,8 --runs 3 --out $env:TEMP\gemma-par-base.json

# KV 캐시를 줄인 설정
py scripts\gemma-bench\gemma_parallel_bench.py --server $srv --model $gguf `
   --np-list 4,8 --lean --out $env:TEMP\gemma-par-lean.json

# 같은 지시문을 슬롯끼리 재사용 (제품은 cache_prompt=false)
py scripts\gemma-bench\gemma_parallel_bench.py --server $srv --model $gguf `
   --np-list 4,8 --lean --cache-prompt --out $env:TEMP\gemma-par-cache.json

# 묶음 크기 비교
foreach ($g in 2,4,8) { py scripts\gemma-bench\gemma_parallel_bench.py --server $srv --model $gguf `
   --np-list 4 --modes group --group-size $g --out $env:TEMP\gemma-par-g$g.json }

# 재작성(문장이 거의 다 바뀌는 경우)
py scripts\gemma-bench\gemma_parallel_bench.py --server $srv --model $gguf `
   --np-list 1,4 --intent paraphrase --out $env:TEMP\gemma-par-para.json
```

서버가 바로 꺼지면 `llama-server.exe --help`로 이 빌드(b11461)의 플래그 이름을 확인하고 `--extra`로 넘기세요.
결과 JSON은 저장소 밖(`$env:TEMP`)에 두세요. 합성 문장만 들어 있지만 장비 경로가 섞일 수 있습니다.

## 3. 표에서 볼 것

마지막에 이런 표가 나옵니다.

```
np  mode      p50     p95     p99     max   p95-p50  trunc fail recall falsechg vram_peak
```

- **p95, p95-p50**: 목표는 평균이 아니라 폭입니다. `full` 대비 얼마나 줄었는지 봅니다.
- **trunc**: 256토큰에서 잘린 건수. 지금 제품은 잘리면 엔진이 멈춥니다. 0이어야 합니다.
- **fail**: 하나라도 실패한 문서 수. 병렬 모드는 실패한 문장만 원문으로 두는 처리가 가능합니다.
- **recall / falsechg**: 심어 둔 오류 고친 비율 / 멀쩡한 문장을 건드린 비율. `full`보다 나빠지면 안 됩니다.
- **vram_peak**: 슬롯을 늘릴 때 VRAM이 얼마나 늘었는지.

JSON의 `by_bucket`(s1/s3/s8/s16 문장 수별)과 `decode_ms_per_token`(동시 처리 시 토큰당 속도 저하)도 함께 보세요.
채택 기준과 제품 코드에서 바꿔야 할 곳은 `docs/GEMMA_PARALLEL_SENTENCE_BENCH.md`에 있습니다.
