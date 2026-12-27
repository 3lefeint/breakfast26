import logging
import tomllib
from types import SimpleNamespace

import tomli_w

from breakfast.config import load, write, apply_runtime, merge, migrate


class TestConfigLoad:
    def test_load_missing_file(self, tmp_path):
        result = load(tmp_path / "nonexistent.toml")
        assert result == {}

    def test_load_existing(self, tmp_path):
        path = tmp_path / "config.toml"
        with open(path, "wb") as f:
            tomli_w.dump({"mqtt": {"host": "broker", "port": 1883}}, f)
        result = load(path)
        assert result["mqtt"]["host"] == "broker"
        assert result["mqtt"]["port"] == 1883


class TestConfigWrite:
    def test_write_creates_file(self, tmp_path):
        path = tmp_path / "config.toml"
        write(path, {"mqtt": {"host": "myhost"}})
        assert path.exists()
        with open(path, "rb") as f:
            result = tomllib.load(f)
        assert result["mqtt"]["host"] == "myhost"

    def test_write_deep_merges(self, tmp_path):
        path = tmp_path / "config.toml"
        with open(path, "wb") as f:
            tomli_w.dump({"mqtt": {"port": 1883}}, f)
        write(path, {"mqtt": {"host": "myhost"}})
        with open(path, "rb") as f:
            result = tomllib.load(f)
        assert result["mqtt"]["host"] == "myhost"
        assert result["mqtt"]["port"] == 1883   # preserved

    def test_write_preserves_other_sections(self, tmp_path):
        path = tmp_path / "config.toml"
        with open(path, "wb") as f:
            tomli_w.dump({"mqtt": {"host": "broker"}, "logging": {"level": "INFO"}}, f)
        write(path, {"logging": {"level": "DEBUG"}})
        with open(path, "rb") as f:
            result = tomllib.load(f)
        assert result["mqtt"]["host"] == "broker"   # unchanged
        assert result["logging"]["level"] == "DEBUG"

    def test_write_overwrites_scalar(self, tmp_path):
        path = tmp_path / "config.toml"
        with open(path, "wb") as f:
            tomli_w.dump({"mqtt": {"host": "old"}}, f)
        write(path, {"mqtt": {"host": "new"}})
        with open(path, "rb") as f:
            result = tomllib.load(f)
        assert result["mqtt"]["host"] == "new"

    def test_write_none_value_removes_key(self, tmp_path):
        path = tmp_path / "config.toml"
        with open(path, "wb") as f:
            tomli_w.dump({"mqtt": {"host": "old", "port": 1883}}, f)
        write(path, {"mqtt": {"host": None}})
        with open(path, "rb") as f:
            result = tomllib.load(f)
        assert "host" not in result["mqtt"]
        assert result["mqtt"]["port"] == 1883   # untouched key preserved

    def test_write_none_value_for_missing_key_is_a_no_op(self, tmp_path):
        path = tmp_path / "config.toml"
        write(path, {"mqtt": {"host": None}})
        with open(path, "rb") as f:
            result = tomllib.load(f)
        assert "host" not in result.get("mqtt", {})


class TestApplyRuntime:
    def test_apply_runtime_sets_log_level(self):
        original = logging.root.level
        try:
            apply_runtime({"log_level": "DEBUG"})
            assert logging.root.level == logging.DEBUG
        finally:
            logging.root.setLevel(original)

    def test_apply_runtime_unknown_level_no_crash(self):
        original = logging.root.level
        try:
            apply_runtime({"log_level": "NOTAVALIDLEVEL"})
            # should not raise, just silently ignore
        finally:
            logging.root.setLevel(original)


class TestMigrate:
    OLD = {"mode": "direct",
           "direct": {"email": "a@example.com", "password": "x", "board_id": "b", "board_ws_url": "ws://h:3180/api/events", "record": "r.jsonl"},
           "mqtt": {"host": "broker", "base_topic": "autodarts"}, "cameras": {"enabled": False, "ports": ["1.1", "1.2", "1.3"]}}

    def _write(self, tmp_path, cfg):
        path = tmp_path / "config.toml"
        path.write_bytes(tomli_w.dumps(cfg).encode())
        return path

    def test_the_old_settings_go_and_the_rest_stays(self, tmp_path):
        path = self._write(tmp_path, self.OLD)
        backup = migrate(path)
        assert load(path) == {"mode": "direct", "direct": {"record": "r.jsonl"}, "mqtt": {"host": "broker"},
                              "cameras": {"ports": ["1.1", "1.2", "1.3"]}}
        assert backup.name == "config.toml.bak" and load(backup) == self.OLD

    def test_it_happens_once_so_a_base_topic_set_later_stays(self, tmp_path):
        path = self._write(tmp_path, self.OLD)
        migrate(path)
        write(path, {"mqtt": {"base_topic": "autodarts"}})
        assert migrate(path) is None
        assert load(path)["mqtt"]["base_topic"] == "autodarts"

    def test_a_base_topic_of_ones_own_is_kept(self, tmp_path):
        path = self._write(tmp_path, {**self.OLD, "mqtt": {"base_topic": "darts/home"}})
        migrate(path)
        assert load(path)["mqtt"]["base_topic"] == "darts/home"

    def test_a_file_without_old_settings_is_not_touched(self, tmp_path):
        path = tmp_path / "config.toml"
        path.write_text("# mine\n[web]\nport = 8080\n")
        assert migrate(path) is None
        assert path.read_text().startswith("# mine") and not (tmp_path / "config.toml.bak").exists()
        assert migrate(tmp_path / "none.toml") is None

    def test_the_new_default_base_topic(self):
        args = SimpleNamespace(mode="direct")
        merge(args, {})
        assert args.mqtt_base_topic == "breakfast"
