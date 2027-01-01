"""Saving the pictures of the dart detection is a choice, and what is saved can be listed, deleted and exported."""
import io
import json
import queue
import threading
import zipfile

import numpy as np
import pytest
from starlette.testclient import TestClient

from breakfast.detection import recordings, worker
from breakfast.detection.clips import ClipRecorder
from breakfast.detection.tracker import Settings
from breakfast.web import server

A, B, C = "session-20261201-190000", "session-20261202-190000", "session-20261203-190000"


def put(path, data=b"jpeg"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@pytest.fixture
def base(tmp_path):
    put(tmp_path / "events" / A / "0001-dart" / "after_cam0.jpg", b"x" * 100)
    put(tmp_path / "clips" / "session-20261201-190001" / "clip-0001-190500" / "000_cam0.jpg", b"y" * 50)     # named a second later
    put(tmp_path / "clips" / B / "clip-0001-190500" / "000_cam0.jpg", b"z" * 30)
    (tmp_path / "darts.jsonl").write_text("".join(json.dumps({"session": s, "field": "S20"}) + "\n" for s in (A, A, B, C)))
    (tmp_path / "labels.jsonl").write_text("".join(json.dumps({"session": s, "corrected": "S1"}) + "\n" for s in (A, B)))
    put(tmp_path / "calib_model.json", b"{}")
    return tmp_path


def test_the_sessions_are_listed_with_darts_and_size_and_a_clip_folder_joins_its_session(base):
    assert recordings.sessions(base) == [{"id": B, "start": "2026-12-02T19:00:00", "darts": 1, "bytes": 30},
                                         {"id": A, "start": "2026-12-01T19:00:00", "darts": 2, "bytes": 150}]
    assert recordings.sessions(base / "none") == []


def test_the_export_holds_only_the_chosen_sessions(base):
    z = zipfile.ZipFile(io.BytesIO(b"".join(recordings.export(base, {A}))))
    assert z.testzip() is None
    assert set(z.namelist()) == {"darts.jsonl", "labels.jsonl", "calib_model.json", f"events/{A}/0001-dart/after_cam0.jpg",
                                 "clips/session-20261201-190001/clip-0001-190500/000_cam0.jpg"}
    assert [json.loads(r)["session"] for r in z.read("darts.jsonl").splitlines()] == [A, A]
    assert [json.loads(r)["session"] for r in z.read("labels.jsonl").splitlines()] == [A]


def test_the_routes_work_while_the_detection_is_off(base):
    server.wire(None, None, detection_dir=str(base))
    client = TestClient(server.app)
    assert [s["id"] for s in client.get("/api/detection/recordings").json()["sessions"]] == [B, A]
    res = client.get("/api/detection/recordings/export", params={"session": [B, "../x"]})
    assert res.headers["content-type"] == "application/zip" and "attachment" in res.headers["content-disposition"]
    assert f"clips/{B}/clip-0001-190500/000_cam0.jpg" in zipfile.ZipFile(io.BytesIO(res.content)).namelist()
    assert client.get("/api/detection/recordings/export", params={"session": "../x"}).status_code == 404
    assert client.get("/api/detection/recordings/export").status_code == 404
    assert client.delete("/api/detection/recordings").json() == {"sessions": []}
    assert sorted(p.name for p in base.iterdir()) == ["calib_model.json", "darts.jsonl", "labels.jsonl"]


def test_without_a_detection_folder_there_is_nothing(base):
    server.wire(None, None)
    client = TestClient(server.app)
    assert client.get("/api/detection/recordings").json() == {"sessions": []}
    assert client.delete("/api/detection/recordings").json() == {"sessions": []}


@pytest.mark.parametrize("on", [False, True])
def test_event_pictures_are_only_saved_when_switched_on(tmp_path, on):
    assert Settings().save_pictures is False
    w = object.__new__(worker.Worker)
    w.base, w.session, w.out, w.lock = tmp_path, tmp_path / "events" / A, queue.Queue(), threading.Lock()
    w.settings, w.seq, w.events, w.turn, w.clips = Settings(save_pictures=on), 0, [], [], None
    w.tracker = type("T", (), {"count": 1, "throws": [], "status": "ready"})()
    w._learn_height = lambda ev: None
    frames = {0: np.zeros((6, 8, 3), np.uint8)}
    throw = {"segment": {"name": "S20"}, "coords": {"x": 0, "y": 0.5}, "detection": {}}
    w.handle(type("E", (), {"kind": "dart", "count": 1, "throw": throw, "info": {}, "before": frames, "after": frames})())
    assert (w.session / "0000-dart" / "after_cam0.jpg").exists() is on
    assert throw["detection"]["bundle"] == ("0000-dart" if on else None)
    assert len(w.turn) == 1 and (tmp_path / "darts.jsonl").exists()           # the diagnostics page and the dart log work either way


def test_pausing_the_clips_ends_the_open_one_and_nothing_more_is_written(tmp_path):
    rec = ClipRecorder(tmp_path, rate=10.0, session=A)
    frames = {0: np.zeros((6, 8, 3), np.uint8)}
    rec.offer(1.0, frames, True, {})
    rec.pause()
    rec.pause()
    assert rec.last_name is None and not rec.pre
    rec.close()
    clips = list((tmp_path / A).iterdir())
    assert len(clips) == 1 and sorted(p.name for p in clips[0].iterdir()) == ["000_cam0.jpg", "clip.json"]
