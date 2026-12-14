# Pencil 증류용 공개 데이터 후보

조사일: 2026-12-14. 라이선스는 각 출처 페이지에서 직접 읽은 것만 "확인"으로 적었습니다. 법률 자문이 아니며, 모델을 Pencil에 넣어 배포하기 전 최종 확인은 CAPT 몫입니다.

## 한눈에

- 바로 쓸 수 있는 것: 한국어 위키백과, 위키백과 번역 말뭉치(CX), MASSIVE, Tatoeba, 정책브리핑 정책뉴스 API, 한국어기초사전·우리말샘, KLUE, Aya.
- 승인·문의가 필요한 것: AI Hub(한영 160만 쌍 포함), 모두의 말뭉치(맞춤법 교정·공문서 오류 사례 포함).
- 쓰지 않는 게 좋은 것: Standard Korean GEC(Kor-Native 등), K-NCT, 법령 영역본(KLRI), korea.net, TED·자막류.
- 윤문 학습쌍은 "깨끗한 목표문 + 일부러 망가뜨린 입력"으로 만들면 CAPT 글 없이도 됩니다(아래 4절).

## 1. 바로 쓸 수 있는 것 (순위순)

| 순위 | 데이터 | 내용·규모 | 용도 | 라이선스 | Pencil 배포 모델 학습 | 받는 법 |
|---|---|---|---|---|---|---|
| 1 | 한국어 위키백과 | 문서 수십만 건, 현대 표준어 | 윤문 목표문(백과체 "-이다") | CC BY-SA 4.0 | 가능. 가공한 데이터를 다시 배포하면 같은 조건 | HF `wikimedia/wikipedia` 의 `20231101.ko` parquet, 또는 위키미디어 덤프 |
| 2 | 정책브리핑 정책뉴스 API | 정부 정책 기사 제목·본문 | 윤문 목표문(공문·보도체 "-습니다/-다") | 공공누리 1유형(확인). korea.kr 페이지에 AI 학습 조건 추가 표시: 원문과 같거나 비슷한 출력 방지, 직접 인용 시 출처 표시, 학습 데이터 재판매 금지 | 가능(조건 준수) | data.go.kr "문화체육관광부_정책브리핑_정책뉴스_API" 활용신청 → 서비스키. 개발계정 1,000회 |
| 3 | 위키백과 번역 말뭉치(Content Translation) | en→ko 문단, 사람이 고친 기계번역 | 번역 | CC BY-SA(위키백과 본문과 같음) | 가능. 일부는 기계번역을 거의 안 고친 문장일 수 있어 필터 필요 | dumps.wikimedia.org 의 Content Translation 덤프. 파일명은 `cx-corpora.en2ko.text.tmx.gz` 형식이고, 작은 언어쌍은 전체 언어를 합친 파일에 들어갑니다(정확한 폴더·규모는 미확인) |
| 4 | Amazon MASSIVE 1.1 | ko-KR·en-US 각 16,521 발화(같은 id로 정렬) | 번역(짧은 구어 명령문) | CC BY 4.0(확인) | 가능 | `https://amazon-massive-nlu-dataset.s3.amazonaws.com/amazon-massive-dataset-1.1.tar.gz` |
| 5 | Tatoeba | 짧은 일상 문장 한영 쌍(수천 쌍 규모로 추정, 미확인) | 번역 | CC BY 2.0 FR, 일부 CC0(확인) | 가능 | tatoeba.org Downloads → Custom exports 로 한-영 문장쌍 TSV |
| 6 | 한국어기초사전 / 우리말샘 | 쉬운 현대 예문, 기초사전 다국어판은 영어 뜻풀이 | 윤문 목표문 보충, 용어집 | 한국어기초사전 CC BY-SA(확인, 상업 이용 가능). 우리말샘은 API 예시 레코드가 공공누리 1유형으로 표시 | 가능(동일조건) | 각 사전 누리집 로그인 후 사전 내려받기 또는 Open API 키 발급 (메뉴 위치는 미확인) |
| 7 | KLUE | 문장 단위 과제 데이터 | 윤문 목표문 보충 | 저장소 CC BY-SA 4.0(확인, 데이터 포함 여부는 문구상 명시 안 됨) | 가능성 높음 | GitHub KLUE-benchmark 또는 HF `klue` |
| 8 | Aya Dataset | 사람이 쓴 지시·응답(65개 언어, 한국어 건수 미기재) | 지시 따르기 형식 유지 | Apache 2.0(확인) | 가능 | HF `CohereForAI/aya_dataset`, 한국어만 골라 쓰기 |

평가 전용(학습에 넣지 말 것):

- FLORES+ `kor_Hang`: CC BY-SA 4.0. 데이터 카드가 학습 사용 금지를 명시(확인).
- IWSLT 2023 존댓말 제어 en-ko: 학습 400·평가 600 문장, CDLA-Sharing-1.0(확인). 존댓말·반말 번역 점검용.

## 2. 승인이나 문의가 필요한 것 (CAPT가 할 일)

**AI Hub 한국어-영어 번역(병렬) 말뭉치**: 1,602,418쌍(뉴스 801,387, 구어 400,000, 대화 100,000, 한국문화 100,646, 조례 100,298, 지자체 웹사이트 100,087). 번역 학습에는 가장 크고 질도 좋습니다. 다만 내국인만 신청할 수 있고, AI Hub 이용약관 제15조 ②항은 사전 승낙 없는 영리행위를, 제16조 ②항은 승인 없는 배포를 막습니다. 데이터셋마다 이용조건이 따로 붙습니다. Pencil이 공개 저장소이고 모델을 함께 배포할 계획이라면, 신청 전에 AI Hub에 "학습한 모델 가중치를 공개 배포해도 되는지"를 서면으로 물어보는 게 안전합니다. Hugging Face에 다시 올라온 AI Hub 사본(예: `traintogpb/aihub-koen-translation-*`, `nayohan/051_correction`)은 원래 약관을 우회하는 것이라 쓰지 않는 게 좋습니다.

**국립국어원 모두의 말뭉치**: 윤문에 가장 직접적인 자료가 여기 있습니다. 맞춤법 교정 말뭉치, 공문서 감수·언어 상담에서 모은 표기·표현 오류 사례("기초 국어 지식 자료"), 한영 병렬 말뭉치. 온라인 약정서를 쓰고 승인을 받아야 받을 수 있습니다. 다른 개발자의 정리(미확인)에 따르면 결과물을 외부에 공개하려면 사전 승인이 필요하고, 결과물에 말뭉치 원문이 들어가면 안 되며, 제3자 제공이 금지됩니다. 약정서 원문을 읽고, 배포 모델 학습이 허용되는지 국어원에 문의하는 것을 권합니다.

**국립국어원 한국어 어문 규범 Open API**: 외래어·로마자 표기 용례와 틀린 표기. 키 발급 필요, 라이선스 표기 없음.

**StyleKQC / ParaKQC**: 존댓말↔반말 바꿔 쓰기 15,000쌍(StyleKQC), 질문·명령문 바꿔 쓰기 약 54만 문장(ParaKQC). 문체 전환에 유용하지만 저장소 라이선스 파일 내용을 확인하지 못했습니다.

**FineWeb-2 한국어**: ODC-By(확인). 웹 원문 그대로라 질이 고르지 않고 개별 글의 저작권은 별개입니다. 윤문 목표문으로는 부적합, 대량 사전학습용입니다.

**WikiMatrix·CCMatrix·NLLB(OPUS)**: 자동 채굴 병렬 데이터로 잡음이 많습니다. 쓰더라도 강한 필터 뒤 소량만.

## 3. 쓰지 않는 게 좋은 것

| 데이터 | 이유 |
|---|---|
| Kor-Native, Kor-Learner (Standard Korean GEC) | 비영리 목적으로만 허용(확인) |
| Kor-Lang8 | NAIST 신청서 조건, 원 데이터 권리 불명확 |
| K-NCT (3,000문장 오류 교정 평가셋) | 라이선스 미기재(확인) |
| 법령 영역본(한국법제연구원 elaw) | 모든 권리 KLRI, 무단 복제·배포 금지(확인). 한국어 법령 원문 자체는 저작권 보호 대상이 아니지만 영역본은 다름 |
| korea.net 영문 기사 | All rights reserved 표기(확인) |
| TED2020, QED | CC BY-NC-ND(변경·상업 이용 불가) |
| OpenSubtitles, 나무위키(CC BY-NC-SA) | 권리 불명 또는 비영리 |
| ChatGPT 등으로 만든 공개 지시 데이터 | 생성 모델 약관 문제가 따라옴 |

## 4. 윤문 학습쌍 만드는 법

1. 목표문: 1절의 깨끗한 문장(위키백과, 정책브리핑, 사전 예문)을 스크립트로 정제. 옛한글·옛 맞춤법(읍니다 등)·한자·URL·전화번호를 걸러 냅니다.
2. 입력: 목표문을 일부러 망가뜨립니다.
   - 띄어쓰기 오류: 스크립트의 `--make-spacing-pairs` 가 합성.
   - 장황함·번역투·맞춤법 오류·어색한 어순: 교사 모델에게 "이 문장을 거칠게 바꿔라"를 시켜 생성한 뒤, 거친 문장 → 원문 방향으로 학습.
3. 문체 섞기: 위키(백과체), 정책브리핑(공문체), MASSIVE·Tatoeba(구어) 비율을 정해 섞어야 한 문체로 쏠리지 않습니다.
4. 교사 모델: 출력물을 다른 모델 학습에 쓰는 것을 약관이 막지 않는 모델로 고르세요. 유료 API는 약관에 "경쟁 모델 학습 금지" 조항이 있는 경우가 많습니다.

## 5. 스크립트 사용법

`scripts/distill-data/prepare_pencil_data.py` 는 표준 라이브러리만 씁니다(위키백과 parquet 입력만 `pyarrow` 필요). 각 행에 `source`, `license`, `url`, `attribution` 이 붙습니다.

```powershell
# 0) 테스트 (네트워크 불필요)
py -I test_prepare_pencil_data.py -v

# 1) 위키백과 표본 2,000문서 + 띄어쓰기 합성쌍
py -m pip install pyarrow
py -I prepare_pencil_data.py --out out --kowiki C:\dl\kowiki\train-00000-of-00003.parquet --max-docs 2000 --make-spacing-pairs

# 2) 병렬 데이터
py -I prepare_pencil_data.py --out out_mt --massive https://amazon-massive-nlu-dataset.s3.amazonaws.com/amazon-massive-dataset-1.1.tar.gz --tatoeba C:\dl\tatoeba_kor_eng.tsv --cx C:\dl\cx-corpora.en2ko.text.tmx.gz --max-rows 5000

# 3) 정책브리핑 API로 받은 JSONL(행마다 {"text": ...})
py -I prepare_pencil_data.py --out out_policy --local C:\dl\policy_news.jsonl --local-source policy_news --local-license "KOGL Type 1 (+AI 학습 조건)" --local-split
```

출력:
- `pencil_data.jsonl`: `task` 가 `ko_mono`(한국어 문장) 또는 `ko_en`(한영 쌍)
- `ko_spacing_synthetic.jsonl`: 띄어쓰기 합성쌍(`input` → `output`)
- `stats.json`: 소스별 읽은 수, 남긴 수, 버린 이유

주의:
- 한 번 실행 안에서만 중복을 제거합니다. 여러 번 나눠 돌렸다면 합친 뒤 `id` 로 한 번 더 중복 제거하세요.
- 처리한 데이터 파일은 공개 저장소에 올리지 마세요. CC BY-SA 데이터는 다시 배포하면 같은 조건이 붙고, 공공누리 AI 조건은 학습 데이터 재판매를 막습니다. 스크립트와 이 문서만 저장소에 두는 것을 권합니다.
- 모델과 함께 배포할 때는 출처 표시 목록(이 문서 1절)을 NOTICE 파일로 넣으세요.

## 확인 상태

- 이 작업 환경에서는 Hugging Face·위키미디어·OPUS 서버에 접속이 막혀 실제 데이터로 표본 실행을 하지 못했습니다. 각 형식을 흉내 낸 작은 파일로 테스트 8개를 통과했고, parquet 경로도 가짜 파일로 확인했습니다.
- 첫 실제 실행은 `--max-docs` / `--max-rows` 로 작게 돌려 `stats.json` 의 버린 이유 비율을 보고 기준을 조정하세요.
