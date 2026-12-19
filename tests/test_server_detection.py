import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from starlette.testclient import TestClient

from breakfast.elimination import EliminationController
from breakfast.state import GameState
from breakfast.web import server
from tests.test_target_battle import FakeMqttPub

CALLS = []
EMPTY_BOARD_REFUSED = False


class FakeWorker(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        CALLS.append(("GET", self.path))
        if self.path == "/api/model":
            body, ctype = json.dumps({"size": [800, 600], "ref": {"0": [[1, 2]] * 4}, "radii": {"170": 170.0}, "can_revert": True}).encode(), "application/json"
        elif self.path == "/api/labels":
            body, ctype = json.dumps({"looked_at": 4, "wrong": 1}).encode(), "application/json"
        elif self.path == "/api/settings":
            body, ctype = json.dumps([{"key": "settle_s", "value": 0.35}]).encode(), "application/json"
        elif self.path == "/status.json":
            body, ctype = json.dumps({"board": {"status": "ready", "count": 1}, "events": []}).encode(), "application/json"
        else:
            body, ctype = b"\xff\xd8jpeg", "image/jpeg"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        CALLS.append(("POST", self.path))
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0)
        if self.path in ("/api/calibrate", "/api/model/auto"):
            CALLS.append(("BODY", self.path, body))
        if self.path in ("/api/model/move", "/api/model/discard"):
            CALLS.append(("BODY", body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"size": [800, 600], "points": {}}).encode())
            return
        if self.path == "/api/drift/accept":
            self.send_response(409 if EMPTY_BOARD_REFUSED else 200)
            self.end_headers()
            self.wfile.write(b"{}")
            return
        if self.path == "/api/labels/reset":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"total": {"darts": 3}, "since_reset": {"darts": 0, "start": "2026-12-13T18:00:00"}}).encode())
            return
        if self.path in ("/api/settings", "/api/settings/reset"):
            CALLS.append(("BODY", body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"applied": {"settle_s": 0.5}, "refused": {}} if self.path == "/api/settings" else [{"key": "settle_s", "value": 0.35}]).encode())
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")


@pytest.fixture
def worker_port():
    CALLS.clear()
    srv = HTTPServer(("127.0.0.1", 0), FakeWorker)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def wire(port):
    state = GameState()
    server.wire(state, EliminationController(FakeMqttPub(), "autodarts"), detection_port=port)
    return state


def test_without_detection_everything_says_off():
    wire(None)
    c = TestClient(server.app)
    assert c.get("/api/detection/status").json() == {"enabled": False}
    assert c.post("/api/detection/reset").json()["error"]
    assert c.get("/api/detection/frame/0").status_code == 404
    assert c.get("/api/state").json()["detection"] is None
    server.wire(None, None)


def test_status_frame_and_buttons_go_to_the_worker(worker_port):
    state = wire(worker_port)
    state.detection = {"enabled": True, "ok": True, "status": "ready", "count": 0, "cameras": []}
    c = TestClient(server.app)
    status = c.get("/api/detection/status").json()
    assert status["enabled"] and status["reachable"] and status["board"]["count"] == 1
    frame = c.get("/api/detection/frame/1")
    assert frame.status_code == 200 and frame.headers["content-type"] == "image/jpeg" and frame.content.startswith(b"\xff\xd8")
    assert c.post("/api/detection/reset").json() == {"ok": True}
    assert ("POST", "/api/reset") in CALLS and ("GET", "/frame/1.jpg") in CALLS
    assert c.get("/api/state").json()["detection"]["status"] == "ready"
    server.wire(None, None)


def test_the_diagnostics_page_is_passed_through_with_its_paths_and_pictures(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    assert c.get("/diagnostics", follow_redirects=False).headers["location"] == "/diagnostics/"
    assert c.get("/diagnostics/status.json").json()["board"]["count"] == 1
    picture = c.get("/diagnostics/debug/live/0.jpg?marks=0&t=5")
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/jpeg"
    assert c.post("/diagnostics/api/reset").status_code == 200
    assert {("GET", "/status.json"), ("GET", "/debug/live/0.jpg?marks=0&t=5"), ("POST", "/api/reset")} <= set(CALLS)
    server.wire(None, None)


def test_without_detection_there_is_no_diagnostics_page():
    wire(None)
    assert TestClient(server.app).get("/diagnostics/").status_code == 404
    server.wire(None, None)


def test_the_diagnostics_page_asks_with_relative_paths():
    from breakfast.detection.worker import PAGE
    assert "fetch('/" not in PAGE and "'/debug/" not in PAGE


def test_reset_board_resets_the_detection_instead_of_the_cloud(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    assert c.post("/api/control/reset-board").json() == {"ok": True}
    assert ("POST", "/api/reset") in CALLS
    server.wire(None, None)


def test_a_worker_that_is_not_there_is_reported():
    wire(1)                                       # nothing listens on port 1
    c = TestClient(server.app)
    assert c.get("/api/detection/status").json() == {"enabled": True, "reachable": False}
    assert c.post("/api/detection/reset").json()["error"]
    server.wire(None, None)


def test_a_worker_that_waits_for_its_board_model_says_so():
    state = wire(1)                               # the worker serves no page while it has no model
    state.detection = {"enabled": True, "ok": False, "status": "no_model", "count": 0, "cameras": []}
    c = TestClient(server.app)
    assert c.get("/api/detection/status").json() == {"enabled": True, "reachable": False, "status": "no_model"}
    server.wire(None, None)


def test_the_uncertain_flag_of_the_detection_is_not_shown_on_the_board_darts():
    from breakfast.board_darts import BoardDarts
    bd = BoardDarts()
    bd.set_connected(True)
    seg = {"name": "T20", "number": 20, "multiplier": 3}
    bd.update([{"segment": seg, "coords": {"x": 0.0, "y": 0.6}, "detection": {"uncertain": True}}, {"segment": seg, "coords": {"x": 0.1, "y": 0.6}}])
    shown = bd.snapshot()
    assert "uncertain" not in shown[0] and "uncertain" not in shown[1]


def test_the_manual_adjustment_goes_through_to_the_worker(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    model = c.get("/api/detection/model").json()
    assert model["size"] == [800, 600] and model["can_revert"]
    assert c.post("/api/detection/model/move", json={"cam": 0, "id": "162@99", "xy": [1, 2]}).json()["size"] == [800, 600]
    assert any(k == "BODY" and b'"162@99"' in v for k, v in CALLS)
    assert c.post("/api/detection/model/discard").json()["size"] == [800, 600]
    assert c.post("/api/detection/model/auto").json() == {"ok": True}
    assert c.post("/api/detection/model/save").json() == {"ok": True}
    assert c.post("/api/detection/model/revert").json() == {"ok": True}
    assert {("POST", "/api/model/move"), ("POST", "/api/model/discard"), ("POST", "/api/model/save"), ("POST", "/api/model/revert"), ("POST", "/api/model/auto")} <= set(CALLS)
    server.wire(None, None)


def test_auto_calibrate_and_its_click_on_the_20_go_through_to_the_worker(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    assert c.post("/api/detection/calibrate").json() == {"ok": True}
    assert c.post("/api/detection/calibrate/click", json={"cam": 1, "x": 410, "y": 120}).json() == {"ok": True}
    assert c.post("/api/detection/calibrate/cancel").json() == {"ok": True}
    assert {("POST", "/api/calibrate"), ("POST", "/api/calibrate/click"), ("POST", "/api/calibrate/cancel")} <= set(CALLS)
    server.wire(None, None)


def test_auto_calibrate_of_one_camera_and_ok_in_the_pop_up_go_through_to_the_worker(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    assert c.post("/api/detection/calibrate", json={"cam": 2}).json() == {"ok": True}
    assert c.post("/api/detection/model/auto", json={"cam": 0}).json() == {"ok": True}
    assert c.post("/api/detection/model/auto").json() == {"ok": True}
    assert c.post("/api/detection/drift/dismiss").json() == {"ok": True}
    bodies = [(p, json.loads(b)) for k, p, b in (x for x in CALLS if x[0] == "BODY" and len(x) == 3)]
    assert bodies == [("/api/calibrate", {"cam": 2}), ("/api/model/auto", {"cam": 0}), ("/api/model/auto", {})]
    assert ("POST", "/api/drift/dismiss") in CALLS
    server.wire(None, None)


def test_the_numbers_of_the_corrections_come_from_the_worker(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    assert c.get("/api/detection/labels").json() == {"looked_at": 4, "wrong": 1}
    server.wire(None, None)
    wire(None)
    assert c.get("/api/detection/labels").json()["error"]
    server.wire(None, None)


def test_the_correction_counter_is_reset_in_the_worker(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    assert c.post("/api/detection/labels/reset").json()["since_reset"]["start"] == "2026-12-13T18:00:00"
    assert ("POST", "/api/labels/reset") in CALLS
    server.wire(None, None)
    wire(None)
    assert c.post("/api/detection/labels/reset").json()["error"]
    server.wire(None, None)


def _elim_turn(c, elim):
    assert c.post("/api/elimination/start", json={"players": ["ben", "anna"], "lives": 3}).json() == {"ok": True}
    darts = [{"segment": {"number": n, "multiplier": 1, "name": f"S{n}"}, "coords": {"x": 0.1 * i, "y": 0.5}, "detection": {"cams": 3}}
             for i, n in enumerate((20, 1, 5))]
    for i in range(3):
        elim.on_board_state(i + 1, darts[:i + 1])
    return darts


def _labels(wait=0.5):
    import time
    time.sleep(wait)
    return [p for _, p in CALLS if p.startswith("/api/label")]


def test_a_correction_names_the_dart_by_its_position(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    elim = server._elim_ctrl
    assert c.post("/api/elimination/start", json={"players": ["ben", "anna"], "lives": 3}).json() == {"ok": True}
    elim.on_board_state(1, [{"segment": {"number": 20, "multiplier": 1, "name": "S20"}, "coords": {"x": 0.0, "y": 0.6}, "detection": {"cams": 3}}])
    assert c.post("/api/elimination/correct-dart", json={"dart": 1, "field": "T20", "x": 0.04, "y": 0.6}).json() == {"ok": True}
    assert _labels() == ["/api/label?at=1&ax=0.0&ay=0.6&field=T20&x=0.04&y=0.6"]
    CALLS.clear()
    assert c.post("/api/elimination/correct-dart", json={"dart": 3, "field": "S5", "x": 0.2, "y": 0.5}).json() == {"ok": True}
    assert _labels() == ["/api/label?unseen=1&field=S5&x=0.2&y=0.5"]          # the detection never counted it: entered by hand
    CALLS.clear()
    assert c.post("/api/elimination/correct-dart", json={"dart": 1, "field": "D20"}).json() == {"ok": True}
    assert _labels() == []                                                     # placed by hand before: nothing to learn
    server.wire(None, None)


def test_a_correction_of_a_finished_turn_names_the_dart_by_its_position(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    elim = server._elim_ctrl
    _elim_turn(c, elim)
    elim.on_board_state(0, [])                                    # the darts are pulled
    assert c.post("/api/elimination/correct-last-dart", json={"dart": 2, "field": "T1", "x": 0.12, "y": 0.5}).json() == {"ok": True}
    assert _labels() == ["/api/label?at=1&ax=0.1&ay=0.5&field=T1&x=0.12&y=0.5"]     # no "dart that was not detected"
    CALLS.clear()
    assert c.post("/api/elimination/correct-last-dart", json={"dart": 2, "field": "D1"}).json() == {"ok": True}
    assert _labels() == []                                        # the dart was placed by hand now: nothing to learn
    server.wire(None, None)


def test_a_correction_after_an_undo_names_the_dart_by_its_position(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    elim = server._elim_ctrl
    _elim_turn(c, elim)
    elim.on_board_state(0, [])                                    # pulled, then the turn is undone: it is the turn in progress again
    assert c.post("/api/elimination/undo").json() == {"ok": True}
    assert c.post("/api/elimination/correct-dart", json={"dart": 3, "field": "T5", "x": 0.21, "y": 0.52}).json() == {"ok": True}
    assert _labels() == ["/api/label?at=1&ax=0.2&ay=0.5&field=T5&x=0.21&y=0.52"]
    server.wire(None, None)


def test_the_settings_are_read_changed_and_reset_through_the_worker(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    assert c.get("/api/detection/settings").json() == {"settings": [{"key": "settle_s", "value": 0.35}]}
    assert c.post("/api/detection/settings", json={"settle_s": 0.5}).json() == {"applied": {"settle_s": 0.5}, "refused": {}}
    assert ("BODY", b'{"settle_s": 0.5}') in CALLS or any(k == "BODY" and b"settle_s" in v for k, v in CALLS)
    assert c.post("/api/detection/settings/reset").json() == {"settings": [{"key": "settle_s", "value": 0.35}]}
    server.wire(None, None)
    wire(None)
    assert c.get("/api/detection/settings").json()["error"] and c.post("/api/detection/settings", json={}).json()["error"]
    server.wire(None, None)


def test_the_reference_of_the_drift_check_is_taken_only_on_an_empty_board(worker_port, monkeypatch):
    wire(worker_port)
    c = TestClient(server.app)
    assert c.post("/api/detection/drift/accept").json() == {"ok": True}
    monkeypatch.setattr(sys.modules[__name__], "EMPTY_BOARD_REFUSED", True)
    assert c.post("/api/detection/drift/accept").json() == {"error": "The board is not empty."}
    server.wire(None, None)


def test_a_bounce_and_a_mark_go_to_the_worker(worker_port):
    wire(worker_port)
    c = TestClient(server.app)
    assert c.post("/api/detection/bouncer").json() == {"ok": True}
    assert c.post("/api/detection/mark").json() == {"ok": True}
    assert ("POST", "/api/bouncer") in CALLS and ("POST", "/api/mark") in CALLS
    assert server.run_control("detect_bouncer") == {"ok": True}
    server.wire(None, None)
    assert server.run_control("detect_mark")["error"] == "dart detection is off"


def test_confirming_a_dart_is_gone(worker_port):
    wire(worker_port)
    assert TestClient(server.app).post("/api/detection/confirm?index=0").status_code in (404, 405)
    assert not any(path.startswith("/api/confirm") for _, path in CALLS)
    server.wire(None, None)


@pytest.fixture
def camera_folder(tmp_path, monkeypatch):
    """A folder of cameras like the one the udev rule fills (two are plugged in) and a config file to save the choice in."""
    from breakfast.detection import devices
    folder = tmp_path / "video"
    folder.mkdir()
    for port in ("1.1.1", "1.1.3"):
        (folder / port).write_text("")
    monkeypatch.setattr(devices, "VIDEO_DIR", str(folder))
    monkeypatch.setattr(devices, "snapshot", lambda path: b"\xff\xd8" + path.encode() if path.endswith("1.1.1") else None)
    monkeypatch.setattr(devices, "formats", lambda path: ["640x480", "800x600", "1280x720"] if path.endswith("1.1.1") else [])
    monkeypatch.setattr(server, "_camera_formats", {})
    config = tmp_path / "config.toml"
    config.write_text("")
    server.wire(GameState(), EliminationController(FakeMqttPub(), "autodarts"), config_path=str(config))
    yield TestClient(server.app), config
    server.wire(None, None)


def test_the_cameras_are_listed_with_the_ones_plugged_in_and_empty_slots_without_a_choice(camera_folder):
    c, _ = camera_folder
    assert c.get("/api/detection/cameras").json() == {
        "slots": [{"index": i, "port": None, "found": False, "resolution": "800x600"} for i in range(3)], "found": ["1.1.1", "1.1.3"],
        "formats": {"1.1.1": ["640x480", "800x600", "1280x720"], "1.1.3": []}, "detect_full": False, "windows": False}
    cams = c.get("/api/config").json()["cameras"]
    assert cams["ports"] is None and cams["resolutions"] == ["800x600"] * 3 and cams["detect_full"] is False


def test_sizes_are_asked_once_and_again_only_when_the_camera_could_not_be_asked(camera_folder, monkeypatch):
    c, _ = camera_folder
    from breakfast.detection import devices
    asked = []

    def formats(path):
        asked.append(path)
        return None if path.endswith("1.1.3") and asked.count(path) == 1 else []

    monkeypatch.setattr(devices, "formats", formats)
    for _ in range(3):
        assert c.get("/api/detection/cameras").json()["formats"] == {"1.1.1": [], "1.1.3": []}
    assert sorted(p[-5:] for p in asked) == ["1.1.1", "1.1.3", "1.1.3"]


def test_on_windows_the_list_answers_at_once_while_the_sizes_are_tried(camera_folder, monkeypatch):
    """Trying the sizes takes seconds per camera on Windows: waiting for it left the camera list of the page empty."""
    import time
    from breakfast.detection import devices
    release = threading.Event()

    def slow_formats(path):
        release.wait(5)
        return ["640x480"]

    monkeypatch.setattr(devices, "WINDOWS", True)
    monkeypatch.setattr(devices, "formats", slow_formats)
    monkeypatch.setattr(devices, "found", lambda: ["1.1.1", "1.1.3"])
    monkeypatch.setattr(server, "_formats_task", None)
    with TestClient(server.app) as live:                    # one event loop for all requests, like the real server
        t0 = time.monotonic()
        res = live.get("/api/detection/cameras").json()
        assert time.monotonic() - t0 < 2.0
        assert res["found"] == ["1.1.1", "1.1.3"] and res["formats"] == {"1.1.1": [], "1.1.3": []}
        release.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            res = live.get("/api/detection/cameras").json()
            if res["formats"] == {"1.1.1": ["640x480"], "1.1.3": ["640x480"]}:
                break
            time.sleep(0.05)
        assert res["formats"] == {"1.1.1": ["640x480"], "1.1.3": ["640x480"]}


def test_a_saved_choice_shows_which_camera_is_missing(camera_folder):
    c, config = camera_folder
    assert c.patch("/api/config", json={"cameras": {"ports": ["1.1.1", "1.1.2", "1.1.3"]}}).json() == {"saved": True, "restart_required": []}
    assert "1.1.2" in config.read_text()
    assert c.get("/api/config").json()["cameras"]["ports"] == ["1.1.1", "1.1.2", "1.1.3"]
    slots = c.get("/api/detection/cameras").json()["slots"]
    assert [(s["port"], s["found"]) for s in slots] == [("1.1.1", True), ("1.1.2", False), ("1.1.3", True)]


def test_new_cameras_resolutions_or_detection_size_restart_only_the_detection(camera_folder, monkeypatch):
    from breakfast import source_direct
    c, config = camera_folder
    restarts = []
    monkeypatch.setattr(source_direct, "restart_detection", lambda changes: restarts.append(changes) or True)
    body = {"cameras": {"ports": ["1.1.1", "1.1.2", "1.1.3"], "resolutions": ["1280x720", "800x600", "800x600"], "detect_full": True}}
    assert c.patch("/api/config", json=body).json() == {"saved": True, "restart_required": []}
    assert restarts == [body["cameras"]]
    cams = c.get("/api/config").json()["cameras"]
    assert cams["resolutions"] == ["1280x720", "800x600", "800x600"] and cams["detect_full"] is True
    assert c.get("/api/detection/cameras").json()["slots"][0]["resolution"] == "1280x720"
    assert c.patch("/api/config", json=body).json()["saved"] and len(restarts) == 1          # nothing changed: no restart


@pytest.mark.parametrize("resolutions", [["1280x720", "800x600"], ["1280x720", "800x600", "big"], ["1280*720", "800x600", "800x600"], "800x600"])
def test_a_resolution_that_is_not_one_per_camera_is_refused(camera_folder, resolutions):
    c, config = camera_folder
    assert c.patch("/api/config", json={"cameras": {"resolutions": resolutions}}).json() == {"saved": False, "error": "Choose a resolution for every camera"}
    assert config.read_text() == ""


@pytest.mark.parametrize("ports", [["1.1.1", "1.1.1", "1.1.3"], ["1.1.1", "1.1.3"], ["1.1.1", "x", "1.1.3"], "1.1.1"])
def test_a_choice_that_is_not_three_different_ports_is_refused(camera_folder, ports):
    c, config = camera_folder
    assert c.patch("/api/config", json={"cameras": {"ports": ports}}).json() == {"saved": False, "error": "Choose three different cameras"}
    assert config.read_text() == ""


def test_a_camera_picture_comes_from_the_device_and_only_for_cameras_that_are_there(camera_folder):
    c, _ = camera_folder
    ok = c.get("/api/detection/cameras/frame/1.1.1")
    assert ok.status_code == 200 and ok.content.startswith(b"\xff\xd8") and ok.headers["cache-control"] == "no-store"
    assert c.get("/api/detection/cameras/frame/1.1.3").status_code == 503        # present but cannot be opened
    assert c.get("/api/detection/cameras/frame/1.1.2").status_code == 404        # not plugged in
    assert c.get("/api/detection/cameras/frame/..%2Fetc").status_code == 404


def test_a_camera_the_running_detection_has_is_shown_from_its_picture(camera_folder, worker_port):
    c, _ = camera_folder
    c.patch("/api/config", json={"cameras": {"ports": ["1.1.3", "1.1.1", "1.1.5"]}})
    server.wire(GameState(), EliminationController(FakeMqttPub(), "autodarts"), detection_port=worker_port, config_path=str(camera_folder[1]))
    r = c.get("/api/detection/cameras/frame/1.1.1")
    assert r.status_code == 200 and ("GET", "/frame/1.jpg?raw=1") in CALLS
