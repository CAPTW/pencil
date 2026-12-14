"""prepare_pencil_data.py 단위 테스트 (네트워크 없이 작은 가짜 파일로 확인).

실행: python3 -I test_prepare_pencil_data.py -v
"""
import gzip
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prepare_pencil_data as P  # noqa: E402


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f]


def write_gz(path, text):
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(text)


class FilterTests(unittest.TestCase):
    def test_modern_sentence_kept(self):
        self.assertIsNone(P.ko_reject_reason("서울은 대한민국의 수도이며 가장 큰 도시이다."))

    def test_archaic_and_old_spelling_dropped(self):
        self.assertEqual(P.ko_reject_reason("나랏말ᄊᆞ미 듕귁에 달아 문ᄍᆞ와로 서르 ᄉᆞᄆᆞᆺ디 아니ᄒᆞᆯᄊᆡ."), "archaic_jamo")
        self.assertEqual(P.ko_reject_reason("우리는 그 일을 마쳤읍니다."), "old_style")

    def test_hanja_gloss_removed_then_kept(self):
        s = P.clean_ko_sentence("서울특별시(서울特別市)는 대한민국의 수도이다.")
        self.assertEqual(s, "서울특별시는 대한민국의 수도이다.")
        self.assertIsNone(P.ko_reject_reason(s))

    def test_privacy_and_markup_dropped(self):
        self.assertEqual(P.ko_reject_reason("문의는 010-1234-5678 번호로 연락해 주십시오."), "url_email_phone")
        self.assertEqual(P.ko_reject_reason("자세한 내용은 {{틀:정보}} 문서를 참고한다."), "markup")

    def test_pair_filters(self):
        self.assertIsNone(P.pair_reject_reason("오늘 날씨가 좋다.", "The weather is nice today."))
        self.assertEqual(P.pair_reject_reason("오늘 날씨가 좋다.", "Hi."), "length_ratio")
        self.assertEqual(P.pair_reject_reason("오늘 날씨가 좋다.", "오늘 날씨가 좋다."), "en_hangul_in_en")

    def test_split(self):
        s = P.split_ko_sentences("1.5배 늘었다. 그러나 U.S. 기준은 다르다. \"정말요?\" 그는 물었다.")
        self.assertEqual(s, ["1.5배 늘었다.", "그러나 U.S. 기준은 다르다.", "\"정말요?\"", "그는 물었다."])

    def test_spacing_corruption_deterministic(self):
        import random
        a = P.corrupt_spacing("나는 오늘 아침 일찍 학교에 갔다.", random.Random(1), p_join=0.6)
        b = P.corrupt_spacing("나는 오늘 아침 일찍 학교에 갔다.", random.Random(1), p_join=0.6)
        self.assertEqual(a, b)
        self.assertEqual(a.replace(" ", ""), "나는오늘아침일찍학교에갔다.")


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_all_sources(self):
        wiki = os.path.join(self.d, "kowiki-cirrussearch-content.json.gz")
        lines = [
            {"index": {"_id": "1"}},
            {"title": "서울", "namespace": 0,
             "text": "서울특별시(서울特別市)는 대한민국의 수도이다. 한강이 도시를 가로질러 흐른다. "
                     "한강이 도시를 가로질러 흐른다. 연락처 010-1234-5678 을 남긴다."},
            {"index": {"_id": "2"}},
            {"title": "틀:정보", "namespace": 10, "text": "틀 문서이다."},
        ]
        write_gz(wiki, "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n")

        cx = os.path.join(self.d, "cx-corpora.en2ko.text.tmx.gz")
        write_gz(cx, '<?xml version="1.0"?><tmx><body>'
                     '<tu><tuv xml:lang="en"><seg>The river flows through the city.</seg></tuv>'
                     '<tuv xml:lang="ko"><seg>강이 도시를 가로질러 흐른다.</seg></tuv></tu>'
                     '<tu><tuv xml:lang="en"><seg>See https://example.org for details.</seg></tuv>'
                     '<tuv xml:lang="ko"><seg>자세한 내용은 https://example.org 참고.</seg></tuv></tu>'
                     '</body></tmx>')

        massive = os.path.join(self.d, "amazon-massive-dataset-1.1.tar.gz")
        with tarfile.open(massive, "w:gz") as tf:
            for name, utt in (("ko-KR", "내일 아침 일곱 시에 깨워 줘"), ("en-US", "wake me up at seven tomorrow morning")):
                data = (json.dumps({"id": "7", "locale": name, "partition": "train", "utt": utt},
                                   ensure_ascii=False) + "\n").encode("utf-8")
                ti = tarfile.TarInfo(f"1.1/data/{name}.jsonl")
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))

        tat = os.path.join(self.d, "tatoeba_kor_eng.tsv")
        with open(tat, "w", encoding="utf-8") as f:
            f.write("1\t나는 학생이다.\t2\tI am a student.\n")

        local = os.path.join(self.d, "policy.jsonl")
        with open(local, "w", encoding="utf-8") as f:
            f.write(json.dumps({"text": "정부는 새 제도를 내년부터 시행한다. 신청은 온라인으로 받는다."},
                               ensure_ascii=False) + "\n")

        out = os.path.join(self.d, "out")
        P.main(["--out", out, "--kowiki", wiki, "--cx", cx, "--massive", massive, "--tatoeba", tat,
                "--local", local, "--local-source", "policy_news", "--local-license", "KOGL Type 1",
                "--local-split", "--make-spacing-pairs", "--seed", "3"])

        rows = read_jsonl(os.path.join(out, "pencil_data.jsonl"))
        with open(os.path.join(out, "stats.json"), encoding="utf-8") as f:
            stats = json.load(f)
        by = {}
        for r in rows:
            by.setdefault(r["source"], []).append(r)
            self.assertIn("license", r)
        self.assertEqual([r["ko"] for r in by["kowiki"]],
                         ["서울특별시는 대한민국의 수도이다.", "한강이 도시를 가로질러 흐른다."])
        self.assertEqual(stats["kowiki:drop:duplicate"], 1)
        self.assertEqual(stats["kowiki:drop:url_email_phone"], 1)
        self.assertEqual(len(by["cx"]), 1)
        self.assertEqual(by["massive"][0]["en"], "wake me up at seven tomorrow morning")
        self.assertEqual(by["massive"][0]["license"], "CC BY 4.0")
        self.assertEqual(by["tatoeba"][0]["ko"], "나는 학생이다.")
        self.assertEqual(len(by["policy_news"]), 2)
        self.assertEqual(by["policy_news"][0]["license"], "KOGL Type 1")
        sp = read_jsonl(os.path.join(out, "ko_spacing_synthetic.jsonl"))
        for r in sp:
            self.assertEqual(r["input"].replace(" ", ""), r["output"].replace(" ", ""))
            self.assertNotEqual(r["input"], r["output"])


if __name__ == "__main__":
    unittest.main()
