"""The scenes of the account: loading them from the server and bringing the own ones in, over a stand-in server."""

import base64
import hashlib

import pytest
from starlette.testclient import TestClient

from breakfast.audio_engine import AudioEngine
from breakfast.cloud_scenes import CloudScenes
from breakfast.locations import LocationError
from breakfast.scenes import SceneEngine
from breakfast.shared_sounds import SharedSounds
from breakfast.stats import StatsDB
from breakfast.web import server


def mp3(tag: str) -> bytes:
    return b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 64 + tag.encode()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def graph(*files):
    return {"nodes": [{"id": "t", "type": "trigger", "event": "x01.leg_won", "x": 0, "y": 0},
                      {"id": "s", "type": "action", "kind": "sound", "files": [{"file": f, "weight": 1} for f in files], "x": 0, "y": 100}],
            "edges": [{"from": "t", "to": "s"}]}


class Cloud:
    """The account at the server and the signed calls of the one installation."""

    def __init__(self):
        self.sounds, self.scenes, self.keys = {}, [], {}       # name -> bytes, the scenes in order, import key -> scene id
        self.standard = {}                                     # slug -> the standard scene the account has changed
        self.error = None
        self.calls = []

    def status(self):
        return {"registered": True, "id": "a" * 32, "name": "Riverside"}

    def add(self, scene_id, name, *files, enabled=True):
        self.scenes.append({"scene_id": scene_id, "name": name, "enabled": enabled, "graph": graph(*files), "updated_at": 1})
        return self.scenes[-1]

    def call(self, method, path, body=None):
        self.calls.append((method, path.rsplit("/", 1)[0] if "/sounds/" in path else path))
        if self.error:
            raise self.error
        if (method, path) == ("GET", "/account/scenes"):
            def listed(s):
                return {**s, "sounds": [{"file": e["file"], "hash": sha(self.sounds[e["file"]])}
                                        for e in s["graph"]["nodes"][1]["files"] if e["file"] in self.sounds]}
            return {"scenes": [listed(s) for s in self.scenes], "standard": [listed(s) for s in self.standard.values()]}
        if (method, path) == ("POST", "/account/sounds"):
            data, name = base64.b64decode(body["data"]), body["file"]
            if self.sounds.get(name, data) != data:
                name = f"{name[:-4]}-{sha(data)[:8]}.mp3"
            self.sounds[name] = data
            return {"file": name, "hash": sha(data)}
        if (method, path) == ("POST", "/account/scenes") and "slug" in body:
            taken = body["slug"] not in self.standard
            self.standard.setdefault(body["slug"], dict(body))
            return {"slug": body["slug"], "taken": taken}
        if (method, path) == ("POST", "/account/scenes"):
            if body["key"] not in self.keys:
                self.keys[body["key"]] = f"cloud-{len(self.keys)}"
                self.scenes.append({"scene_id": self.keys[body["key"]], "name": body["name"], "enabled": body["enabled"], "graph": body["graph"], "updated_at": 1})
            return {"scene_id": self.keys[body["key"]]}
        wanted = path.rsplit("/", 1)[1]
        for data in self.sounds.values():
            if sha(data) == wanted:
                return {"hash": wanted, "data": base64.b64encode(data).decode()}
        raise LocationError("unknown sound", 404)


class Home:
    def __init__(self, tmp_path, cloud):
        base = tmp_path / "sounds"
        self.library = base / "scenes"
        self.library.mkdir(parents=True)
        self.audio = AudioEngine([str(base)], library_dirs=[str(self.library)])
        self.db = StatsDB(str(tmp_path / "stats.db"))
        self.engine = SceneEngine(self.db, self.audio)
        config = tmp_path / "config.toml"
        config.write_text("")
        shared = SharedSounds(self.db, config, engine=lambda: self.engine, audio=lambda: self.audio)
        self.cloud = CloudScenes(self.db, cloud, config, shared, engine=lambda: self.engine, audio=lambda: self.audio)

    def file(self, name, data):
        (self.library / name).write_bytes(data)
        self.audio.files_changed()

    def mine(self):
        return [s for s in self.engine.scenes() if not s["default"]]

    def names(self):
        return [s["name"] for s in self.mine()]


@pytest.fixture
def cloud():
    return Cloud()


@pytest.fixture
def home(tmp_path, cloud):
    return Home(tmp_path, cloud)


def files_of(scene):
    return [e["file"] for n in scene["graph"]["nodes"] if n.get("kind") == "sound" for e in n["files"]]


class TestLoading:
    def test_a_scene_arrives_read_only_with_its_sounds(self, home, cloud):
        cloud.sounds["a.mp3"] = mp3("a")
        cloud.add("one", "One", "a.mp3")
        assert home.cloud.sync()["loaded"] == 1
        scene = home.mine()[0]
        assert (scene["name"], scene["enabled"], scene["source"]) == ("One", True, {"id": "account", "name": "Breakfast Cloud"})
        assert (home.library / "a.mp3").read_bytes() == mp3("a")

    def test_only_what_changed_is_taken_again(self, home, cloud):
        cloud.sounds["a.mp3"] = mp3("a")
        scene = cloud.add("one", "One", "a.mp3")
        home.cloud.sync()
        cloud.calls.clear()
        home.cloud.sync()
        assert cloud.calls == [("GET", "/account/scenes")]
        scene["name"] = "Uno"
        cloud.sounds["a.mp3"] = mp3("b")
        home.cloud.sync()
        assert home.names() == ["Uno"]
        assert (home.library / files_of(home.mine()[0])[0]).read_bytes() == mp3("b")

    def test_the_switch_of_the_installation_stays_until_the_portal_switches(self, home, cloud):
        scene = cloud.add("one", "One")
        cloud.add("two", "Two", enabled=False)
        home.cloud.sync()
        assert [s["enabled"] for s in home.mine()] == [True, False]
        for s in home.mine():
            home.engine.save(s["id"], {"name": s["name"], "enabled": not s["enabled"], "graph": s["graph"]})
        scene["name"] = "Uno"
        home.cloud.sync()
        assert [(s["name"], s["enabled"]) for s in home.mine()] == [("Uno", False), ("Two", True)]
        scene["enabled"] = False
        home.cloud.sync()
        scene["enabled"] = True
        home.cloud.sync()
        assert [s["enabled"] for s in home.mine()] == [True, True]

    def test_deleted_scenes_go_and_the_order_follows_the_account(self, home, cloud):
        for key in ("one", "two", "three"):
            cloud.add(key, key)
        home.engine.save(None, {"name": "Own", "enabled": True, "graph": graph()})
        home.cloud.sync()
        cloud.scenes = [cloud.scenes[2], cloud.scenes[0]]
        home.cloud.sync()
        assert home.names() == ["three", "one", "Own"]

    @pytest.mark.parametrize("status, shown", [(403, False), (404, False), (503, False), (None, True), (500, True)])
    def test_without_an_answer_nothing_is_taken_away(self, home, cloud, status, shown):
        cloud.add("one", "One")
        home.cloud.sync()
        cloud.error = LocationError("no", status)
        assert bool(home.cloud.sync()["error"]) is shown
        assert home.names() == ["One"]

    def test_a_sound_that_did_not_come_is_asked_for_again(self, home, cloud):
        cloud.sounds["a.mp3"] = mp3("a")
        cloud.add("one", "One", "a.mp3")
        call, lost = cloud.call, [True]
        cloud.call = lambda m, p, b=None: (_ for _ in ()).throw(LocationError("gone", 404)) if "/sounds/" in p and lost[0] else call(m, p, b)
        home.cloud.sync()
        assert not (home.library / "a.mp3").exists()
        lost[0] = False
        home.cloud.sync()
        assert (home.library / "a.mp3").read_bytes() == mp3("a")


class TestBringingIn:
    def test_own_scenes_become_copies_and_keep_their_switch_and_order(self, home, cloud):
        home.file("a.mp3", mp3("a"))
        first = home.engine.save(None, {"name": "First", "enabled": False, "graph": graph("a.mp3")})
        second = home.engine.save(None, {"name": "Second", "enabled": True, "graph": graph()})
        assert home.cloud.status()["own"] == 2
        assert home.cloud.bring_in() == {"imported": 2, "left_out": []}
        assert [(s["id"], s["name"], s["enabled"], bool(s["source"])) for s in home.mine()] == [(first, "First", False, True), (second, "Second", True, True)]
        assert cloud.sounds == {"a.mp3": mp3("a")}
        assert home.cloud.status()["own"] == 0
        assert home.cloud.bring_in()["imported"] == 0
        assert len(cloud.scenes) == 2

    def test_a_name_taken_by_another_sound_in_the_account(self, home, cloud):
        cloud.sounds["a.mp3"] = mp3("other")
        home.file("a.mp3", mp3("mine"))
        home.engine.save(None, {"name": "One", "enabled": True, "graph": graph("a.mp3")})
        home.cloud.bring_in()
        assert cloud.sounds["a.mp3"] == mp3("other")
        assert (home.library / files_of(home.mine()[0])[0]).read_bytes() == mp3("mine")

    def test_scenes_shared_with_the_circle_stay(self, home, cloud):
        home.engine.save(None, {"name": "Shared", "enabled": True, "graph": graph(), "shared": True})
        assert home.cloud.bring_in()["imported"] == 0
        assert home.mine()[0]["shared"] and home.cloud.status()["own_shared"] == 1

    def test_a_sound_that_is_missing_or_too_large_stays_out(self, home, cloud):
        home.file("big.mp3", mp3("x") + b"\x00" * (2 * 1024 * 1024))
        home.engine.save(None, {"name": "One", "enabled": True, "graph": graph("big.mp3", "gone.mp3")})
        assert home.cloud.bring_in()["left_out"] == ["big.mp3", "gone.mp3"]
        assert files_of(home.mine()[0]) == ["big.mp3", "gone.mp3"]
        assert (home.library / "big.mp3").exists()

    def test_a_broken_off_import_goes_on_without_doubles(self, home, cloud):
        for name in ("One", "Two"):
            home.engine.save(None, {"name": name, "enabled": True, "graph": graph()})
        call = cloud.call

        def breaks(method, path, body=None):
            answer = call(method, path, body)
            if method == "POST" and len(cloud.scenes) == 2:
                raise LocationError("not reachable")      # the server has it, the answer did not arrive
            return answer
        cloud.call = breaks
        with pytest.raises(LocationError):
            home.cloud.bring_in()
        assert [bool(s["source"]) for s in home.mine()] == [True, False]
        cloud.call = call
        assert home.cloud.bring_in()["imported"] == 1
        assert [s["name"] for s in cloud.scenes] == ["One", "Two"] == home.names()


def test_the_routes_ask_for_the_pin(home, cloud, monkeypatch):
    def verify_pin(pin):
        if pin != "1234":
            raise LocationError("wrong PIN")
    cloud.verify_pin = verify_pin
    monkeypatch.setattr(server, "_locations", cloud)
    monkeypatch.setattr(server, "_cloud_scenes", home.cloud)
    home.engine.save(None, {"name": "One", "enabled": True, "graph": graph()})
    client = TestClient(server.app)
    assert client.get("/api/cloud/scenes").json()["own"] == 1
    assert client.post("/api/cloud/scenes/import", json={"pin": "0000"}).json() == {"error": "wrong PIN"}
    assert client.post("/api/cloud/scenes/import", json={"pin": "1234"}).json() == {"ok": True, "imported": 1, "left_out": []}
    assert client.post("/api/cloud/scenes/sync").json()["loaded"] == 1
    monkeypatch.setattr(server, "_cloud_scenes", None)
    assert client.get("/api/cloud/scenes").json() == {"available": False}


class TestStandardScenes:
    def change(self, cloud, *files, enabled=True, slug="x01-leg-won"):
        cloud.standard[slug] = {"slug": slug, "enabled": enabled, "graph": graph(*files), "updated_at": 1}

    def test_a_changed_one_replaces_the_original_until_the_account_goes_back(self, home, cloud):
        cloud.sounds["win.mp3"] = mp3("win")
        self.change(cloud, "win.mp3")
        home.cloud.sync()
        scene = home.engine.find("x01-leg-won")
        assert files_of(scene) == ["win.mp3"] and scene["customized"] and scene["source"]["id"] == "account"
        assert (home.library / "win.mp3").exists() and home.mine() == []
        self.change(cloud, "win.mp3", "other.mp3")
        home.cloud.sync()
        assert len(files_of(home.engine.find("x01-leg-won"))) == 2
        cloud.standard.clear()
        home.cloud.sync()
        assert not home.engine.find("x01-leg-won")["customized"] and home.engine.find("x01-leg-won")["source"] is None

    def test_the_switch_of_the_installation_counts_until_the_portal_changes_it(self, home, cloud):
        self.change(cloud)
        home.cloud.sync()
        home.engine.save("x01-leg-won", {**home.engine.find("x01-leg-won"), "enabled": False})
        self.change(cloud, "new.mp3")
        home.cloud.sync()
        assert home.engine.find("x01-leg-won")["enabled"] is False
        self.change(cloud, enabled=False)
        home.cloud.sync()
        self.change(cloud, enabled=True)
        home.cloud.sync()
        assert home.engine.find("x01-leg-won")["enabled"] is True

    def test_a_change_made_here_stays_as_an_own_scene(self, home, cloud):
        home.engine.save("x01-leg-won", {"name": "", "enabled": True, "graph": graph("mine.mp3")})
        self.change(cloud, "theirs.mp3")
        home.cloud.sync()
        assert files_of(home.engine.find("x01-leg-won")) == ["theirs.mp3"]
        [kept] = home.mine()
        assert (kept["name"], kept["enabled"], files_of(kept)) == ("X01: Leg won (own)", False, ["mine.mp3"])
        home.cloud.sync()
        assert len(home.mine()) == 1

    def test_own_changes_are_brought_into_the_account(self, home, cloud):
        home.file("mine.mp3", mp3("mine"))
        home.engine.save("x01-leg-won", {"name": "", "enabled": False, "graph": graph("mine.mp3")})
        assert home.cloud.status()["own"] == 1
        assert home.cloud.bring_in() == {"imported": 1, "left_out": []}
        assert cloud.standard["x01-leg-won"]["enabled"] is False and "mine.mp3" in cloud.sounds
        scene = home.engine.find("x01-leg-won")
        assert files_of(scene) == ["mine.mp3"] and scene["enabled"] is False and scene["source"]["id"] == "account"
        assert home.cloud.status()["own"] == 0 and home.mine() == []
        assert home.cloud.bring_in()["imported"] == 0

    def test_one_of_a_newer_version_is_left_alone(self, home, cloud):
        self.change(cloud, slug="x01-something-new")
        home.cloud.sync()
        assert home.cloud.status()["error"] is None and home.mine() == []
