import json

from breakfast.detection import labels


def row(detected, corrected, confirmed=False, uncertain=False, margin=3.0, detected_at=None, corrected_at=None):
    r = {"t": "2026-10-16T10:00:00", "index": 0, "detected": detected, "corrected": corrected, "confirmed": confirmed,
         "detection": {"uncertain": uncertain, "margin": margin, "cams": 3, "agree": 3}}
    if detected_at:
        r["detected_at"], r["corrected_at"] = detected_at, corrected_at
    return r


class TestMistakeKind:
    def test_kinds(self):
        assert labels.mistake_kind("S20", "T20") == "ring"
        assert labels.mistake_kind("S20", "S1") == "neighbour" and labels.mistake_kind("S20", "S5") == "neighbour"
        assert labels.mistake_kind("S20", "S3") == "other"
        assert labels.mistake_kind("25", "S5") == "bull" and labels.mistake_kind("D8", "50") == "bull"
        assert labels.mistake_kind("M20", "S5") == "miss" and labels.mistake_kind("S5", "0") == "miss"


class TestSummarize:
    def test_nothing_gives_empty_numbers(self):
        s = labels.summarize([])
        assert s["looked_at"] == 0 and s["wrong_share"] is None and s["offset_mm"] is None and s["bias_mm"] is None

    def test_counts_right_and_wrong_and_the_flag(self):
        s = labels.summarize([
            row("T20", "T20", confirmed=True, uncertain=True),      # a confirmation of an older version: not corrected
            row("S5", "S5"),                                         # corrected to the same field: it was right
            row("D16", "S16", uncertain=True, margin=0.6),
            row("S1", "S18", margin=2.5),
            {"t": "2026-12-03T20:00:00", "kind": "mark", "count": 1},  # a note, not a dart
        ])
        assert (s["looked_at"], s["right"], s["wrong"]) == (4, 2, 2)
        assert s["wrong_share"] == 0.5
        assert s["wrong_and_flagged"] == 1
        assert s["mistakes"] == {"ring": 1, "neighbour": 1}
        assert {(p["detected"], p["corrected"]) for p in s["pairs"]} == {("D16", "S16"), ("S1", "S18")}

    def test_margin_buckets_count_looked_at_and_wrong(self):
        s = labels.summarize([row("D16", "S16", margin=0.6), row("T20", "T20", confirmed=True, margin=0.8),
                              row("S1", "S18", margin=2.5)])
        by = {b["from_mm"]: (b["looked_at"], b["wrong"]) for b in s["by_margin"]}
        assert by == {0.0: (2, 1), 1.0: (0, 0), 2.0: (1, 1), 4.0: (0, 0)}

    def test_distance_and_shift_of_corrected_spots(self):
        s = labels.summarize([
            row("S20", "T20", detected_at={"x": 0.0, "y": 0.50}, corrected_at={"x": 0.0, "y": 0.60}),     # 17 mm up
            row("S20", "S20", detected_at={"x": 0.1, "y": 0.50}, corrected_at={"x": 0.1, "y": 0.51}),     # 1.7 mm up
            row("S20", "S20"),                                                                            # no spots
        ])
        assert s["offset_mm"]["n"] == 2 and s["offset_mm"]["max"] == 17.0
        assert s["bias_mm"] == {"x": 0.0, "y": 9.35}


class TestRead:
    def test_a_missing_file_and_a_damaged_line_are_survived(self, tmp_path):
        assert labels.read(tmp_path / "none.jsonl") == []
        p = tmp_path / "labels.jsonl"
        p.write_text(json.dumps(row("S5", "S5", confirmed=True)) + "\n{broken\n" + json.dumps(row("S1", "S18")) + "\n")
        assert [r["detected"] for r in labels.read(p)] == ["S5", "S1"]
        assert labels.summary_of(p)["looked_at"] == 2


class TestDartLog:
    def test_a_dart_that_was_not_corrected_counts_as_right(self, tmp_path):
        def dart(bundle, margin):
            return {"field": "S20", "detection": {"bundle": bundle, "uncertain": False, "margin": margin}}
        (tmp_path / "darts.jsonl").write_text("".join(json.dumps(dart(f"000{i}-dart", m)) + "\n"
                                                      for i, m in enumerate((0.5, 0.6, 1.5, 3.0, 5.0))))
        wrong = row("S20", "S1", margin=0.6)
        unseen = {"t": "2026-11-06T10:00:00", "index": 2, "detected": "", "corrected": "T5", "detection": None, "unseen": True}
        (tmp_path / "labels.jsonl").write_text("".join(json.dumps(r) + "\n" for r in (wrong, row("S20", "S20", confirmed=True), unseen)))
        s = labels.summary_of(tmp_path / "labels.jsonl", tmp_path / "darts.jsonl")
        assert (s["darts"], s["right"], s["wrong"], s["unseen"]) == (5, 4, 1, 1)   # the hand-entered dart is neither right nor wrong
        assert s["wrong_share"] == 0.2
        assert {b["from_mm"]: (b["darts"], b["wrong"]) for b in s["by_margin"]} == {0.0: (2, 1), 1.0: (1, 0), 2.0: (1, 0), 4.0: (1, 0)}
        assert labels.summary_of(tmp_path / "labels.jsonl")["unseen"] == 1 and "darts" not in labels.summary_of(tmp_path / "labels.jsonl")


class TestWorkerLog:
    def _worker(self, tmp_path):
        import queue, threading
        from breakfast.detection import worker as wk
        w = object.__new__(wk.Worker)
        w.base, w.session, w.out, w.notes, w.lock = tmp_path, tmp_path / "events" / "session-1", queue.Queue(), [], threading.Lock()
        w.clips, w.seq = None, 5
        w.tracker = type("T", (), {"throws": [{"segment": {"name": "S20"}, "coords": {"x": 0.0, "y": 0.5},
                                               "detection": {"uncertain": True, "margin": 1.0, "bundle": "0001-dart"}}], "count": 1})()
        return w

    def test_a_counted_dart_is_logged_and_a_dart_beyond_the_counted_ones_is_an_unseen_label(self, tmp_path):
        w = self._worker(tmp_path)
        ev = type("E", (), {"count": 1, "throw": w.tracker.throws[0]})()
        w._log_dart(ev)
        d = [json.loads(l) for l in (tmp_path / "darts.jsonl").read_text().splitlines()]
        assert d[0]["field"] == "S20" and d[0]["session"] == "session-1" and d[0]["detection"]["bundle"] == "0001-dart"
        assert w.label(1, "T5") is True                                      # the second dart was not counted: entered by hand
        assert w.label(2, "T5") is False and w.label(1, "") is False
        l = [json.loads(x) for x in (tmp_path / "labels.jsonl").read_text().splitlines()]
        assert len(l) == 1 and l[0]["unseen"] is True and l[0]["corrected"] == "T5" and l[0]["detected"] == ""

    def test_a_correction_finds_its_dart_by_position_also_among_the_pulled_ones(self, tmp_path):
        w = self._worker(tmp_path)
        pulled = {"segment": {"name": "S1"}, "coords": {"x": 0.1, "y": 0.6}, "detection": {"uncertain": False, "bundle": "0000-dart"}}
        w.tracker.gone = [pulled]
        assert w.label_at({"x": 0.1, "y": 0.6}, "T1", {"x": 0.11, "y": 0.61}) is True
        assert w.label_at({"x": 0.0, "y": 0.5}, "D20") is True                    # still on the board
        assert w.label_at({"x": 0.3, "y": 0.3}, "S5") is False                    # no dart there: nothing is written
        assert w.label_unseen("S5", {"x": 0.2, "y": 0.5}) is True                 # entered by hand
        l = [json.loads(x) for x in (tmp_path / "labels.jsonl").read_text().splitlines()]
        assert [(r["detected"], r["corrected"], r["index"], r.get("unseen")) for r in l] == [("S1", "T1", None, None), ("S20", "D20", None, None),
                                                                                         ("", "S5", None, True)]
        assert l[0]["detection"]["bundle"] == "0000-dart" and l[0]["corrected_at"] == {"x": 0.11, "y": 0.61}
        s = labels.summarize(l)
        assert (s["wrong"], s["unseen"]) == (2, 1)

    def test_a_bounce_and_a_mark_are_labels_with_their_place(self, tmp_path):
        from types import SimpleNamespace
        w = self._worker(tmp_path)
        w.clips = SimpleNamespace(last_name="clip-0007-190000", note_event=lambda *a, **k: None)
        added = []
        w.tracker.add_bouncer = lambda: added.append(1) or {"segment": {"name": "M20"}}
        assert w.bouncer() is True and added == [1]
        w.tracker.add_bouncer = lambda: None                                 # the turn is full
        assert w.bouncer() is False
        assert w.mark() is True
        l = [json.loads(x) for x in (tmp_path / "labels.jsonl").read_text().splitlines()]
        assert [r["kind"] for r in l] == ["bouncer", "mark"]
        assert l[0]["session"] == "session-1" and l[0]["clip"] == "clip-0007-190000" and l[0]["event"] == 4
        assert w.out.get_nowait()["data"]["event"] == "Dart confirmed"


class TestCounterReset:
    def _files(self, tmp_path):
        darts = [{"t": t, "field": "S20", "detection": {"margin": m}} for t, m in
                 (("2026-12-01T10:00:00", 0.5), ("2026-12-01T10:00:05", 3.0), ("2026-12-10T20:00:00", 0.5), ("2026-12-10T20:00:04", 5.0))]
        (tmp_path / "darts.jsonl").write_text("".join(json.dumps(d) + "\n" for d in darts))
        early = {**row("S20", "S1", margin=0.5), "t": "2026-12-01T10:00:10"}
        late = {**row("S20", "T20", margin=0.5), "t": "2026-12-10T20:00:30"}
        (tmp_path / "labels.jsonl").write_text("".join(json.dumps(r) + "\n" for r in (early, late)))

    def test_before_the_first_reset_since_reset_is_the_total(self, tmp_path):
        self._files(tmp_path)
        c = labels.counters(tmp_path)
        assert c["since_reset"]["start"] is None
        assert {k: v for k, v in c["since_reset"].items() if k != "start"} == c["total"]
        assert (c["total"]["darts"], c["total"]["wrong"]) == (4, 2)
        assert c["total"]["since"] == "2026-12-01T10:00:00"                 # the first counted dart

    def test_a_reset_counts_only_what_came_after_and_keeps_the_closed_period(self, tmp_path):
        self._files(tmp_path)
        before = (tmp_path / "darts.jsonl").read_text(), (tmp_path / "labels.jsonl").read_text()
        closed = labels.reset_counter(tmp_path, now="2026-12-05T12:00:00")
        assert (closed["start"], closed["end"]) == (None, "2026-12-05T12:00:00")
        assert (closed["summary"]["darts"], closed["summary"]["wrong"]) == (2, 1)
        c = labels.counters(tmp_path)
        assert c["since_reset"]["start"] == "2026-12-05T12:00:00"
        s = c["since_reset"]
        assert (s["darts"], s["right"], s["wrong"], s["wrong_share"]) == (2, 1, 1, 0.5)
        assert s["mistakes"] == {"ring": 1}
        assert {b["from_mm"]: (b["darts"], b["wrong"]) for b in s["by_margin"]}[0.0] == (1, 1)
        assert (c["total"]["darts"], c["total"]["wrong"]) == (4, 2)         # the total is never reset
        assert ((tmp_path / "darts.jsonl").read_text(), (tmp_path / "labels.jsonl").read_text()) == before

    def test_the_next_reset_closes_the_period_from_the_last_one(self, tmp_path):
        self._files(tmp_path)
        labels.reset_counter(tmp_path, now="2026-12-05T12:00:00")
        second = labels.reset_counter(tmp_path, now="2026-12-11T08:00:00")
        assert (second["start"], second["summary"]["darts"]) == ("2026-12-05T12:00:00", 2)
        assert len(labels.read(tmp_path / "resets.jsonl")) == 2
        assert labels.counters(tmp_path)["since_reset"]["darts"] == 0

    def test_a_correction_after_the_reset_of_a_dart_before_it_counts_by_its_own_time(self, tmp_path):
        self._files(tmp_path)
        labels.reset_counter(tmp_path, now="2026-12-10T20:00:10")         # between the last dart and its correction
        s = labels.counters(tmp_path)["since_reset"]
        assert (s["darts"], s["wrong"]) == (0, 1)
