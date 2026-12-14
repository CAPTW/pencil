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
                        '{"edits":[["안됩니다","x"],["됩니다. 발","y"]]}', '{"edits":[["","x"]]}',
                        '{"edits":[["안됩니다","안됩니다"]]}'):
            with self.assertRaises(sp.ProtocolError, msg=content):
                sp.parse_edits(content, src)


class Duplicates(unittest.TestCase):
    """The same sentence twice in one document is corrected the same way."""

    def edits(self, pairs, src):
        return sp.parse_edits(json.dumps({"edits": pairs}, ensure_ascii=False), src)

    def reason(self, pairs, src):
        with self.assertRaises(sp.ProtocolError) as cm:
            self.edits(pairs, src)
        return str(cm.exception)

    def test_identical_sentence_twice_fixed_in_both(self):
        src = "보내면 안됩니다. 오늘은 맑습니다. 보내면 안됩니다."
        self.assertEqual(self.edits([["안됩니다", "안 됩니다"]], src),
                         "보내면 안 됩니다. 오늘은 맑습니다. 보내면 안 됩니다.")
        src = "There is three open issues.\n\nThere is three open issues."
        self.assertEqual(self.edits([["is three", "are three"]], src),
                         "There are three open issues.\n\nThere are three open issues.")

    def test_three_copies_and_a_second_edit(self):
        src = "A student have left. B is fine. A student have left. A student have left."
        self.assertEqual(self.edits([["student have", "student has"], ["B is", "B is now"]], src),
                         "A student has left. B is now fine. A student has left. A student has left.")

    def test_repeated_multi_sentence_span(self):
        src = "발생할수 있습니다. 확인하세요. 발생할수 있습니다. 확인하세요."
        self.assertEqual(self.edits([["발생할수 있습니다. 확인", "발생할 수 있습니다. 확인"]], src),
                         "발생할 수 있습니다. 확인하세요. 발생할 수 있습니다. 확인하세요.")

    def test_span_inside_a_different_sentence_is_not_changed_by_accident(self):
        src = "There is three open issues. This is three times faster."
        self.assertEqual(self.reason([["is three", "are three"]], src), "edit_ambiguous")
        src = "보내면 안됩니다. 지금은 안됩니다만 내일은 됩니다."
        self.assertEqual(self.reason([["안됩니다", "안 됩니다"]], src), "edit_ambiguous")
        # Same sentence twice plus a different sentence that shares the words:
        # a short span is rejected, a span with enough context fixes only the copies.
        src = "There is three open issues. This is three times faster. There is three open issues."
        self.assertEqual(self.reason([["is three", "are three"]], src), "edit_ambiguous")
        self.assertEqual(self.edits([["There is three", "There are three"]], src),
                         "There are three open issues. This is three times faster. There are three open issues.")

    def test_same_words_at_a_different_offset_in_identical_sentences(self):
        # "가" appears twice inside each identical sentence: different offsets, so ambiguous.
        src = "가나가다. 가나가다."
        self.assertEqual(self.reason([["가", "카"]], src), "edit_ambiguous")

    def test_overlapping_and_nested_spans_are_rejected(self):
        src = "보내면 안됩니다. 보내면 안됩니다."
        self.assertEqual(self.reason([["안됩니다", "안 됩니다"], ["됩니다", "된다"]], src), "edit_overlap")
        self.assertEqual(self.reason([["보내면 안됩니다", "보내면 안 됩니다"], ["면 안", "면 절대 안"]], src),
                         "edit_overlap")
        self.assertEqual(self.reason([["aa", "b"]], "aaa."), "edit_ambiguous")  # self-overlap

    def test_duplicate_and_conflicting_pairs(self):
        src = "보내면 안됩니다. 보내면 안됩니다."
        self.assertEqual(self.edits([["안됩니다", "안 됩니다"], ["안됩니다", "안 됩니다"]], src),
                         "보내면 안 됩니다. 보내면 안 됩니다.")
        self.assertEqual(self.reason([["안됩니다", "안 됩니다"], ["안됩니다", "안돼요"]], src), "edit_conflict")

    def test_edit_limit(self):
        src = " ".join(f"문장{i}입니다." for i in range(20))
        pairs = [[f"문장{i}입", f"문장 {i}입"] for i in range(17)]
        self.assertEqual(self.reason(pairs, src), "edit_limit")

    def test_unify_sentence_level_changes(self):
        s = ["A is.", "B.", "A is.", "A is."]
        out, propagated, conflicts = sp.unify_duplicates(s, {2: "A are."})
        self.assertEqual(out, {0: "A are.", 2: "A are.", 3: "A are."})
        self.assertEqual((propagated, conflicts), (2, 0))
        out, propagated, conflicts = sp.unify_duplicates(s, {0: "A are.", 3: "A was."})
        self.assertEqual(out, {0: "A are.", 2: "A are.", 3: "A are."})
        self.assertEqual((propagated, conflicts), (1, 1))
        self.assertEqual(sp.unify_duplicates(s, {1: "B!"}), ({1: "B!"}, 0, 0))
        segs = sp.split_sentences("A is. B. A is.")
        self.assertEqual(sp.apply_sentence_changes(segs, sp.unify_duplicates(["A is.", "B.", "A is."], {0: "A are."})[0]),
                         "A are. B. A are.")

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
