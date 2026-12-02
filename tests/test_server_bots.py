import pytest
from starlette.testclient import TestClient

from breakfast.elimination import EliminationController
from breakfast.killer import KillerController
from breakfast.stats import StatsDB, StatsTracker
from breakfast.web import server
from tests.test_target_battle import FakeMqttPub


@pytest.fixture
def client(tmp_path):
    db = StatsDB(str(tmp_path / "s.db"))
    killer = KillerController(FakeMqttPub(), "autodarts", stats_db=db)
    elim = EliminationController(FakeMqttPub(), "autodarts", stats_db=db)
    for ctrl in (killer, elim):
        ctrl.bots._spawn = lambda fn: None          # no bot plays during these tests
    db.upsert_player("ana")
    server.wire(None, elim, stats_tracker=StatsTracker(db), killer_ctrl=killer)
    yield TestClient(server.app), elim, killer
    server.wire(None, None)


ELIM = {"players": ["ana", "bot 60"], "bots": {"bot 60": 3}}
KILLER = {"players": ["ana", "bot 60"], "bots": {"bot 60": 3}, "bull_off": False, "throw_numbers": False}


def test_a_bot_can_be_added_to_an_elimination_game(client):
    c, elim, _ = client
    assert c.post("/api/elimination/start", json=ELIM).json() == {"ok": True}
    assert elim.bots.levels == {"bot 60": 3}


def test_a_bot_can_be_added_to_a_killer_game(client):
    c, _, killer = client
    assert c.post("/api/killer/start", json=KILLER).json() == {"ok": True}
    assert killer.bots.levels == {"bot 60": 3}


def test_a_game_without_bots_has_none(client):
    c, elim, _ = client
    assert c.post("/api/elimination/start", json={"players": ["ana", "bo"]}).json() == {"ok": True}
    assert elim.bots.levels == {}


@pytest.mark.parametrize("path, body, level", [("/api/elimination/start", ELIM, 3), ("/api/killer/start", KILLER, 3)])
@pytest.mark.parametrize("bots, error", [
    ({"bot 60": 65}, "unknown bot level"),
    ({"Somebody": None}, "a bot has to be one of the players"),
    ({"ana": None}, "a bot cannot have the name of a player"),
    ({"ana": None, "bot 60": None}, "a bot cannot have the name of a player"),
])
def test_a_bot_that_does_not_fit_is_refused(client, path, body, level, bots, error):
    c, *_ = client
    bots = {name: level if value is None else value for name, value in bots.items()}
    assert c.post(path, json={**body, "bots": bots}).json() == {"error": error}


@pytest.mark.parametrize("path, body", [("/api/elimination/start", ELIM), ("/api/killer/start", KILLER)])
@pytest.mark.parametrize("level", [10, 60, 110])
def test_a_new_game_refuses_the_old_levels(client, path, body, level):
    c, *_ = client
    assert c.post(path, json={**body, "bots": {"bot 60": level}}).json() == {"error": "unknown bot level"}


def test_the_computer_cannot_play_alone(client):
    c, *_ = client
    body = {"players": ["bot 30", "bot 60"], "bots": {"bot 30": 1, "bot 60": 3}}
    assert c.post("/api/elimination/start", json=body).json() == {"error": "at least one player has to be human"}


def test_in_dev_mode_the_computer_can_play_alone(client, monkeypatch):
    c, elim, _ = client
    monkeypatch.setattr(server, "_dev_unlocked", True)
    body = {"players": ["bot 30", "bot 60"], "bots": {"bot 30": 1, "bot 60": 3}}
    assert c.post("/api/elimination/start", json=body).json() == {"ok": True}
    assert elim.bots.levels == {"bot 30": 1, "bot 60": 3}


def test_an_undo_holds_the_bot_and_continue_bot_releases_it(client):
    c, elim, _ = client
    elim.bots._spawn = lambda fn: fn()          # the bot plays at once, without pauses
    elim.bots._sleep = lambda seconds: None
    assert c.post("/api/elimination/start", json={**ELIM, "players": ["ana", "bot 60"]}).json() == {"ok": True}
    assert c.post("/api/elimination/next").json() == {"ok": True}
    assert len(elim.game._history) == 2
    assert c.post("/api/elimination/undo").json() == {"ok": True}
    assert elim.game.current_player == "bot 60"
    assert server._build_payload()["elimination"]["bot_paused"] is True
    assert c.post("/api/elimination/continue-bot").json() == {"ok": True}
    assert elim.game.current_player == "ana" and len(elim.game._history) == 2
    assert server._build_payload()["elimination"]["bot_paused"] is False
    assert c.post("/api/elimination/continue-bot").json() == {"error": "no bot is paused"}
