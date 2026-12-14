#!/usr/bin/env python3
"""Pencil 증류용 공개 데이터 내려받기·정제 스크립트 (표준 라이브러리만 사용).

라이선스가 분명한 출처만 다룹니다. 각 행에 source / license / url 을 남깁니다.

  ko_mono   : 깨끗한 현대 한국어 문장 (윤문 목표문, 교사 모델 입력용)
  ko_en     : 한영 병렬 문장쌍
  ko_spacing: ko_mono 에서 만든 띄어쓰기 오류 → 정답 합성쌍 (선택)

출처(소스 이름 → 입력):
  kowiki      한국어 위키백과: HF wikimedia/wikipedia 의 *.parquet(pyarrow 필요) 또는
              CirrusSearch 형식 JSON 줄 파일(*.json.gz), URL 또는 로컬 경로
  cx          Wikimedia Content Translation TMX (cx-corpora.en2ko.text.tmx.gz), URL 또는 로컬 경로
  massive     Amazon MASSIVE 1.1 tar.gz (ko-KR / en-US 를 id 로 정렬), URL 또는 로컬 경로
  tatoeba     Tatoeba Custom exports 문장쌍 TSV (한-영), 로컬 경로
  local       직접 받은 JSONL/TSV/TXT (정책브리핑 API 결과 등). --local-source/--local-license 필수

예)
  python3 -I prepare_pencil_data.py --out out/ \
      --kowiki ~/dl/kowiki/train-00000-of-00003.parquet \
      --max-docs 2000 --make-spacing-pairs
  python3 -I prepare_pencil_data.py --out out/ --massive ~/dl/amazon-massive-dataset-1.1.tar.gz

전체 말뭉치를 받기 전에는 --max-docs / --max-rows 로 표본만 돌려 결과를 확인하세요.
"""
from __future__ import annotations

import argparse
import bz2
import gzip
import hashlib
import io
import json
import os
import random
import re
import sys
import tarfile
import unicodedata
import urllib.request
from collections import Counter
from typing import Iterable, Iterator

try:  # 신뢰할 수 없는 XML(TMX)에는 defusedxml 을 권장
    import defusedxml.ElementTree as ET  # type: ignore
except ImportError:  # pragma: no cover
    import xml.etree.ElementTree as ET

SOURCES = {
    "kowiki": {"license": "CC BY-SA 4.0", "url": "https://ko.wikipedia.org/",
               "attribution": "Wikipedia contributors (한국어 위키백과)"},
    "cx": {"license": "CC BY-SA 4.0", "url": "https://www.mediawiki.org/wiki/Content_translation/Published_translations",
           "attribution": "Wikipedia contributors (Content Translation)"},
    "massive": {"license": "CC BY 4.0", "url": "https://github.com/alexa/massive",
                "attribution": "Amazon MASSIVE 1.1"},
    "tatoeba": {"license": "CC BY 2.0 FR", "url": "https://tatoeba.org/",
                "attribution": "Tatoeba contributors"},
}

UA = "pencil-data-prep/0.1"

# ---------------------------------------------------------------- 입력 열기

def open_stream(path_or_url: str):
    """로컬 경로나 https URL을 바이트 스트림으로 연다. 압축은 확장자로 판단."""
    if re.match(r"^https?://", path_or_url):
        req = urllib.request.Request(path_or_url, headers={"User-Agent": UA})
        raw = urllib.request.urlopen(req, timeout=120)  # noqa: S310 (사용자가 준 URL)
    else:
        raw = open(os.path.expanduser(path_or_url), "rb")
    name = path_or_url.split("?")[0].lower()
    if name.endswith(".gz") and not name.endswith(".tar.gz"):
        return gzip.GzipFile(fileobj=raw)
    if name.endswith(".bz2") and not name.endswith(".tar.bz2"):
        return bz2.BZ2File(raw)
    return raw


def text_lines(stream) -> Iterator[str]:
    with io.TextIOWrapper(stream, encoding="utf-8", errors="replace") as w:
        for line in w:
            yield line.rstrip("\n")

# ---------------------------------------------------------------- 정규화·필터

HANGUL = re.compile(r"[가-힣]")
LATIN = re.compile(r"[A-Za-z]")
HANJA = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
# 옛한글 자모·아래아 등 현대 표기에 없는 문자
ARCHAIC = re.compile(r"[ᄀ-ᇿꥠ-꥿ힰ-퟿ㆍᆞᆢ]")
# 1988년 이전 맞춤법·고어투 어미 (보수적으로만)
OLD_STYLE = re.compile(r"(읍니다|읍시다|하옵|하노라|이로다|하도다|나이다|하니라|이니라|하였도다)")
URL_RE = re.compile(r"https?://|www\.|\S+@\S+\.\w+")
PHONE_RE = re.compile(r"\b0\d{1,2}[-. ]?\d{3,4}[-. ]?\d{4}\b|\b\d{6}-?[1-4]\d{6}\b")
MARKUP = re.compile(r"\{\{|\}\}|\[\[|\]\]|==|<ref|</?\w+[^>]*>|&[a-z]+;|\|")
PAREN_WITH_HANJA = re.compile(r"\s*\([^()]*[㐀-䶿一-鿿豈-﫿][^()]*\)")
WS = re.compile(r"\s+")


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFC", s)
    s = s.replace(" ", " ").replace("​", "")
    return WS.sub(" ", s).strip()


def dedupe_key(s: str) -> str:
    return hashlib.sha1(re.sub(r"[\W_]+", "", s.lower()).encode("utf-8")).hexdigest()


def balanced(s: str) -> bool:
    for a, b in ("()", "[]", "{}", "“”", "‘’"):
        if s.count(a) != s.count(b):
            return False
    return s.count('"') % 2 == 0


def ko_reject_reason(s: str, min_len=10, max_len=300, need_final=True) -> str | None:
    """현대 한국어 목표문으로 쓸 수 없으면 이유를, 쓸 수 있으면 None."""
    if not (min_len <= len(s) <= max_len):
        return "length"
    if ARCHAIC.search(s):
        return "archaic_jamo"
    if OLD_STYLE.search(s):
        return "old_style"
    if HANJA.search(s):
        return "hanja"
    if URL_RE.search(s) or PHONE_RE.search(s):
        return "url_email_phone"
    if MARKUP.search(s):
        return "markup"
    letters = len(HANGUL.findall(s)) + len(LATIN.findall(s))
    if letters == 0 or len(HANGUL.findall(s)) / letters < 0.6:
        return "low_hangul"
    if sum(c.isdigit() for c in s) / len(s) > 0.3:
        return "digits"
    if re.search(r"([^\w\s])\1{2,}", s):
        return "repeated_punct"
    if not balanced(s):
        return "unbalanced"
    if need_final and not re.search(r"[.?!][\"'”’)\]]?$", s):
        return "no_final_punct"
    return None


def en_reject_reason(s: str, min_len=3, max_len=400) -> str | None:
    if not (min_len <= len(s) <= max_len):
        return "length"
    if HANGUL.search(s):
        return "hangul_in_en"
    if URL_RE.search(s) or PHONE_RE.search(s):
        return "url_email_phone"
    if MARKUP.search(s):
        return "markup"
    if len(LATIN.findall(s)) / max(1, len(s)) < 0.5:
        return "low_latin"
    return None


def pair_reject_reason(ko: str, en: str) -> str | None:
    r = ko_reject_reason(ko, min_len=2, need_final=False)
    if r:
        return "ko_" + r
    r = en_reject_reason(en)
    if r:
        return "en_" + r
    ratio = len(en) / max(1, len(ko))
    if not (0.8 <= ratio <= 6.0):  # 영어 글자 수가 한국어의 대략 1.5~3배
        return "length_ratio"
    if normalize(ko).lower() == normalize(en).lower():
        return "identical"
    return None

# ---------------------------------------------------------------- 문장 나누기

SPLIT = re.compile(r"(?<=[가-힣\)\]\"'”’][.?!])\s+|(?<=[.?!][\"'”’])\s+(?=[가-힣\"'“‘(])")


def split_ko_sentences(text: str) -> list[str]:
    out = []
    for para in re.split(r"\n+", text):
        para = normalize(para)
        if not para:
            continue
        out.extend(p.strip() for p in SPLIT.split(para) if p.strip())
    return out


def clean_ko_sentence(s: str) -> str:
    s = PAREN_WITH_HANJA.sub("", s)          # 서울(서울特別市) → 서울
    s = re.sub(r"\[\d+\]", "", s)            # 각주 번호
    s = re.sub(r"\(\s*\)", "", s)            # 빈 괄호
    return normalize(s)

# ---------------------------------------------------------------- 소스 리더

def iter_parquet_docs(src: str) -> Iterator[dict]:
    """Hugging Face wikimedia/wikipedia 의 parquet (title, text). pyarrow 필요."""
    try:
        import pyarrow.parquet as pq  # type: ignore
    except ImportError:
        sys.exit("parquet 입력에는 pyarrow 가 필요합니다: python -m pip install pyarrow")
    pf = pq.ParquetFile(os.path.expanduser(src))
    for batch in pf.iter_batches(batch_size=256, columns=["title", "text"]):
        for title, text in zip(batch.column(0).to_pylist(), batch.column(1).to_pylist()):
            yield {"title": title or "", "text": text or "", "namespace": 0}


def read_kowiki(src: str, max_docs: int) -> Iterator[dict]:
    """CirrusSearch 덤프(JSON 줄, index 줄은 건너뜀) 또는 HF parquet. 본문 namespace 0 만."""
    if src.lower().endswith(".parquet"):
        yield from _wiki_docs(iter_parquet_docs(src), max_docs)
        return
    yield from _wiki_docs(_cirrus_objs(src), max_docs)


def _cirrus_objs(src: str) -> Iterator[dict]:
    for line in text_lines(open_stream(src)):
        if not line.startswith("{"):
            continue
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def _wiki_docs(objs: Iterator[dict], max_docs: int) -> Iterator[dict]:
    n = 0
    for obj in objs:
        if "index" in obj or obj.get("namespace", 0) != 0:
            continue
        title, text = obj.get("title", ""), obj.get("text", "")
        if not text:
            continue
        n += 1
        for sent in split_ko_sentences(text):
            yield {"task": "ko_mono", "ko": clean_ko_sentence(sent), "doc": title}
        if max_docs and n >= max_docs:
            return


def read_cx(src: str, max_rows: int) -> Iterator[dict]:
    """Content Translation TMX: en 원문 → ko 번역(사람이 고친 기계번역 포함)."""
    n = 0
    xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
    for _ev, el in ET.iterparse(open_stream(src), events=("end",)):
        if el.tag != "tu":
            continue
        segs = {}
        for tuv in el.findall("tuv"):
            lang = (tuv.get(xml_lang) or tuv.get("lang") or "").lower()[:2]
            seg = tuv.find("seg")
            if seg is not None:
                segs[lang] = "".join(seg.itertext())
        el.clear()
        if "ko" in segs and "en" in segs:
            n += 1
            yield {"task": "ko_en", "ko": normalize(segs["ko"]), "en": normalize(segs["en"])}
            if max_rows and n >= max_rows:
                return


def read_massive(src: str, max_rows: int) -> Iterator[dict]:
    """MASSIVE tar.gz 안의 ko-KR.jsonl 과 en-US.jsonl 을 id 로 맞춘다."""
    ko, en = {}, {}
    with open_stream(src) as raw, tarfile.open(fileobj=raw, mode="r|*") as tf:
        for m in tf:
            base = os.path.basename(m.name)
            if not m.isfile() or base not in ("ko-KR.jsonl", "en-US.jsonl"):
                continue
            data = tf.extractfile(m).read().decode("utf-8")  # 로캘 파일 하나는 수 MB
            target = ko if base.startswith("ko") else en
            for line in data.splitlines():
                if line.strip():
                    r = json.loads(line)
                    target[r["id"]] = (r["utt"], r.get("partition", ""))
    n = 0
    for i, (k_utt, part) in ko.items():
        if i in en:
            n += 1
            yield {"task": "ko_en", "ko": normalize(k_utt), "en": normalize(en[i][0]), "split": part}
            if max_rows and n >= max_rows:
                return


def read_tatoeba(src: str, max_rows: int) -> Iterator[dict]:
    """Custom exports 문장쌍 TSV: id1, 문장1, id2, 문장2 (한쪽이 한국어)."""
    n = 0
    for line in text_lines(open_stream(src)):
        cols = line.split("\t")
        if len(cols) < 4:
            continue
        a, b = cols[1], cols[3]
        ko, en = (a, b) if HANGUL.search(a) else (b, a)
        if not HANGUL.search(ko):
            continue
        n += 1
        yield {"task": "ko_en", "ko": normalize(ko), "en": normalize(en)}
        if max_rows and n >= max_rows:
            return


def read_local(src: str, max_rows: int, split: bool) -> Iterator[dict]:
    """JSONL({"ko":..,"en":..} 또는 {"text":..}), TSV(ko\ten), TXT(한 줄 한 문서)."""
    n = 0
    for line in text_lines(open_stream(src)):
        if not line.strip():
            continue
        row = None
        if line.lstrip().startswith("{"):
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("ko") and obj.get("en"):
                row = {"task": "ko_en", "ko": normalize(obj["ko"]), "en": normalize(obj["en"])}
            else:
                txt = obj.get("ko") or obj.get("text") or ""
                for s in (split_ko_sentences(txt) if split else [txt]):
                    n += 1
                    yield {"task": "ko_mono", "ko": clean_ko_sentence(s)}
                continue
        elif "\t" in line:
            ko, en = line.split("\t", 1)
            row = {"task": "ko_en", "ko": normalize(ko), "en": normalize(en)}
        else:
            for s in (split_ko_sentences(line) if split else [line]):
                n += 1
                yield {"task": "ko_mono", "ko": clean_ko_sentence(s)}
            continue
        n += 1
        yield row
        if max_rows and n >= max_rows:
            return

# ---------------------------------------------------------------- 합성 띄어쓰기 쌍

def corrupt_spacing(s: str, rng: random.Random, p_join=0.25, p_split=0.04) -> str:
    toks = s.split(" ")
    out = [toks[0]]
    for t in toks[1:]:
        if rng.random() < p_join:
            out[-1] += t
        else:
            out.append(t)
    res = []
    for t in out:
        if len(t) >= 4 and HANGUL.match(t) and rng.random() < p_split:
            k = rng.randint(1, len(t) - 1)
            t = t[:k] + " " + t[k:]
        res.append(t)
    return " ".join(res)

# ---------------------------------------------------------------- 실행

def process(rows: Iterable[dict], source: str, meta: dict, seen: set, stats: Counter,
            out_f, spacing_f=None, rng=None, max_keep=0) -> int:
    kept = 0
    for row in rows:
        stats[f"{source}:read"] += 1
        if row["task"] == "ko_mono":
            reason = ko_reject_reason(row["ko"])
            key = dedupe_key(row["ko"])
        else:
            reason = pair_reject_reason(row["ko"], row["en"])
            key = dedupe_key(row["ko"] + "\x00" + row["en"])
        if reason:
            stats[f"{source}:drop:{reason}"] += 1
            continue
        if key in seen:
            stats[f"{source}:drop:duplicate"] += 1
            continue
        seen.add(key)
        rec = {"id": key[:16], **row, "source": source, "license": meta["license"],
               "url": meta["url"], "attribution": meta["attribution"]}
        out_f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        kept += 1
        stats[f"{source}:kept"] += 1
        if spacing_f is not None and row["task"] == "ko_mono" and " " in row["ko"]:
            bad = corrupt_spacing(row["ko"], rng)
            if bad != row["ko"]:
                spacing_f.write(json.dumps({"id": key[:16], "task": "ko_spacing", "input": bad,
                                            "output": row["ko"], "source": source,
                                            "license": meta["license"], "synthetic": True},
                                           ensure_ascii=False) + "\n")
                stats[f"{source}:spacing_pairs"] += 1
        if max_keep and kept >= max_keep:
            break
    return kept


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="출력 폴더")
    for name in ("kowiki", "cx", "massive", "tatoeba"):
        ap.add_argument(f"--{name}", help=f"{name} 입력 (URL 또는 로컬 경로)")
    ap.add_argument("--local", action="append", default=[], help="직접 받은 파일 (여러 번 가능)")
    ap.add_argument("--local-source", help="--local 파일의 출처 이름 (예: policy_news)")
    ap.add_argument("--local-license", help="--local 파일의 라이선스 (예: KOGL Type 1)")
    ap.add_argument("--local-url", default="", help="--local 파일의 출처 URL")
    ap.add_argument("--local-split", action="store_true", help="--local 문서를 문장으로 나누기")
    ap.add_argument("--max-docs", type=int, default=0, help="kowiki 문서 수 상한 (표본)")
    ap.add_argument("--max-rows", type=int, default=0, help="소스별 읽을 행 수 상한 (표본)")
    ap.add_argument("--max-keep", type=int, default=0, help="소스별 남길 행 수 상한")
    ap.add_argument("--make-spacing-pairs", action="store_true")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args(argv)

    if a.local and not (a.local_source and a.local_license):
        ap.error("--local 을 쓰려면 --local-source 와 --local-license 가 필요합니다")

    os.makedirs(a.out, exist_ok=True)
    rng = random.Random(a.seed)
    stats: Counter = Counter()
    seen: set = set()
    with open(os.path.join(a.out, "pencil_data.jsonl"), "w", encoding="utf-8") as out_f, \
         open(os.path.join(a.out, "ko_spacing_synthetic.jsonl"), "w", encoding="utf-8") as sp_f:
        sp = sp_f if a.make_spacing_pairs else None
        jobs = []
        if a.kowiki:
            jobs.append(("kowiki", read_kowiki(a.kowiki, a.max_docs)))
        if a.cx:
            jobs.append(("cx", read_cx(a.cx, a.max_rows)))
        if a.massive:
            jobs.append(("massive", read_massive(a.massive, a.max_rows)))
        if a.tatoeba:
            jobs.append(("tatoeba", read_tatoeba(a.tatoeba, a.max_rows)))
        for path in a.local:
            SOURCES[a.local_source] = {"license": a.local_license, "url": a.local_url,
                                       "attribution": a.local_source}
            jobs.append((a.local_source, read_local(path, a.max_rows, a.local_split)))
        if not jobs:
            ap.error("입력 소스를 하나 이상 지정하세요")
        for name, rows in jobs:
            process(rows, name, SOURCES[name], seen, stats, out_f, sp, rng, a.max_keep)

    with open(os.path.join(a.out, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(dict(sorted(stats.items())), f, ensure_ascii=False, indent=2)
    for k, v in sorted(stats.items()):
        print(f"{k}\t{v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
