"""The matches for the statistics at Breakfast Cloud, over a stand-in server."""

import json

import pytest
from starlette.testclient import TestClient

from breakfast.cloud_matches import ROUND, CloudMatches
from breakfast.locations import LocationError
from breakfast.stats import StatsDB
from breakfast.web import server


class Cloud:
    def __init__(self):
        self.joins, self.names = 0, None
        self.relay, self.links, self.matches, self.puts, self.codes, self.error = "https://one", ["beat"], {}, 0, [], None

    def status(self):
        return {"registered": True, "id": "a" * 32, "name": "Riverside", "relay": self.relay}

    def verify_pin(self, pin):
        if pin != "1234":
            raise LocationError("wrong PIN")

    def take_name(self, name):
        self.named = name

    def join_code(self, players, player=None):
        if self.error:
            raise self.error
        if player:
            self.codes.append(player)
            return {"url": "https://one/#/play/own", "qr": "<svg/>", "renew_in_s": 600}
        self.joins, self.names = self.joins + 1, players
        return {"url": f"https://one/#/play/{self.joins}", "qr": "<svg/>", "renew_in_s": 600}

    def call(self, method, path, body=None):
        if self.error:
            raise self.error
        if (method, path) == ("GET", "/account/players"):
            return {"upload": bool(self.links), "paired": True, "name": "Barn", "players": [{"name": n, "linked_at": 1, "owner": False} for n in self.links]}
        if method == "DELETE":
            self.links.remove(path.rsplit("/", 1)[1].replace("%20", " "))
            return {"ok": True}
        assert method == "PUT" and path == f"/account/matches/{body['match_id']}"
        json.dumps(body)
        self.puts += 1
        self.matches[body["match_id"]] = body
        return {"ok": True}


@pytest.fixture
def cloud():
    return Cloud()


@pytest.fixture
def sync(db, cloud, tmp_path):
    return CloudMatches(db, cloud, tmp_path / "config.toml", now=lambda: cloud.now)


@pytest.fixture(autouse=True)
def clock(cloud):
    cloud.now = 1000.0


def play(db, match_id, mode="X01", close=True):
    db.open_match(match_id, mode, 501)
    if mode == "X01":
        db.insert_turn(match_id, "beat", 1, 1, 501, 60, False, False, [("T20", 60, 441)])
    else:
        db.record_killer_setup(match_id, False, False)
        db.insert_killer_turn(match_id, "beat", 3, [])
    if close:
        db.close_match(match_id)


def test_every_finished_match_goes_once(db, cloud, sync):
    play(db, "m1")
    play(db, "k1", "Killer")
    play(db, "open", close=False)
    sync.sync()
    assert set(cloud.matches) == {"m1", "k1"}
    assert cloud.matches["m1"]["origin"] == {"id": "a" * 32, "name": "Riverside"}
    sync.sync()
    assert cloud.puts == 2
    assert sync.status()["sent"] == 2 and sync.status()["pending"] == 0


def test_nothing_goes_while_nobody_has_an_account(db, cloud, sync):
    cloud.links = []
    play(db, "m1")
    sync.sync()
    assert cloud.puts == 0
    cloud.links = ["beat"]
    sync.sync()
    assert cloud.puts == 1


def test_a_correction_and_a_deletion_follow_and_a_reopened_match_waits(db, cloud, sync):
    play(db, "m1")
    sync.sync()
    db.reopen_match("m1")
    sync.sync()
    assert cloud.puts == 1
    db.close_match("m1")
    sync.sync()
    assert cloud.matches["m1"]["revision"] == 2
    db.delete_match("m1")
    sync.sync()
    assert (cloud.matches["m1"]["deleted"], cloud.matches["m1"]["revision"]) == (True, 3)
    sync.sync()
    assert cloud.puts == 3


def test_an_imported_match_stays_here(db, cloud, sync):
    play(db, "m1")
    db._conn.execute("UPDATE matches SET origin_id = 'x'")
    sync.sync()
    assert cloud.puts == 0


def test_after_a_merge_the_matches_go_again_with_the_new_name(cloud, tmp_path):
    db = StatsDB(str(tmp_path / "stats.db"))                # a merge makes a copy of the file first
    sync = CloudMatches(db, cloud, tmp_path / "config.toml", now=lambda: cloud.now)
    play(db, "m1")
    db.upsert_player("beat2")
    sync.sync()
    db.merge_players("beat", "beat2")
    sync.send_again()
    sync.sync()
    assert cloud.matches["m1"]["match"]["players"] == ["beat2"]
    sync.send_again()
    db.delete_match("m1")
    sync.sync()
    assert (cloud.matches["m1"]["deleted"], cloud.matches["m1"]["revision"]) == (True, 2)


def test_another_server_gets_everything_again(db, cloud, sync):
    play(db, "m1")
    sync.sync()
    cloud.relay = "https://two"
    sync.sync()
    assert cloud.puts == 2


def test_a_failure_goes_on_where_it_stopped(db, cloud, sync):
    for n in range(3):
        play(db, f"m{n}")
    call, left = cloud.call, [2]

    def breaks(method, path, body=None):
        if method == "PUT":
            left[0] -= 1
            if left[0] < 0:
                raise LocationError("not reachable")
        return call(method, path, body)
    cloud.call = breaks
    sync.sync()
    assert cloud.puts == 2 and sync.status()["error"]
    cloud.call = call
    sync.sync()
    assert cloud.puts == 3 and sync.status()["error"] is None


def test_a_refused_match_is_not_tried_for_ever_and_too_many_pauses(db, cloud, sync):
    play(db, "m1")
    call = cloud.call
    cloud.call = lambda m, p, b=None: (_ for _ in ()).throw(LocationError("too large", 413)) if m == "PUT" else call(m, p, b)
    sync.sync()
    assert sync.status()["pending"] == 0
    play(db, "m2")
    cloud.call = lambda m, p, b=None: (_ for _ in ()).throw(LocationError("too many", 429)) if m == "PUT" else call(m, p, b)
    sync.sync()
    cloud.call = call
    sync.sync()
    assert cloud.puts == 0
    cloud.now += 1000
    sync.sync()
    assert set(cloud.matches) == {"m2"}


def test_a_long_history_goes_in_rounds(db, cloud, sync, monkeypatch):
    monkeypatch.setattr("breakfast.cloud_matches.ROUND", 2)
    assert ROUND > 2
    for n in range(3):
        play(db, f"m{n}")
    sync.sync()
    assert (cloud.puts, sync.more) == (2, True)
    sync.sync()
    assert (cloud.puts, sync.more) == (3, False)


@pytest.mark.parametrize("status, shown", [(404, False), (503, False), (403, False), (500, True)])
def test_a_server_without_statistics_is_no_error(db, cloud, sync, status, shown):
    cloud.error = LocationError("no", status)
    sync.sync()
    assert bool(sync.status()["error"]) is shown


def test_a_player_is_connected_without_the_pin_and_disconnected_with_it(db, cloud, sync, monkeypatch):
    monkeypatch.setattr(server, "_locations", cloud)
    monkeypatch.setattr(server, "_cloud_matches", sync)
    db.upsert_player("doris")
    client = TestClient(server.app)
    answer = client.get("/api/cloud/players").json()
    assert answer["players"] == ["doris"] and answer["paired"] is True and cloud.named == "Barn"
    connect = lambda name: client.post("/api/cloud/players/connect", json={"player": name}).json()
    assert connect("Doris") == {"ok": True, "url": "https://one/#/play/own", "qr": "<svg/>", "renew_in_s": 600}
    assert connect("Ueli") == {"error": "unknown player"} and cloud.codes == ["doris"]
    cloud.links.append("ueli")
    answer = client.get("/api/cloud/players").json()
    assert [p["name"] for p in answer["linked"]] == ["beat", "ueli"] and "ueli" in db.list_players()
    assert client.post("/api/cloud/players/unlink", json={"player": "ueli", "pin": "0"}).json() == {"error": "wrong PIN"}
    assert [p["name"] for p in client.post("/api/cloud/players/unlink", json={"player": "ueli", "pin": "1234"}).json()["linked"]] == ["beat"]
    assert client.post("/api/cloud/matches/sync").json()["ok"]


def test_who_joins_with_the_code_of_the_player_selection_is_a_player_here(db, cloud, sync, monkeypatch):
    pushed = []
    monkeypatch.setattr(server, "_locations", cloud)
    monkeypatch.setattr(server, "_cloud_matches", sync)
    monkeypatch.setattr(server, "push", lambda: pushed.append(True))
    db.upsert_player("beat")
    db.upsert_player("sepp", hidden=True)
    client = TestClient(server.app)
    look = lambda: client.get("/api/cloud/join").json()
    assert look() == {"available": True, "url": "https://one/#/play/1", "qr": "<svg/>", "linked": ["beat"]}
    assert cloud.names == ["beat", "sepp"] and not pushed
    cloud.links.append("vreni")
    assert look()["linked"] == ["beat"]                          # asked a moment ago
    cloud.now += 5
    answer = look()
    assert answer["linked"] == ["beat", "vreni"] and pushed == [True] and "vreni" in db.list_players()
    assert answer["url"].endswith("/2") and "vreni" in cloud.names       # the next one cannot take the name
    cloud.now += 5
    assert look()["url"].endswith("/2")
    cloud.now += 600
    assert look()["url"].endswith("/3")


@pytest.mark.parametrize("status,answer", [(403, {"available": False}), (404, {"available": False}), (0, {"available": False, "error": "no"})])
def test_without_an_account_there_is_no_code(db, cloud, sync, monkeypatch, status, answer):
    monkeypatch.setattr(server, "_locations", cloud)
    monkeypatch.setattr(server, "_cloud_matches", sync)
    cloud.error = LocationError("no", status)
    assert TestClient(server.app).get("/api/cloud/join").json() == answer


def test_a_round_tells_about_who_joined(db, cloud, tmp_path):
    told = []
    sync = CloudMatches(db, cloud, tmp_path / "config.toml", now=lambda: cloud.now, on_players=lambda: told.append(True))
    sync.sync()
    sync.sync()
    assert told == [True] and db.list_players() == ["beat"]


def test_the_matches_go_again_after_nobody_had_an_account_here(db, cloud, sync):
    play(db, "m1")
    sync.sync()
    cloud.links, cloud.matches = [], {}
    sync.sync()
    assert cloud.matches == {}
    cloud.links = ["beat"]
    sync.sync()
    assert list(cloud.matches) == ["m1"]
