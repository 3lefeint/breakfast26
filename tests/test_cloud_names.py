"""The spoken names of the accounts at Breakfast Cloud, over a stand-in server."""

import base64

import pytest

from breakfast.audio_engine import AudioEngine
from breakfast.cloud_names import CloudNames
from breakfast.locations import LocationError

A, B = "a" * 32, "b" * 32


class Cloud:
    def __init__(self):
        self.registered, self.names, self.clips, self.asked, self.error = True, {"beat": A}, {A: b"one", B: b"two"}, [], None
        self.waiting = False

    def status(self):
        return {"registered": self.registered}

    def call(self, method, path, body=None):
        self.asked.append(path)
        if self.error:
            raise self.error
        if path.startswith("/account/names/clips/"):
            clip = path.rsplit("/", 1)[1]
            if clip not in self.clips:
                raise LocationError("unknown clip", 404)
            return {"data": base64.b64encode(self.clips[clip]).decode()}
        return {"names": [{"player": p, "clip": c} for p, clips in self.names.items() for c in ([clips] if isinstance(clips, str) else clips)], "waiting": self.waiting} if path == "/account/names/ryan" else {"names": []}


@pytest.fixture
def cloud():
    return Cloud()


@pytest.fixture
def make(cloud, tmp_path):
    return lambda pack="ryan": CloudNames(cloud, tmp_path / "config.toml", tmp_path / "clips", pack)


@pytest.fixture
def engine(tmp_path):
    pack = tmp_path / "pack"
    pack.mkdir()
    for name in ("beat.mp3", "urs.mp3", "own.mp3"):
        (pack / name).write_bytes(b"x")
    eng = AudioEngine(str(pack), broadcast=lambda m: eng.sent.append(m), library_dirs=[str(tmp_path / "clips")])
    eng.sent = []
    return eng


def played(engine, name, times=40):
    engine.sent.clear()
    for _ in range(times):
        engine.play_name(name)
    return {m["file"] for m in engine.sent}


def test_only_the_clip_says_the_name(make, engine):
    names = make()
    engine.name_clips = names.files_of
    assert played(engine, "beat") == set()               # beat.mp3 of the voice pack is no name call
    names.sync()
    assert played(engine, "beat") == {f"{A}.mp3"}
    assert played(engine, "urs") == set()
    engine.player_sounds = lambda name: ["own.mp3"]
    assert played(engine, "beat") == {f"{A}.mp3", "own.mp3"}


def test_every_file_of_a_player_plays(make, engine, cloud, tmp_path):
    cloud.names = {"beat": [A, B], "urs": B}
    names = make()
    engine.name_clips = names.files_of
    names.sync()
    assert played(engine, "beat") == {f"{A}.mp3", f"{B}.mp3"}
    assert make().files_of("beat") == [f"{A}.mp3", f"{B}.mp3"]                      # over a restart
    cloud.names = {"urs": B}
    names.sync()
    assert played(engine, "beat") == set() and [p.name for p in (tmp_path / "clips").iterdir()] == [f"{B}.mp3"]


def test_the_file_of_an_older_version_is_read(make, tmp_path):
    (tmp_path / "cloud_names.json").write_text('{"enabled": true, "pack": "ryan", "names": {"beat": "%s"}}' % A)
    assert make().files_of("beat") == [f"{A}.mp3"]


def test_a_player_without_a_name_in_the_voice_pack_has_audio_with_a_clip(make, engine, cloud):
    names = make()
    engine.name_clips = names.files_of
    cloud.names = {"vreni": B}
    assert not engine.has_name_audio("vreni") and engine.play_name("vreni") is False
    names.sync()
    assert engine.has_name_audio("vreni") and played(engine, "vreni") == {f"{B}.mp3"}


def test_the_clips_are_loaded_once_and_dropped_when_nobody_uses_them(make, cloud, tmp_path):
    names = make()
    names.sync()
    names.sync()
    assert cloud.asked.count(f"/account/names/clips/{A}") == 1
    cloud.names = {"beat": B}
    names.sync()
    assert [p.name for p in (tmp_path / "clips").iterdir()] == [f"{B}.mp3"]
    cloud.names = {}
    names.sync()
    assert names.files_of("beat") == [] and not list((tmp_path / "clips").iterdir())


def test_the_names_stay_without_the_server_and_over_a_restart(make, cloud):
    make().sync()
    cloud.error = LocationError("not reachable")
    names = make()
    names.sync()
    assert names.files_of("beat") == [f"{A}.mp3"]


def test_another_voice_pack_does_not_take_the_clips(make):
    make().sync()
    leni = make("leni")
    assert leni.files_of("beat") == [] and leni.status()["players"] == []
    leni.sync()
    assert leni.files_of("beat") == []


def test_without_a_voice_pack_nothing_is_asked(make, cloud):
    make(None).sync()
    assert cloud.asked == []


def test_a_clip_the_server_does_not_have_is_left_out(make, cloud):
    cloud.names = {"beat": "c" * 32, "urs": B, "sepp": "../../x"}
    names = make()
    names.sync()
    assert names.status()["players"] == ["urs"]


def test_switched_off_no_clip_plays(make, engine):
    names = make()
    engine.name_clips = names.files_of
    names.sync()
    assert names.set_enabled(False) == {"enabled": False, "players": ["beat"]}
    assert played(engine, "beat") == set()
    assert make().status()["enabled"] is False


def test_the_names_follow_the_voice_pack_that_is_chosen(make, cloud):
    names = make("leni")
    names.sync()
    assert names.files_of("beat") == []
    names.use("ryan")
    assert names.files_of("beat") == []
    names.sync()
    assert names.files_of("beat") == [f"{A}.mp3"]
    names.use(None)
    assert names.files_of("beat") == []


def test_names_the_server_still_speaks_are_asked_for_again_soon(make, cloud):
    names = make()
    cloud.waiting = True
    names.sync()
    assert names.more is True
    cloud.waiting = False
    names.sync()
    assert names.more is False
