"""The voice packs of the account at Breakfast Cloud, over a stand-in server."""

import asyncio
import base64
import hashlib
import time

import pytest

from breakfast import config as cfg_mod
from breakfast.audio_engine import AudioEngine
from breakfast.cloud_packs import UNREACHABLE, CloudPacks, pack_of
from breakfast.locations import LocationError
from breakfast.stats import StatsDB, StatsTracker
from breakfast.web import server

A, B = "a" * 32, "b" * 32


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Cloud:
    def __init__(self):
        self.registered, self.error, self.asked = True, None, []
        self.packs = {A: {"name": "Rick", "files": {"57.mp3": b"57", "bull.mp3": b"bull", "bull+1.mp3": b"bull again"}},
                      B: {"name": "Vreni", "files": {"57.mp3": b"siebenundfuenfzig"}}}

    def status(self):
        return {"registered": self.registered}

    def call(self, method, path, body=None):
        self.asked.append(path)
        if self.error:
            raise self.error
        if path == "/account/packs":
            return {"packs": [{"id": i, "name": p["name"], "language": "en", "updated_at": 1, "mine": True, "by": None, "calls": 2}
                              for i, p in self.packs.items()], "total": 424}
        if not path.startswith("/account/packs/"):
            raise LocationError("not found", 404)
        id_, _, hash_ = path.removeprefix("/account/packs/").partition("/clips/")
        if id_ not in self.packs:
            raise LocationError("unknown voice pack", 404)
        pack = self.packs[id_]
        if hash_:
            return {"data": base64.b64encode(next(d for d in pack["files"].values() if sha(d) == hash_)).decode()}
        return {"pack": {"id": id_, "name": pack["name"], "language": "en", "updated_at": 1},
                "clips": [{"file": f, "hash": sha(d)} for f, d in pack["files"].items()]}

    def loaded(self):
        return [p for p in self.asked if "/clips/" in p]


@pytest.fixture
def cloud():
    return Cloud()


class Board:
    """What the server keeps around `CloudPacks`: the profile in use."""

    def __init__(self, cloud, path):
        self.profile, self.loads = "", []
        self.packs = CloudPacks(cloud, path / "config.toml", path / "sounds", lambda: self.profile, self.use)
        self.folder = path / "sounds" / "profiles"

    def use(self, profile):
        self.profile = profile
        self.loads.append(profile)

    def choose(self, id_):
        assert self.packs.choose(id_) is True
        wait_for(lambda: not self.packs._lock.locked())

    def files(self, id_=A):
        return {p.name: p.read_bytes() for p in (self.folder / f"cloud-{id_}").iterdir()}


def wait_for(done, seconds=10):
    until = time.time() + seconds
    while not done():
        assert time.time() < until, "it did not end"
        time.sleep(0.01)


@pytest.fixture
def board(cloud, tmp_path):
    return Board(cloud, tmp_path)


def test_a_chosen_pack_is_loaded_and_then_used(board, cloud):
    board.choose(A)
    assert board.files() == cloud.packs[A]["files"] and board.profile == f"cloud-{A}"
    assert board.packs.progress() == {"loading": None, "error": None}


def test_only_what_changed_is_loaded_again(board, cloud):
    board.choose(A)
    cloud.asked.clear()
    board.packs.sync()
    assert cloud.loaded() == [] and len(board.loads) == 1
    files = cloud.packs[A]["files"] = {"57.mp3": b"new 57", "bull.mp3": b"bull again", "180.mp3": b"180"}      # a take moved up, one is gone
    board.packs.sync()
    assert board.files() == files and len(cloud.loaded()) == 2 and len(board.loads) == 2


def test_a_damaged_file_is_loaded_again_after_a_restart(board, cloud, tmp_path):
    board.choose(A)
    (board.folder / f"cloud-{A}" / "57.mp3").write_bytes(b"broken")
    again = Board(cloud, tmp_path)
    again.profile = board.profile
    again.packs.sync()
    assert again.files() == cloud.packs[A]["files"]


def test_a_pack_that_does_not_load_changes_nothing(board, cloud):
    board.choose(A)
    cloud.error = LocationError("not reachable")
    board.choose(B)
    assert board.profile == f"cloud-{A}" and board.packs.progress() == {"loading": None, "error": UNREACHABLE}
    assert board.files() == cloud.packs[A]["files"]


def test_only_the_chosen_pack_stays(board, cloud):
    board.choose(A)
    (board.folder / "ryan").mkdir()
    board.choose(B)
    assert sorted(p.name for p in board.folder.iterdir()) == [f"cloud-{B}", "ryan"]


def test_a_pack_that_is_not_shared_any_more_keeps_playing(board, cloud):
    board.choose(A)
    del cloud.packs[A]
    board.packs.sync()
    assert len(board.files()) == 3 and board.profile == f"cloud-{A}"
    offered = board.packs.offered()
    assert [(p["id"], p["name"], p.get("gone", False)) for p in offered["packs"]] == [(B, "Vreni", False), (A, "Rick", True)]


def test_without_the_server_the_pack_in_use_is_still_named(board, cloud):
    board.choose(A)
    cloud.error = LocationError("not reachable")
    offered = board.packs.offered()
    assert offered["error"] == UNREACHABLE and [(p["name"], p["gone"]) for p in offered["packs"]] == [("Rick", False)]


def test_an_installation_without_an_account_has_none(board, cloud):
    cloud.error = LocationError("not paired", 403)
    assert board.packs.offered() == {"available": False, "packs": [], "total": None, "error": None}
    cloud.registered = False
    cloud.asked.clear()
    board.packs.sync()
    assert board.packs.offered()["available"] is False and cloud.asked == []


def test_a_file_name_that_leaves_the_folder_is_not_stored(board, cloud, tmp_path):
    cloud.packs[A]["files"]["../../evil.mp3"] = b"x"
    board.choose(A)
    assert set(board.files()) == {"57.mp3", "bull.mp3", "bull+1.mp3"} and not list(tmp_path.rglob("evil*"))


def test_the_profile_of_a_pack():
    assert pack_of(f"cloud-{A}") == A
    assert [pack_of(p) for p in (None, "", "ryan", "cloud-nine", "cloud-../x")] == [None] * 5


# ── the choice in the settings ────────────────────────────────────────────────

@pytest.fixture
def app(cloud, tmp_path, monkeypatch):
    """The server with a sound folder and a folder of own files in it."""
    config, sounds = tmp_path / "config.toml", tmp_path / "sounds"
    (sounds / "profiles" / "mine").mkdir(parents=True)
    (sounds / "profiles" / "mine" / "57.mp3").write_bytes(b"mine")
    cfg_mod.write(str(config), {"audio": {"dir": str(sounds)}})
    monkeypatch.setattr(server.locations_mod, "Locations", lambda path: cloud)
    generated = []
    monkeypatch.setattr(server, "_voicepack_generate_start", lambda pack, force, only_if_missing=False: generated.append(pack) or {"ok": True})
    engine = AudioEngine([str(sounds)])
    server.wire(None, None, stats_tracker=StatsTracker(StatsDB(str(tmp_path / "s.db"))), config_path=str(config), audio_engine=engine)
    engine.generated, engine.config = generated, config
    try:
        yield engine
    finally:
        server.wire(None, None)


def choose(pack):
    return asyncio.run(server.choose_voice_pack(server.VoicePackChoice(pack=pack)))


def profile(app):
    return cfg_mod.load(app.config)["audio"].get("profile")


def test_the_choice_lists_every_kind_of_pack(app):
    res = asyncio.run(server.get_voice_packs())
    assert res["available"] and res["chosen"] == "" and res["profiles"] == ["mine"]
    assert {"name": "ryan", "voice": "en-GB-RyanNeural"} in res["standard"]
    assert [p["name"] for p in res["account"]["packs"]] == ["Rick", "Vreni"]


def test_a_pack_of_the_account_plays_without_a_restart(app, cloud):
    before = app.version
    assert not app.has_audio("bull")
    assert choose(f"cloud-{A}") == {"ok": True}
    wait_for(lambda: not server._cloud_packs._lock.locked())
    assert app.has_audio("bull") and profile(app) == f"cloud-{A}" and app.version != before
    assert server._cloud_names._pack == A                       # the names follow in the voice of the pack


def test_a_folder_and_the_own_sounds_can_be_chosen(app):
    assert choose("mine") == {"ok": True}
    assert app.has_audio("57") and profile(app) == "mine" and server._cloud_names._pack is None
    assert choose("") == {"ok": True}
    assert not app.has_audio("57") and profile(app) is None and app.generated == []


def test_a_standard_pack_generates_what_it_lacks(app):
    assert choose("ryan") == {"ok": True}
    assert app.generated == ["ryan"] and profile(app) == "ryan" and server._cloud_names._pack == "en-GB-RyanNeural"
    assert app.dirs[0].endswith("ryan")                         # searched, although it was empty when it was chosen


def test_an_unknown_pack_is_refused(app):
    assert "error" in choose("nope") and "error" in choose("../mine") and "error" in choose("cloud-nine")
    assert profile(app) is None
