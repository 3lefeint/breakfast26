# The board cameras on a Linux host with Docker

The dart detection of Breakfast reads the three board cameras itself. Only one program can hold a camera, so nothing else on the host may use
them. For a Breakfast that runs in Docker, `install.sh` hands the cameras of the host to the container:

    tools/detection_host/install.sh [APP_DIR]       # APP_DIR: the checkout with docker-compose.yml (default ~/apps/breakfast26)

Run it as the user of the machine; sudo is asked for where it writes below `/etc` and `/usr/local`. It starts and stops nothing.

| file | goes to | what it does |
|------|---------|--------------|
| `breakfast-video-node.sh` | `/usr/local/bin/breakfast-video-node` | puts a camera into `/dev/breakfast-video/`, named after its USB port, and removes it again; called by the udev rule `99-breakfast-cameras.rules` that `install.sh` writes |
| `docker-compose.override.yml` | next to `docker-compose.yml` of the checkout | mounts that folder, adds the group `video` and the USB bus (a Stream Deck on the host). The container starts without cameras and sees one plugged in later |

Then rebuild Breakfast (`docker compose up -d --build` in the checkout) and choose which camera is camera 1 to 3 under Settings, Board Cameras.
