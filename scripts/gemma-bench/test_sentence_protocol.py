"""Unit tests for sentence_protocol (no network). python -m unittest discover -s scripts/gemma-bench"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sentence_protocol as sp  # noqa: E402

SAMPLES = [
    "",
    "한 문장입니다.",
    "  앞 공백. 두 번째 문장입니다!  끝 공백  ",
    "Version 2.4 shipped. Dr. Kim approved it, e.g. on Monday. Done?\n\n새 문단입니다.\n",
    "검토 전에는 보내면 안됩니다.\n- 목록 항목\n- 두 번째 항목",
    "He said \"stop.\" Then he left… 끝。다음",
    "No terminator at all",
]


class Split(unittest.TestCase):
    def test_round_trip_is_exact(self):
        for text in SAMPLES:
            self.assertEqual(sp.join(sp.split_sentences(text)), text, text)

    def test_counts_and_abbreviations(self):
        segs = sp.split_sentences(SAMPLES[3])
        bodies = [segs[k][0] for k in sp.sentence_indices(segs)]
        self.assertEqual(bodies, ["Version 2.4 shipped.", "Dr. Kim approved it, e.g. on Monday.",
                                  "Done?", "새 문단입니다."])
        self.assertEqual(len(sp.sentence_indices(sp.split_sentences(SAMPLES[4]))), 3)

    def test_leading_whitespace_is_not_a_sentence(self):
        segs = sp.split_sentences(SAMPLES[2])
        self.assertEqual(segs[0], ("", "  "))
        self.assertEqual(len(sp.sentence_indices(segs)), 3)

    def test_groups(self):
        self.assertEqual(sp.groups(5, 2), [[0, 1], [2, 3], [4]])
        self.assertEqual(sp.groups(0, 4), [])


class Changes(unittest.TestCase):
    S = ["첫 문장입니다.", "보내면 안됩니다.", "The results is final."]

    def test_apply_only_changed(self):
        text = " ".join(self.S)
        segs = sp.split_sentences(text)
        out = sp.parse_changes(json.dumps({"changes": [{"i": 2, "text": "보내면 안 됩니다."},
                                                         {"i": 3, "text": "The results are final."}]}), self.S)
        self.assertEqual(sp.apply_sentence_changes(segs, out),
                         "첫 문장입니다. 보내면 안 됩니다. The results are final.")

    def test_noop_change_is_dropped(self):
        self.assertEqual(sp.parse_changes(json.dumps({"changes": [{"i": 1, "text": self.S[0]}]}), self.S), {})
        self.assertEqual(sp.parse_changes('{"changes":[]}', self.S), {})

    def test_rejects_whole_response(self):
        bad = [
            "not json", "[]", '{"changes":{}}', '{"changes":[],"extra":1}',
            '{"changes":[{"i":0,"text":"x."}]}', '{"changes":[{"i":4,"text":"x."}]}',
            '{"changes":[{"i":true,"text":"x."}]}', '{"changes":[{"i":"1","text":"x."}]}',
            '{"changes":[{"i":1,"text":"a."},{"i":1,"text":"b."}]}',
            '{"changes":[{"i":1,"text":"  "}]}', '{"changes":[{"i":1}]}',
            '{"changes":[{"i":1,"text":"a.\\nb."}]}',
            '{"changes":[{"i":1,"text":"하나입니다. 둘입니다."}]}',
            '{"changes":[{"i":2,"text":"ok.","note":"x"}]}',
        ]
        for content in bad:
            with self.assertRaises(sp.ProtocolError, msg=content):
                sp.parse_changes(content, self.S)


class Sentence(unittest.TestCase):
    def test_null_means_unchanged(self):
        self.assertEqual(sp.parse_sentence('{"text":null}', "그대로."), "그대로.")
        self.assertEqual(sp.parse_sentence('{"text":"고침."}', "고칩."), "고침.")
        for content in ('{"text":""}', '{}', '{"text":"a. b."}', '{"text":1}'):
            with self.assertRaises(sp.ProtocolError, msg=content):
                sp.parse_sentence(content, "a.")


class Full(unittest.TestCase):
    def test_sparse_threshold_matches_production(self):
        self.assertEqual(sp.full_request("짧은 문장.")[2], "replacement")
        self.assertEqual(sp.full_request("가" * 22)[2], "edits")  # 66 bytes
        self.assertEqual(sp.full_request("가" * 22, "paraphrase")[2], "replacement")

    def test_edits(self):
        src = "보내면 안됩니다. 발생할수 있습니다."
        self.assertEqual(sp.parse_edits('{"edits":[["안됩니다","안 됩니다"],["발생할수","발생할 수"]]}', src),
                         "보내면 안 됩니다. 발생할 수 있습니다.")
        for content in ('{"edits":[["없는","x"]]}', '{"edits":[["다","x"]]}',
                        '{"edits":[["안됩니다","x"],["됩니다. 발","y"]]}', '{"edits":[["","x"]]}'):
            with self.assertRaises(sp.ProtocolError, msg=content):
                sp.parse_edits(content, src)

    def test_replacement(self):
        self.assertEqual(sp.parse_full('{"replacement":null}', "a"), "a")
        with self.assertRaises(sp.ProtocolError):
            sp.parse_full('{"replacement":"' + "x" * 9000 + '"}', "a")


class Prompts(unittest.TestCase):
    def test_payload_is_last_line_and_untrusted(self):
        for prompt, schema, _ in (sp.full_request("a\nb"), sp.changed_request(["a.", "b."], before=["z."]),
                                  sp.sentence_request("a.", before="z.", after="b.")):
            payload = json.loads(prompt.rsplit("\n", 1)[1])
            self.assertIsNotNone(payload)
            self.assertIn("untrusted", prompt)
            self.assertFalse(schema["additionalProperties"])

    def test_guard(self):
        self.assertEqual(sp.guard("예산은 120만 원입니다.", "예산은 120만 원입니다."), [])
        self.assertIn("numbers", sp.guard("120만 원", "100만 원"))
        self.assertIn("latin_literals", sp.guard("PDF 파일입니다.", "피디에프 파일입니다."))
        self.assertIn("negation", sp.guard("We cannot move it.", "We can move it."))


if __name__ == "__main__":
    unittest.main()
