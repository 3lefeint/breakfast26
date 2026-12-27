import asyncio

import pytest

from breakfast import config as cfg_mod
from breakfast.web import server


@pytest.fixture
def configure(tmp_path):
    path = tmp_path / "config.toml"

    def go(sections=None):
        cfg_mod.write(str(path), sections or {"web": {"port": 8080}})
        server.wire(None, None, config_path=str(path))
    yield go
    server.wire(None, None)


def patch(body):
    return asyncio.run(server.patch_config(body))


class TestRestartRequired:
    def test_a_value_that_did_not_change_needs_no_restart(self, configure):
        configure({"mqtt": {"host": "broker", "enabled": True}, "caller": {"enabled": True}})
        assert patch({"mqtt": {"host": "broker", "enabled": True}, "caller": {"enabled": True}}) == \
            {"saved": True, "restart_required": []}

    def test_a_changed_value_is_named_with_its_section(self, configure):
        configure({"mqtt": {"host": "broker"}})
        assert patch({"mqtt": {"host": "other"}, "caller": {"per_dart": False}})["restart_required"] == \
            ["mqtt.host", "caller.per_dart"]

    def test_removing_a_key_needs_a_restart_only_when_it_was_set(self, configure):
        configure({"mqtt": {"host": "broker"}})
        assert patch({"mqtt": {"host": None, "username": None}})["restart_required"] == ["mqtt.host"]

    def test_settings_that_apply_at_once_never_ask_for_a_restart(self, configure):
        configure()
        res = patch({"logging": {"level": "DEBUG"}, "online": {"relay_url": "wss://relay.example", "site_name": "Home"},
                     "telemetry": {"enabled": True}, "web": {"joke_of_the_day": False}})
        assert res == {"saved": True, "restart_required": []}


class TestWebPort:
    def test_outside_docker_the_port_is_the_one_of_the_config(self, configure, monkeypatch):
        configure({"web": {"port": 9000}})
        monkeypatch.setattr(server, "_in_docker", lambda: False)
        assert asyncio.run(server.web_port_get()) == {"mode": "config", "port": 9000}

    def test_in_docker_the_updater_answers(self, configure, monkeypatch):
        configure()
        monkeypatch.setattr(server, "_in_docker", lambda: True)
        monkeypatch.setattr(server, "_updater_get", lambda path: {"port": 9000, "supported": True, "phase": "idle"})
        assert asyncio.run(server.web_port_get()) == {"mode": "docker", "port": 9000, "supported": True, "phase": "idle"}

    def test_an_unreachable_updater_is_reported(self, configure, monkeypatch):
        configure()
        monkeypatch.setattr(server, "_in_docker", lambda: True)

        def boom(path):
            raise ConnectionError("refused")
        monkeypatch.setattr(server, "_updater_get", boom)
        res = asyncio.run(server.web_port_get())
        assert res["mode"] == "docker" and "refused" in res["error"]

    @pytest.mark.parametrize("port", [80, 70000, "9000", None, True])
    def test_a_port_out_of_range_is_refused(self, configure, monkeypatch, port):
        configure()
        monkeypatch.setattr(server, "_in_docker", lambda: True)
        monkeypatch.setattr(server, "_updater_post", lambda path, body=None: pytest.fail("must not be asked"))
        assert asyncio.run(server.web_port_set({"port": port}))["code"] == "invalid"

    def test_outside_docker_it_is_refused(self, configure, monkeypatch):
        configure()
        monkeypatch.setattr(server, "_in_docker", lambda: False)
        assert asyncio.run(server.web_port_set({"port": 9000}))["code"] == "not_docker"

    def test_in_docker_the_updater_is_asked(self, configure, monkeypatch):
        configure()
        monkeypatch.setattr(server, "_in_docker", lambda: True)
        calls = []
        monkeypatch.setattr(server, "_updater_post", lambda path, body=None: calls.append((path, body)) or {"ok": True})
        assert asyncio.run(server.web_port_set({"port": 9000})) == {"ok": True}
        assert calls == [("/port", {"port": 9000})]


class TestResetBoard:
    def test_it_goes_to_the_dart_detection(self, monkeypatch):
        calls = []
        server.wire(None, None, detection_port=8770)
        monkeypatch.setattr(server, "_detection_call", lambda method, path, *a, **kw: calls.append((method, path)) or (200, b"", ""))
        assert asyncio.run(server.control_reset_board()) == {"ok": True}
        assert calls == [("POST", "/api/reset")]

    def test_without_the_page_of_the_detection_it_says_so(self):
        server.wire(None, None)
        assert asyncio.run(server.control_reset_board()) == {"error": "dart detection is off"}


class TestMqttSwitch:
    def test_it_is_off_until_a_host_is_set(self, configure):
        configure()
        assert asyncio.run(server.get_config())["mqtt"]["enabled"] is False

    def test_a_host_without_the_switch_counts_as_on(self, configure):
        configure({"mqtt": {"host": "broker"}})
        assert asyncio.run(server.get_config())["mqtt"]["enabled"] is True
