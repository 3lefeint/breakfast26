#!/usr/bin/env bash
# Sets up a Linux machine for the dart detection of Breakfast in Docker: the udev rule that hands the cameras to Breakfast and the
# compose override. Run it as the user of the machine; it asks for the sudo password where it writes below /etc and /usr/local. It
# starts and stops nothing.
#
#   tools/detection_host/install.sh [APP_DIR]       APP_DIR is the checkout with docker-compose.yml (default ~/apps/breakfast26)
#
# The cameras need no questions here: the rule puts every camera into /dev/breakfast-video/, named after its USB port without the bus
# number (which changes between boots and updates). Which camera is camera 1 to 3 is chosen in Breakfast under Settings.
# Settings (environment, for tests): UDEV_RULE, VIDEO_HELPER, SUDO.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="${1:-${APP_DIR:-$HOME/apps/breakfast26}}"
UDEV_RULE="${UDEV_RULE:-/etc/udev/rules.d/99-breakfast-cameras.rules}"
VIDEO_HELPER="${VIDEO_HELPER:-/usr/local/bin/breakfast-video-node}"
SUDO="${SUDO:-sudo}"

[ -f "$APP_DIR/docker-compose.yml" ] || { echo "no docker-compose.yml in $APP_DIR: give the folder of the checkout as the argument" >&2; exit 1; }

tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

{
  echo "# Hands the cameras to Breakfast: one node per camera in /dev/breakfast-video/, named after its USB port. Written by install.sh."
  echo "SUBSYSTEM==\"video4linux\", ATTR{index}==\"0\", ACTION==\"add|change\", RUN+=\"$VIDEO_HELPER add %k %M %m\""
  echo "SUBSYSTEM==\"video4linux\", ACTION==\"remove\", RUN+=\"$VIDEO_HELPER remove %M %m\""
} > "$tmp/rule"
$SUDO install -m 755 "$HERE/breakfast-video-node.sh" "$VIDEO_HELPER"
$SUDO install -m 644 "$tmp/rule" "$UDEV_RULE"
$SUDO udevadm control --reload-rules
$SUDO udevadm trigger --subsystem-match=video4linux
echo "cameras: $UDEV_RULE fills /dev/breakfast-video (helper $VIDEO_HELPER); choose them in Breakfast under Settings"

install -m 644 "$HERE/docker-compose.override.yml" "$APP_DIR/docker-compose.override.yml"
echo "compose override: $APP_DIR/docker-compose.override.yml"
echo "next: rebuild Breakfast (docker compose up -d --build in $APP_DIR), then choose the cameras under Settings, Board Cameras."
