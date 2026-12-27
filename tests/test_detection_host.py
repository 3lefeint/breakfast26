"""The files that hand the board cameras of a Linux host to the container."""
import os
import subprocess
from pathlib import Path

HOST = Path(__file__).resolve().parents[1] / "tools" / "detection_host"


def test_the_installer_writes_the_rule_the_helper_and_the_override(tmp_path):
    app, bin_dir = tmp_path / "app", tmp_path / "bin"
    app.mkdir(), bin_dir.mkdir()
    (app / "docker-compose.yml").write_text("")
    (bin_dir / "udevadm").write_text("#!/bin/sh\n")
    (bin_dir / "udevadm").chmod(0o755)
    rule, helper = tmp_path / "cameras.rules", tmp_path / "breakfast-video-node"
    env = {**os.environ, "SUDO": "", "UDEV_RULE": str(rule), "VIDEO_HELPER": str(helper), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    out = subprocess.run(["bash", str(HOST / "install.sh"), str(app)], env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert f"{helper} add %k %M %m" in rule.read_text() and os.access(helper, os.X_OK)
    assert (app / "docker-compose.override.yml").read_text() == (HOST / "docker-compose.override.yml").read_text()


def test_the_installer_needs_the_folder_of_the_checkout(tmp_path):
    out = subprocess.run(["bash", str(HOST / "install.sh"), str(tmp_path)], env={**os.environ, "SUDO": "false"}, capture_output=True, text=True)
    assert out.returncode == 1 and "no docker-compose.yml" in out.stderr


def test_the_host_files_fit_no_single_machine():
    for path in HOST.iterdir():
        assert "pci-0000" not in path.read_text(), path.name


def test_the_override_mounts_the_camera_folder_and_needs_no_own_build():
    text = (HOST / "docker-compose.override.yml").read_text()
    assert "- /dev/breakfast-video:/dev/breakfast-video" in text and "\n    devices:" not in text      # no `devices:` entry: it would stop the container while a camera is missing
    assert "build:" not in text and '- "44"' in text         # the container does not run as root: it needs the group of the camera nodes
    assert "- /dev/bus/usb:/dev/bus/usb" in text and "c 189:* rmw" in text and "c 81:* rmw" in text
