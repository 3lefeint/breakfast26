import asyncio
import time

import pytest

import tools.generate_voicepack as gv
from breakfast import config as cfg_mod
from breakfast.audio_engine import AudioEngine
from breakfast.web import server

_PLAN = """\
voice = "de-CH-LeniNeural"

[[group]]
name = "Phrases"
rate = "+15%"

[group.keys.busted]
variants = ["a", "b", "c"]

[[group]]
name = "Numbers"

[group.range]
start = 0
end = 5
key_prefix = "require_"

[group.range.overrides.3]
variants = ["3", "drü"]
"""


async def _fake_synthesize(voice, text, rate, pitch, volume, dest, trim):
    dest.write_bytes(b"fake-mp3")


@pytest.fixture(autouse=True)
def fake_tts(monkeypatch):
    """Every test here goes through server.py's lazily-imported
    `synthesize()` — patch the real function so no network/ffmpeg call
    ever happens in the test suite."""
    monkeypatch.setattr(gv, "synthesize", _fake_synthesize)


@pytest.fixture
def wired(tmp_path, monkeypatch):
    plan_path = tmp_path / "plan.toml"
    plan_path.write_text(_PLAN, encoding="utf-8")
    monkeypatch.setattr(server, "_voicepack_plan_path", lambda pack=None: plan_path)

    audio_dir = tmp_path / "sounds"
    config_path = tmp_path / "config.toml"
    cfg_mod.write(str(config_path), {"audio": {"dir": str(audio_dir)}})

    # Points directly at where the "leni" profile's files actually land
    # (audio_dir/profiles/leni), matching what voicepack.search_dirs()
    # would resolve for a real [audio] profile = "leni" config.
    engine = AudioEngine(str(audio_dir / "profiles" / "leni"))
    server.wire(None, None, config_path=str(config_path), audio_engine=engine)
    try:
        yield {"plan_path": plan_path, "audio_dir": audio_dir, "engine": engine}
    finally:
        server.wire(None, None)


_PLAN_RYAN = """\
voice = "en-GB-RyanNeural"

[[group]]
name = "Lifecycle"

[group.keys.matchon]
variants = ["Game on"]
"""


@pytest.fixture
def two_packs(tmp_path, monkeypatch):
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "voicepack_leni.toml").write_text(_PLAN, encoding="utf-8")
    (tools / "voicepack_ryan.toml").write_text(_PLAN_RYAN, encoding="utf-8")
    (tools / "voicepack_broken.toml").write_text("not a plan", encoding="utf-8")
    monkeypatch.setattr(server, "_TOOLS_DIR", tools)
    audio_dir = tmp_path / "sounds"
    config_path = tmp_path / "config.toml"

    def configure(profile=None):
        audio = {"dir": str(audio_dir)}
        if profile:
            audio["profile"] = profile
        cfg_mod.write(str(config_path), {"audio": audio})
        server.wire(None, None, config_path=str(config_path))

    configure()
    try:
        yield {"configure": configure, "audio_dir": audio_dir}
    finally:
        server.wire(None, None)


def test_packs_lists_every_plan_and_skips_a_broken_one(two_packs):
    res = asyncio.run(server.voicepack_packs())
    assert [p["name"] for p in res["packs"]] == ["leni", "ryan"]
    assert res["packs"][1] == {"name": "ryan", "voice": "en-GB-RyanNeural", "plan": "voicepack_ryan.toml"}


def test_packs_starts_on_the_active_profile(two_packs):
    two_packs["configure"]("ryan")
    assert asyncio.run(server.voicepack_packs())["default"] == "ryan"


def test_packs_starts_on_the_first_plan_when_the_active_profile_has_none(two_packs):
    two_packs["configure"]("en-US-coral-FEMALE")
    assert asyncio.run(server.voicepack_packs())["default"] == "leni"


def _wait_generation(timeout=10):
    deadline = time.time() + timeout
    while server._voicepack_status["running"] and time.time() < deadline:
        time.sleep(0.05)
    assert not server._voicepack_status["running"], "the generation did not finish"


def test_generation_makes_files_known_to_the_running_audio_engine(wired):
    engine = wired["engine"]
    assert engine.has_audio("busted") is False  # looked up before the file exists

    res = asyncio.run(server.voicepack_generate(server.VoicepackGenerateBody()))
    assert res == {"ok": True}
    _wait_generation()

    assert engine.has_audio("busted") is True, "files written by a generation must be found without a restart"


def test_automatic_generation_starts_only_while_a_file_is_missing(wired):
    out_dir = wired["audio_dir"] / "profiles" / "leni"
    first = server._voicepack_generate_start(None, False, only_if_missing=True)
    assert first == {"ok": True}
    _wait_generation()
    assert (out_dir / "busted.mp3").is_file() and (out_dir / "require_3+1.mp3").is_file()

    again = server._voicepack_generate_start(None, False, only_if_missing=True)
    assert again == {"ok": False}                              # everything exists: no run, no status change
    assert server._voicepack_status["running"] is False

    (out_dir / "busted+1.mp3").unlink()
    assert server._voicepack_generate_start(None, False, only_if_missing=True) == {"ok": True}
    _wait_generation()


def test_the_interval_of_the_automatic_generation_comes_from_the_config(wired, tmp_path):
    path = str(tmp_path / "config.toml")
    assert server._auto_generate_minutes() == server.AUTO_GENERATE_MINUTES
    cfg_mod.write(path, {"audio": {"dir": "x", "auto_generate_minutes": 0}})
    assert server._auto_generate_minutes() == 0                # switched off
    cfg_mod.write(path, {"audio": {"dir": "x", "auto_generate_minutes": 3}})
    assert server._auto_generate_minutes() == 3
    cfg_mod.write(path, {"audio": {"dir": "x", "auto_generate_minutes": "often"}})
    assert server._auto_generate_minutes() == server.AUTO_GENERATE_MINUTES
