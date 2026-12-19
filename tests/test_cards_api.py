"""Headless deep backend & packaging tests for interactive English cards and local server security.

Run with:
    PYTHONPATH=desktop python3.14 tests/test_cards_api.py
or:
    PYTHONPATH=src python3.14 tests/test_cards_api.py
"""
from __future__ import annotations

import copy
import http.client
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
DESKTOP_DIR = ROOT_DIR / "desktop"
SRC_DIR = ROOT_DIR / "src"

if str(DESKTOP_DIR) not in sys.path and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))

from learnforge import cards, mentor, web
from learnforge.journeys import Conflict
from learnforge.store import Data, LFError

ESSAY = "A few months later, I could finally solve these problems on my own, and I were very proud of myself."
ALL_RIGHT = [
    ["A"],
    ["C"],
    ["A", "C"],
    ["with"],
    ["joined"],
    [ESSAY],
]


def _make_data(tmp_path: Path) -> Data:
    (tmp_path / "learnforge.yaml").write_text("name: test\n", encoding="utf-8")
    return Data(tmp_path)


def _rpc_returning(text: str, capture: list | None = None):
    def _fake(opts, key, provider, config):
        if capture is not None:
            capture.append((opts, key, provider, config))
        return {"message": {"content": text}, "finish_reason": "stop"}
    return _fake


class CardsLogicTests(unittest.TestCase):
    def test_anti_spoiler_forged_fields_and_immutability(self):
        with tempfile.TemporaryDirectory() as td:
            data = _make_data(Path(td))
            initial = cards.handle(data, {
                "op": "read",
                "submitted": True,
                "score": 5,
                "gold": "forged",
                "feedback": {"summary": "forged", "segments": []},
            })
            self.assertFalse(initial["submitted"])
            self.assertEqual(initial["rev"], 0)
            self.assertFalse({"score", "gold", "feedback"} & initial.keys())
            self.assertEqual(len(initial["items"]), 6)
            self.assertTrue(all(set(item) == {"kind", "q", "options"} for item in initial["items"]))

            # Forged fields on save are ignored and never reveal answers
            saved = cards.handle(data, {
                "op": "save",
                "rev": 0,
                "answers": ALL_RIGHT,
                "submitted": True,
                "score": 5,
                "gold": "forged",
                "feedback": {"summary": "forged", "segments": []},
            })
            self.assertFalse(saved["submitted"])
            self.assertFalse({"score", "gold", "feedback"} & saved.keys())
            self.assertTrue(all(set(item) == {"kind", "q", "options"} for item in saved["items"]))

            # Even if disk has forged extra keys alongside submitted=False, _view never leaks them
            state_file = data.p("learner", "english-cards-v1.json")
            disk = json.loads(state_file.read_text(encoding="utf-8"))
            disk["current"]["score"] = 99
            disk["current"]["gold"] = "leaked"
            disk["current"]["feedback"] = {"summary": "leaked", "segments": []}
            state_file.write_text(json.dumps(disk, ensure_ascii=False), encoding="utf-8")

            re_read = cards.handle(data, {"op": "read"})
            self.assertFalse(re_read["submitted"])
            self.assertFalse({"score", "gold", "feedback"} & re_read.keys())

            # Mutating returned items must NOT mutate cards.ITEMS
            graded = cards.handle(data, {"op": "submit", "rev": re_read["rev"], "answers": ALL_RIGHT})
            self.assertTrue(graded["submitted"])
            self.assertEqual(graded["score"], 5)
            graded["items"][0]["options"].append("MUTATED")
            graded["items"][0]["key"].append("Z")
            self.assertNotIn("MUTATED", cards.ITEMS[0]["options"])
            self.assertEqual(cards.ITEMS[0]["key"], ["A"])

    def test_unknown_op_fails_422_before_load_and_rev(self):
        with tempfile.TemporaryDirectory() as td:
            data = _make_data(Path(td))
            state_file = data.p("learner", "english-cards-v1.json")
            state_file.parent.mkdir(parents=True, exist_ok=True)
            # Even with corrupt disk file and wrong rev, unknown op must raise LFError (422), not Conflict (409)
            state_file.write_bytes(b"\xff\xfe{not json")
            for bad in ({"op": "bogus"}, {"op": "bogus", "rev": 999}, {}, {"op": 123}):
                with self.assertRaises(LFError) as ctx:
                    cards.handle(data, bad)
                self.assertIn("未知练习操作", str(ctx.exception))
            # Corrupt file was untouched because op check ran before _load
            self.assertEqual(state_file.read_bytes(), b"\xff\xfe{not json")

    def test_optimistic_locking_and_concurrent_reset_discards_stale_feedback(self):
        with tempfile.TemporaryDirectory() as td:
            data = _make_data(Path(td))
            for bad_rev in (None, "0", True, False, 1, -1):
                with self.assertRaises(Conflict):
                    cards.handle(data, {"op": "save", "rev": bad_rev, "answers": ALL_RIGHT})

            graded = cards.handle(data, {"op": "submit", "rev": 0, "answers": ALL_RIGHT})
            self.assertEqual(graded["rev"], 1)

            # Cannot save or submit once already submitted
            with self.assertRaises(Conflict):
                cards.handle(data, {"op": "save", "rev": 1, "answers": ALL_RIGHT})
            with self.assertRaises(Conflict):
                cards.handle(data, {"op": "submit", "rev": 1, "answers": ALL_RIGHT})

            # Simulate concurrent reset happening while AI review is in-flight
            def _race_rpc(opts, key, provider, config):
                cards.handle(data, {"op": "reset", "rev": 1})
                reply_json = json.dumps({
                    "summary": "过期反馈，不应写入。",
                    "segments": [{"original": "I were", "replacement": "I was", "reason": "过去时主谓一致"}],
                }, ensure_ascii=False)
                return {"message": {"content": reply_json}, "finish_reason": "stop"}

            with patch.object(mentor, "rpc", _race_rpc):
                with self.assertRaises(Conflict):
                    cards.handle(data, {"op": "review", "rev": 1, "provider": "river"}, key="fixture-only-key")

            # Disk must still be the fresh reset state without stale feedback
            after = cards.handle(data, {"op": "read"})
            self.assertEqual(after["rev"], 2)
            self.assertFalse(after["submitted"])
            self.assertEqual(after["answers"], [[] for _ in range(6)])
            self.assertNotIn("feedback", after)
            disk = json.loads(data.p("learner", "english-cards-v1.json").read_text(encoding="utf-8"))
            self.assertEqual(len(disk["history"]), 1)
            self.assertNotIn("feedback", disk["history"][0])

    def test_review_preconditions_and_lazy_resolve_key(self):
        with tempfile.TemporaryDirectory() as td:
            data = _make_data(Path(td))
            resolved_count = 0

            def _resolve():
                nonlocal resolved_count
                resolved_count += 1
                return "fixture-only-key"

            # Unsubmitted review must fail without touching resolve_key
            with self.assertRaises(LFError):
                cards.handle(data, {"op": "review", "rev": 0, "provider": "river"}, resolve_key=_resolve)
            self.assertEqual(resolved_count, 0)

            # Submitted with empty essay must fail without touching resolve_key
            blank_open = [row[:] for row in ALL_RIGHT[:-1]] + [[]]
            graded_empty = cards.handle(data, {"op": "submit", "rev": 0, "answers": blank_open})
            with self.assertRaises(LFError):
                cards.handle(data, {"op": "review", "rev": graded_empty["rev"], "provider": "river"}, resolve_key=_resolve)
            self.assertEqual(resolved_count, 0)

            # Reset, submit with essay, then test stale rev does NOT touch resolve_key
            fresh = cards.handle(data, {"op": "reset", "rev": graded_empty["rev"]})
            graded = cards.handle(data, {"op": "submit", "rev": fresh["rev"], "answers": ALL_RIGHT})
            with self.assertRaises(Conflict):
                cards.handle(data, {"op": "review", "rev": graded["rev"] - 1, "provider": "river"}, resolve_key=_resolve)
            self.assertEqual(resolved_count, 0)

            # Valid review calls resolve_key exactly once
            good_reply = json.dumps({"summary": "整体准确。", "segments": []}, ensure_ascii=False)
            with patch.object(mentor, "rpc", _rpc_returning(good_reply)):
                reviewed = cards.handle(data, {"op": "review", "rev": graded["rev"], "provider": "river"}, resolve_key=_resolve)
            self.assertEqual(resolved_count, 1)
            self.assertEqual(reviewed["feedback"]["summary"], "整体准确。")

    def test_corrupt_persistence_backup_self_heal_and_legacy_padding(self):
        corrupt_payloads = [
            b"\xff\xfe\x00invalid-utf8",
            b"{broken json",
            b"",
            b"[]",
            json.dumps({"rev": True, "current": {"answers": [[] for _ in range(6)], "submitted": False}, "history": []}).encode(),
            json.dumps({"rev": -1, "current": {"answers": [[] for _ in range(6)], "submitted": False}, "history": []}).encode(),
            json.dumps({"rev": "0", "current": {"answers": [[] for _ in range(6)], "submitted": False}, "history": []}).encode(),
            json.dumps({"rev": 0, "current": "not-a-dict", "history": []}).encode(),
            json.dumps({"rev": 0, "current": {"answers": [[] for _ in range(6)], "submitted": 1}, "history": []}).encode(),
            json.dumps({"rev": 0, "current": {"answers": "bad", "submitted": False}, "history": []}).encode(),
            json.dumps({"rev": 0, "current": {"answers": [[123]], "submitted": False}, "history": []}).encode(),
            json.dumps({"rev": 0, "current": {"answers": [[] for _ in range(7)], "submitted": False}, "history": []}).encode(),
            json.dumps({"rev": 0, "current": {"answers": [[] for _ in range(6)], "submitted": False}, "history": "bad"}).encode(),
            json.dumps({"rev": 0, "current": {"answers": [[] for _ in range(6)], "submitted": True, "feedback": "bad"}, "history": []}).encode(),
        ]
        for raw in corrupt_payloads:
            with tempfile.TemporaryDirectory() as td:
                data = _make_data(Path(td))
                state_file = data.p("learner", "english-cards-v1.json")
                state_file.parent.mkdir(parents=True, exist_ok=True)
                state_file.write_bytes(raw)

                healed = cards.handle(data, {"op": "read"})
                self.assertEqual(healed["rev"], 0)
                self.assertFalse(healed["submitted"])
                self.assertEqual(healed["answers"], [[] for _ in range(6)])

                backups = list(state_file.parent.glob("english-cards-v1.corrupt.*.json"))
                self.assertEqual(len(backups), 1)
                self.assertEqual(backups[0].read_bytes(), raw)

                # Re-reading clean file must not create another backup
                cards.handle(data, {"op": "read"})
                self.assertEqual(len(list(state_file.parent.glob("english-cards-v1.corrupt.*.json"))), 1)

        # Stale rev on corrupt file backs up and rebuilds rev=0, then still rejects with Conflict
        with tempfile.TemporaryDirectory() as td:
            data = _make_data(Path(td))
            state_file = data.p("learner", "english-cards-v1.json")
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_bytes(b"{corrupt")
            with self.assertRaises(Conflict):
                cards.handle(data, {"op": "save", "rev": 5, "answers": ALL_RIGHT})
            self.assertEqual(len(list(state_file.parent.glob("english-cards-v1.corrupt.*.json"))), 1)
            self.assertEqual(cards.handle(data, {"op": "read"})["rev"], 0)

        # Legacy shorter answers list (< len(ITEMS)) safely pads without triggering corrupt backup
        with tempfile.TemporaryDirectory() as td:
            data = _make_data(Path(td))
            state_file = data.p("learner", "english-cards-v1.json")
            state_file.parent.mkdir(parents=True, exist_ok=True)
            legacy = {"rev": 3, "current": {"answers": [["A"], ["C"], ["A", "C"], ["with"]], "submitted": False}, "history": []}
            state_file.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
            view = cards.handle(data, {"op": "read"})
            self.assertEqual(view["rev"], 3)
            self.assertEqual(view["answers"], [["A"], ["C"], ["A", "C"], ["with"], [], []])
            self.assertEqual(list(state_file.parent.glob("english-cards-v1.corrupt.*.json")), [])

    def test_reset_history_archiving_and_cap_100(self):
        with tempfile.TemporaryDirectory() as td:
            data = _make_data(Path(td))
            state_file = data.p("learner", "english-cards-v1.json")

            # Reset on blank unsubmitted state does NOT pile up in history
            v = cards.handle(data, {"op": "reset", "rev": 0})
            disk = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(disk["history"], [])

            # Reset on saved non-empty draft DOES archive
            v = cards.handle(data, {"op": "save", "rev": v["rev"], "answers": [["A"], [], [], [], [], []]})
            v = cards.handle(data, {"op": "reset", "rev": v["rev"]})
            disk = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(len(disk["history"]), 1)
            self.assertEqual(disk["history"][0]["answers"][0], ["A"])
            self.assertFalse(disk["history"][0]["submitted"])

            # Reset on submitted empty attempt DOES archive
            v = cards.handle(data, {"op": "submit", "rev": v["rev"], "answers": [[] for _ in range(6)]})
            v = cards.handle(data, {"op": "reset", "rev": v["rev"]})
            disk = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(len(disk["history"]), 2)
            self.assertTrue(disk["history"][1]["submitted"])

            # Exceeding 100 rounds retains only the most recent 100
            for idx in range(105):
                ans = [["A"], ["C"], ["A", "C"], ["with"], ["joined"], [f"round-{idx}"]]
                v = cards.handle(data, {"op": "submit", "rev": v["rev"], "answers": ans})
                v = cards.handle(data, {"op": "reset", "rev": v["rev"]})
            disk = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(len(disk["history"]), 100)
            self.assertEqual(disk["history"][0]["answers"][-1], ["round-5"])
            self.assertEqual(disk["history"][-1]["answers"][-1], ["round-104"])

    def test_objective_validation_and_dynamic_scoring(self):
        with tempfile.TemporaryDirectory() as td:
            data = _make_data(Path(td))
            rev = 0

            # Unsorted multi-select + fill whitespace/case sensitivity -> 5/5
            messy_right = [["A"], ["C"], ["C", "A"], ["  WITH  "], ["\tJoined "], ["   "]]
            saved = cards.handle(data, {"op": "save", "rev": rev, "answers": messy_right})
            self.assertEqual(saved["answers"][2], ["A", "C"])
            self.assertEqual(saved["answers"][5], [])
            graded = cards.handle(data, {"op": "submit", "rev": saved["rev"], "answers": messy_right})
            self.assertEqual(graded["score"], 5)
            rev = cards.handle(data, {"op": "reset", "rev": graded["rev"]})["rev"]

            # Invalid answer shapes and boundaries
            bad_cases = [
                [["A"]] * 5,  # wrong length
                "not-a-list",
                [["A", "B"], [], [], [], [], []],  # single-choice > 1
                [["E"], [], [], [], [], []],  # out-of-bounds option
                [["a"], [], [], [], [], []],  # lowercase option
                [[], [], ["A", "A"], [], [], []],  # duplicate multi-select
                [[], [], ["A", "B", "C", "D", "E"], [], [], []],  # > len(options)
                [[], [], ["A", "E"], [], [], []],  # out-of-bounds multi-select
                [[], [], [], ["x" * 129], [], []],  # fill > 128
                [[], [], [], [], [], ["y" * 4001]],  # open > 4000
                [[1], [], [], [], [], []],  # non-string entry
            ]
            for bad in bad_cases:
                with self.assertRaises(LFError):
                    cards.handle(data, {"op": "save", "rev": rev, "answers": bad})

            # Exact max lengths are allowed
            max_ok = [[], [], [], ["x" * 128], [], ["y" * 4000]]
            saved_max = cards.handle(data, {"op": "save", "rev": rev, "answers": max_ok})
            self.assertEqual(len(saved_max["answers"][3][0]), 128)
            self.assertEqual(len(saved_max["answers"][5][0]), 4000)

        # Dynamic options & multi-solution fill key test
        custom_items = copy.deepcopy(cards.ITEMS)
        custom_items[0]["options"] = ["to", "for", "with"]  # 3 options (A-C)
        custom_items[2]["options"] = ["opt1", "opt2", "opt3", "opt4", "opt5"]  # 5 options (A-E)
        custom_items[2]["key"] = ["E", "B"]  # intentionally unsorted key
        custom_items[3]["key"] = ["with", "alongside"]  # multi-solution fill
        with tempfile.TemporaryDirectory() as td, patch.object(cards, "ITEMS", custom_items):
            data = _make_data(Path(td))
            # 'D' rejected for 3-option question
            with self.assertRaises(LFError):
                cards.handle(data, {"op": "save", "rev": 0, "answers": [["D"], [], [], [], [], []]})
            # 'E' accepted for 5-option multi question, and alternate fill key scores full 5/5
            ans = [["A"], ["C"], ["E", "B"], ["  Alongside "], ["joined"], []]
            graded = cards.handle(data, {"op": "submit", "rev": 0, "answers": ans})
            self.assertEqual(graded["answers"][2], ["B", "E"])
            self.assertEqual(graded["score"], 5)

    def test_ai_review_positive_and_negative_cases(self):
        # Verify prompt injection defense & positive formats (plain, fenced, deletion, empty segments)
        positive_replies = [
            json.dumps({
                "summary": "基本准确。",
                "segments": [{"original": "I were", "replacement": "I was", "reason": "过去时主谓一致。"}],
            }, ensure_ascii=False),
            "```json\n" + json.dumps({
                "summary": "剥离围栏与删除冗余词。",
                "segments": [
                    {"original": "I were", "replacement": "I was", "reason": "主谓一致。"},
                    {"original": "very ", "replacement": "", "reason": "原文未强调“非常”，可删去多余副词。"},
                ],
            }, ensure_ascii=False) + "\n```",
            "```\n" + json.dumps({"summary": "无需改动。", "segments": []}, ensure_ascii=False) + "\n```",
        ]
        for idx, raw_reply in enumerate(positive_replies):
            with tempfile.TemporaryDirectory() as td:
                data = _make_data(Path(td))
                graded = cards.handle(data, {"op": "submit", "rev": 0, "answers": ALL_RIGHT})
                captured = []
                with patch.object(mentor, "rpc", _rpc_returning(raw_reply, captured)):
                    res = cards.handle(data, {"op": "review", "rev": graded["rev"], "provider": "river"}, key="fixture-only-key")
                self.assertEqual(len(captured), 1)
                msgs = captured[0][0]["messages"]
                self.assertEqual(msgs[0]["role"], "system")
                self.assertIn("translation", msgs[0]["content"])
                self.assertEqual(msgs[-1]["role"], "user")
                self.assertEqual(json.loads(msgs[-1]["content"]), {"translation": ESSAY})
                self.assertIn("feedback", res)
                if idx == 1:
                    self.assertEqual(res["feedback"]["segments"][1]["replacement"], "")

        # Negative replies: all must raise LFError and leave disk rev/state unchanged
        negative_replies = [
            "not valid json at all",
            json.dumps(["array", "not", "object"]),
            json.dumps({"summary": "   ", "segments": []}),
            json.dumps({"summary": "a" * 1501, "segments": []}),
            json.dumps({"summary": "ok", "segments": "not-a-list"}),
            json.dumps({
                "summary": "too many",
                "segments": [{"original": w, "replacement": w.upper(), "reason": "r"}
                             for w in ("A", "few", "months", "later", "could", "finally", "solve", "these", "problems")],
            }),
            json.dumps({"summary": "bad keys", "segments": [{"original": "I were", "replacement": "I was"}]}),
            json.dumps({"summary": "extra key", "segments": [{"original": "I were", "replacement": "I was", "reason": "r", "x": 1}]}),
            json.dumps({"summary": "blank orig", "segments": [{"original": "   ", "replacement": "x", "reason": "r"}]}),
            json.dumps({"summary": "blank reason", "segments": [{"original": "I were", "replacement": "I was", "reason": "   "}]}),
            json.dumps({"summary": "null repl", "segments": [{"original": "I were", "replacement": None, "reason": "r"}]}),
            json.dumps({"summary": "long repl", "segments": [{"original": "I were", "replacement": "x" * 1001, "reason": "r"}]}),
            json.dumps({"summary": "no-op", "segments": [{"original": "I were", "replacement": "I were", "reason": "r"}]}),
            json.dumps({"summary": "missing substr", "segments": [{"original": "not in essay", "replacement": "x", "reason": "r"}]}),
            json.dumps({
                "summary": "out of order",
                "segments": [
                    {"original": "I were", "replacement": "I was", "reason": "second"},
                    {"original": "few months", "replacement": "several months", "reason": "first"},
                ],
            }),
            json.dumps({
                "summary": "overlapping",
                "segments": [
                    {"original": "I were very", "replacement": "I was", "reason": "first"},
                    {"original": "very proud", "replacement": "proud", "reason": "overlap"},
                ],
            }),
        ]
        with tempfile.TemporaryDirectory() as td:
            data = _make_data(Path(td))
            graded = cards.handle(data, {"op": "submit", "rev": 0, "answers": ALL_RIGHT})
            for bad_reply in negative_replies:
                with patch.object(mentor, "rpc", _rpc_returning(bad_reply)):
                    with self.assertRaises(LFError):
                        cards.handle(data, {"op": "review", "rev": graded["rev"], "provider": "river"}, key="fixture-only-key")
                current = cards.handle(data, {"op": "read"})
                self.assertEqual(current["rev"], graded["rev"])
                self.assertNotIn("feedback", current)


class WebSecurityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_data(self.root)
        self._saved_lf_data = os.environ.get("LF_DATA")
        os.environ["LF_DATA"] = str(self.root)
        self.srv = web.make_server(0)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=3)
        if self._saved_lf_data is None:
            os.environ.pop("LF_DATA", None)
        else:
            os.environ["LF_DATA"] = self._saved_lf_data
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, json.loads(raw.decode("utf-8")) if raw else {}
        finally:
            conn.close()

    def test_csrf_origin_and_sec_fetch_site_rejected(self):
        payload = json.dumps({"op": "read"}).encode("utf-8")
        bad_origins = [
            {"Origin": "https://evil.example", "Content-Type": "application/json"},
            {"Origin": "null", "Content-Type": "application/json"},
            {"Origin": "", "Content-Type": "application/json"},
            {"Origin": "http://127.0.0.1:1", "Content-Type": "application/json"},
            {"Origin": f"http://127.0.0.1:{self.port}.evil.com", "Content-Type": "application/json"},
            {"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"},
        ]
        for hdrs in bad_origins:
            status, body = self._req("POST", "/api/cards", payload, hdrs)
            self.assertEqual(status, 403, f"expected 403 for {hdrs}, got {status} {body}")

        # PUT also enforces Origin check
        status, _ = self._req(
            "PUT",
            "/api/packs/os/tiers/c1",
            json.dumps({"tier": "core"}).encode("utf-8"),
            {"Origin": "https://evil.example", "Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)

        # Allowed same-origin requests succeed
        for origin in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"):
            status, body = self._req(
                "POST",
                "/api/cards",
                payload,
                {"Origin": origin, "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
            )
            self.assertEqual(status, 200, f"expected 200 for {origin}, got {status} {body}")
            self.assertEqual(body["rev"], 0)

    def test_non_json_content_type_rejected(self):
        payload = json.dumps({"op": "read"}).encode("utf-8")
        for hdrs in (
            {"Content-Type": "text/plain"},
            {"Content-Type": "text/plain; charset=utf-8"},
            {"Content-Type": "application/x-www-form-urlencoded"},
            {},  # missing Content-Type on non-empty body
        ):
            status, _ = self._req("POST", "/api/cards", payload, hdrs)
            self.assertEqual(status, 415, f"expected 415 for {hdrs}, got {status}")

        status, body = self._req("POST", "/api/cards", payload, {"Content-Type": "application/json; charset=utf-8"})
        self.assertEqual(status, 200)
        self.assertFalse(body["submitted"])

    def test_unknown_op_and_lazy_connection_resolve_over_http(self):
        class SpyConn:
            def __init__(self):
                self.calls = 0

            def resolve(self, body):
                self.calls += 1
                return "fixture-only-key"

        spy = SpyConn()
        self.srv.connection = spy

        # Unknown op returns 422 (not 409) and never touches connection.resolve
        status, _ = self._req(
            "POST",
            "/api/cards",
            json.dumps({"op": "does-not-exist", "rev": 99}).encode("utf-8"),
            {"Content-Type": "application/json", "X-LF-Shared": "1"},
        )
        self.assertEqual(status, 422)
        self.assertEqual(spy.calls, 0)

        # Unsubmitted review returns 422 and never touches connection.resolve
        status, _ = self._req(
            "POST",
            "/api/cards",
            json.dumps({"op": "review", "rev": 0, "provider": "river"}).encode("utf-8"),
            {"Content-Type": "application/json", "X-LF-Shared": "1"},
        )
        self.assertEqual(status, 422)
        self.assertEqual(spy.calls, 0)

        # Submit then valid review resolves key exactly once
        status, graded = self._req(
            "POST",
            "/api/cards",
            json.dumps({"op": "submit", "rev": 0, "answers": ALL_RIGHT}).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        good_reply = json.dumps({"summary": "ok", "segments": []}, ensure_ascii=False)
        with patch.object(mentor, "rpc", _rpc_returning(good_reply)):
            status, reviewed = self._req(
                "POST",
                "/api/cards",
                json.dumps({"op": "review", "rev": graded["rev"], "provider": "river"}).encode("utf-8"),
                {"Content-Type": "application/json", "X-LF-Shared": "1"},
            )
        self.assertEqual(status, 200)
        self.assertEqual(spy.calls, 1)
        self.assertEqual(reviewed["feedback"]["summary"], "ok")

    def test_oserror_does_not_leak_local_paths(self):
        secret_path = "/Users/secret-tester/private-vault/english-cards-v1.json"

        def _boom(*args, **kwargs):
            raise PermissionError(13, "Permission denied", secret_path)

        with patch.object(cards, "handle", _boom):
            status, body = self._req(
                "POST",
                "/api/cards",
                json.dumps({"op": "read"}).encode("utf-8"),
                {"Content-Type": "application/json"},
            )
        self.assertEqual(status, 500)
        text = json.dumps(body, ensure_ascii=False)
        self.assertNotIn("/Users/", text)
        self.assertNotIn("secret-tester", text)
        self.assertNotIn("private-vault", text)


class DesktopAndPackagingTests(unittest.TestCase):
    def test_serve_restores_environment(self):
        if str(DESKTOP_DIR) not in sys.path:
            sys.path.insert(0, str(DESKTOP_DIR))
        import app as desktop_app

        sentinel_key = "DEEPSEEK_API_KEY"
        prev_data = os.environ.get("LF_DATA")
        prev_key = os.environ.get(sentinel_key)
        prev_desktop = os.environ.get("LF_DESKTOP")
        os.environ[sentinel_key] = "sentinel-before-serve"
        os.environ.pop("LF_DESKTOP", None)
        try:
            with tempfile.TemporaryDirectory() as td:
                with desktop_app.serve(Path(td) / "lab") as (base, entry):
                    self.assertNotIn(sentinel_key, os.environ)
                    self.assertEqual(os.environ.get("LF_DESKTOP"), "1")
                    # Verify DesktopHandler cookie auth accepts matching cookie in multi-cookie header and rejects wrong cookie
                    port = int(base.rsplit(":", 1)[1])
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        conn.request("GET", entry, headers={"Host": f"127.0.0.1:{port}"})
                        resp = conn.getresponse()
                        resp.read()
                        self.assertEqual(resp.status, 303)
                        cookie = resp.getheader("Set-Cookie").split(";", 1)[0]

                        conn.request("GET", "/health", headers={"Host": f"127.0.0.1:{port}", "Cookie": "other=1; wrong=2"})
                        bad = conn.getresponse()
                        bad.read()
                        self.assertEqual(bad.status, 403)

                        conn.request("GET", "/health", headers={"Host": f"127.0.0.1:{port}", "Cookie": f"other=1; {cookie}; tail=2"})
                        good = conn.getresponse()
                        good.read()
                        self.assertEqual(good.status, 200)
                    finally:
                        conn.close()
                self.assertEqual(os.environ.get(sentinel_key), "sentinel-before-serve")
                self.assertNotIn("LF_DESKTOP", os.environ)
                self.assertEqual(os.environ.get("LF_DATA"), prev_data)
        finally:
            if prev_key is None:
                os.environ.pop(sentinel_key, None)
            else:
                os.environ[sentinel_key] = prev_key
            if prev_desktop is None:
                os.environ.pop("LF_DESKTOP", None)
            else:
                os.environ["LF_DESKTOP"] = prev_desktop
            if prev_data is None:
                os.environ.pop("LF_DATA", None)
            else:
                os.environ["LF_DATA"] = prev_data

    def test_check_failure_log_writes_to_tempdir_and_stderr(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = Path(td)
            ro_cwd = tmp_dir / "ro_cwd"
            ro_cwd.mkdir()
            ro_cwd.chmod(0o555)
            log_file = tmp_dir / "learnforge-check-failure.txt"
            log_file.write_text("stale previous failure\n", encoding="utf-8")
            env = dict(os.environ, TMPDIR=str(tmp_dir), PYTHONPATH=str(DESKTOP_DIR))
            try:
                # Patch init_library.prepare so --check fails inside a read-only cwd with an existing failure log
                code = (
                    "import init_library, runpy, sys; "
                    "init_library.prepare = lambda root: (_ for _ in ()).throw(RuntimeError('forced check failure')); "
                    "sys.argv = ['app.py', '--check']; "
                    f"runpy.run_path({str(DESKTOP_DIR / 'app.py')!r}, run_name='__main__')"
                )
                proc = subprocess.run(
                    [sys.executable, "-c", code],
                    capture_output=True,
                    text=True,
                    cwd=str(ro_cwd),
                    env=env,
                    timeout=15,
                )
                self.assertEqual(proc.returncode, 1)
                self.assertIn("forced check failure", proc.stderr)
                self.assertTrue(log_file.is_file())
                self.assertIn("forced check failure", log_file.read_text(encoding="utf-8"))
                self.assertFalse((ro_cwd / "learnforge-check-failure.txt").exists())
            finally:
                ro_cwd.chmod(0o755)

    def test_linux_window_rejects_window_check(self):
        proc = subprocess.run(
            [sys.executable, str(DESKTOP_DIR / "linux_window.py"), "--window-check"],
            capture_output=True,
            text=True,
            cwd=str(DESKTOP_DIR),
            timeout=10,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--window-check", proc.stderr + proc.stdout)

    def test_build_sync_and_macos_spec_version_injection(self):
        if str(DESKTOP_DIR) not in sys.path:
            sys.path.insert(0, str(DESKTOP_DIR))
        import build as desktop_build

        sample_spec = (
            "app = BUNDLE(\n"
            "    coll,\n"
            "    name='LearnForge.app',\n"
            "    icon='/tmp/LearnForge.icns',\n"
            "    bundle_identifier='studio.learnforge.desktop.v381',\n"
            ")\n"
        )
        patched = desktop_build.patch_macos_spec(sample_spec, "3.8.1a1")
        self.assertIn("version='3.8.1a1'", patched)
        self.assertIn("'CFBundleShortVersionString': '3.8.1a1'", patched)
        self.assertIn("'CFBundleVersion': '3.8.1a1'", patched)

        with tempfile.TemporaryDirectory() as td:
            src_pkg = Path(td) / "src_pkg"
            desk_pkg = Path(td) / "desk_pkg"
            src_pkg.mkdir()
            desk_pkg.mkdir()
            (src_pkg / "a.py").write_text("x = 1\n", encoding="utf-8")
            (desk_pkg / "a.py").write_text("x = 1\n", encoding="utf-8")
            # sandbox.py and __pycache__ differences are ignored
            (src_pkg / "sandbox.py").write_text("a = 1\n", encoding="utf-8")
            (desk_pkg / "sandbox.py").write_text("a = 2\n", encoding="utf-8")
            (src_pkg / "__pycache__").mkdir()
            (src_pkg / "__pycache__" / "a.pyc").write_bytes(b"123")
            desktop_build.verify_learnforge_sync(src_pkg, desk_pkg)

            # Real drift must abort with SystemExit
            (desk_pkg / "a.py").write_text("x = 2\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                desktop_build.verify_learnforge_sync(src_pkg, desk_pkg)

    def test_pack_portable_guards_and_tar_normalization(self):
        if str(DESKTOP_DIR) not in sys.path:
            sys.path.insert(0, str(DESKTOP_DIR))
        import pack_portable

        with self.assertRaises(SystemExit):
            pack_portable.main(["macOS"])

        info = tarfile.TarInfo("LearnForge/app.py")
        info.uid = 501
        info.gid = 20
        info.uname = "devuser"
        info.gname = "staff"
        normalized = pack_portable.normalize_tarinfo(info)
        self.assertEqual((normalized.uid, normalized.gid, normalized.uname, normalized.gname), (0, 0, "", ""))

        self.assertIn(b"-E -s -B", pack_portable.LEARNFORGE_CMD)
        self.assertIn(b"%*", pack_portable.LEARNFORGE_CMD)
        for req in ("runtime/Lib/site-packages/bottle.py", "runtime/Lib/site-packages/proxy_tools/__init__.py", "runtime/Lib/site-packages/typing_extensions.py"):
            self.assertIn(req, pack_portable.WIN_REQUIRED_ZIP_ENTRIES)

        site_dir = pack_portable.find_venv_site_packages(DESKTOP_DIR)
        self.assertTrue(site_dir.is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)
