"""FastAPI web server — real-time browser UI for Breakfast."""

import asyncio
import json
import logging
import os
import random
import re
import tempfile
import threading
import time
import tomllib
from pathlib import Path
from typing import Annotated, Literal

import requests
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.openapi.utils import get_openapi
from pydantic import AfterValidator, BaseModel, Field
from starlette.background import BackgroundTask

from breakfast import __release_date__, __version__
from breakfast import achievement_sounds as ach_sounds
from breakfast import scene_slot, scene_sounds
from breakfast import sound_edit as sound_edit_mod
from breakfast import scenes as scenes_mod
from breakfast import scenes_default as scenes_default_mod
from breakfast.bot import X01_LEVELS
from breakfast import achievements as ach_mod
from breakfast import config as cfg_mod
from breakfast.detection import devices as camera_devices
from breakfast import changelog as changelog_mod
from breakfast import joke as joke_mod
from breakfast import known_players as kp
from breakfast import names as names_mod
from breakfast import tournament as tournament_mod
from breakfast import circle_sync as circle_sync_mod
from breakfast import cloud_matches as cloud_matches_mod
from breakfast import cloud_names as cloud_names_mod
from breakfast import cloud_scenes as cloud_scenes_mod
from breakfast import shared_sounds as shared_sounds_mod
from breakfast import locations as locations_mod
from breakfast import online as online_mod
from breakfast import db_backup
from breakfast import telemetry as telemetry_mod
from breakfast.update_check import UpdateChecker
from breakfast import frozen, self_update
from breakfast import voicepack
from breakfast import streamdeck as streamdeck_mod
from breakfast import voicepack_editor as ve
from breakfast import voicepack_overlay as vo
from breakfast import checkout_routes as co_routes
from breakfast.checkout_training import RANGES as CHECKOUT_RANGES

log = logging.getLogger(__name__)

_STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")

# Vite/Svelte build output (frontend/ -> breakfast/web/dist via the
# Dockerfile's node builder stage) — cut over as of this version, replacing
# the old hand-written templates entirely.
_DIST_DIR             = os.path.join(os.path.dirname(__file__), "dist")
_DIST_INDEX_PATH      = os.path.join(_DIST_DIR, "index.html")
_DIST_AUDIO_HTML_PATH = os.path.join(_DIST_DIR, "audio.html")

# ── Shared state (injected via wire()) ───────────────────────────────────────

_game_state = None
_elim_ctrl = None
_tb_ctrl = None
_killer_ctrl = None
_x01_ctrl = None
_tournament_ctrl = None
_resume_offers = None
_update_checker = None
_ft_ctrl = None
_co_ctrl = None
_bb_ctrl = None
_wu_ctrl = None
_online = None
_locations = None
_circle = None
_shared = None
_cloud_scenes = None
_cloud_matches = None
_cloud_names = None
_cloud_client = None
_stats_tracker = None
_stats_db = None
_mqtt_pub = None
_start_time: float = time.time()
_config_path: str | None = None
_CHANGELOG_PATH = Path(__file__).resolve().parents[2] / "CHANGELOG.md"
_BUILD_INFO_PATH = Path(__file__).resolve().parents[1] / "build_info.txt"


def read_build_info(path: Path = _BUILD_INFO_PATH) -> dict:
    """Branch and short commit of a test build: the file `breakfast/build_info.txt` ("<branch> <commit>") is added
    to a `git archive` by the deploy command; a release does not have it. {} without a usable file."""
    try:
        parts = path.read_text(encoding="utf-8").split()
    except OSError:
        return {}
    if len(parts) != 2:
        return {}
    return {"branch": parts[0], "commit": parts[1]}


_build_info: dict = read_build_info()
_audio_engine = None
_scene_engine = None
_board_manager_url: str | None = None
_streamdeck = None
_web_port = 8080
_detection_port: int | None = None      # port of the diagnostics server of the own dart detection (worker process), None when it is off
_voicepack_status = {"running": False, "done": 0, "skipped": 0, "total": 0, "error": None}
_dev_demo = None
_elim_beat_hint = False   # `[web] elimination_beat_hint`, kept here because every push sends it

# ── WebSocket broadcaster ─────────────────────────────────────────────────────

_loop: asyncio.AbstractEventLoop | None = None
_clients: set[WebSocket] = set()
_audio_clients: set[WebSocket] = set()


def wire(game_state, elim_ctrl,
         cloud_client=None, stats_tracker=None, mqtt_pub=None, config_path=None,
         audio_engine=None, board_manager_url: str | None = None, dev_demo=None,
         tb_ctrl=None, killer_ctrl=None, ft_ctrl=None, bb_ctrl=None, co_ctrl=None, x01_ctrl=None, tournament_ctrl=None,
         wu_ctrl=None, resume_offers=None, scene_engine=None, detection_port: int | None = None):
    global _detection_port, _scene_engine, _resume_offers, _game_state, _elim_ctrl, _tb_ctrl, _killer_ctrl, _x01_ctrl, _tournament_ctrl, _ft_ctrl, _bb_ctrl, _wu_ctrl, _co_ctrl, _cloud_client, _stats_tracker, \
            _stats_db, _mqtt_pub, _config_path, _audio_engine, _board_manager_url, \
            _dev_demo, _online, _locations, _circle, _shared, _cloud_scenes, _cloud_matches, _cloud_names, _elim_beat_hint, _streamdeck
    _detection_port = detection_port
    _scene_engine = scene_engine
    _game_state = game_state
    _elim_ctrl = elim_ctrl
    _tb_ctrl = tb_ctrl
    _killer_ctrl = killer_ctrl
    _x01_ctrl = x01_ctrl
    _tournament_ctrl = tournament_ctrl
    _resume_offers = resume_offers
    _ft_ctrl = ft_ctrl
    _co_ctrl = co_ctrl
    _bb_ctrl = bb_ctrl
    _wu_ctrl = wu_ctrl
    _online = online_mod.OnlineSession(elim_ctrl, on_change=push, x01=x01_ctrl) if elim_ctrl else None
    if x01_ctrl:
        x01_ctrl.tracker = stats_tracker
    _locations = locations_mod.Locations(config_path) if config_path else None
    _cloud_client = cloud_client
    _stats_tracker = stats_tracker
    _stats_db = stats_tracker._db if stats_tracker else None
    _mqtt_pub = mqtt_pub
    _config_path = config_path
    if _scene_engine and config_path:
        _scene_engine.fun = bool(cfg_mod.load(config_path).get("caller", {}).get("fun", False))
    _circle = None
    _shared = None
    _cloud_scenes = None
    _cloud_matches = None
    _cloud_names = None
    if _locations and _stats_db:
        _shared = shared_sounds_mod.SharedSounds(_stats_db, config_path, engine=lambda: _scene_engine, audio=lambda: _audio_engine)
        _cloud_scenes = cloud_scenes_mod.CloudScenes(_stats_db, _locations, config_path, _shared, engine=lambda: _scene_engine,
                                                     audio=lambda: _audio_engine)
        _cloud_matches = cloud_matches_mod.CloudMatches(_stats_db, _locations, config_path, on_players=push)
        if audio_engine:
            audio_cfg = cfg_mod.load(config_path).get("audio", {})
            clips = Path(audio_cfg.get("dir", "sounds")) / cloud_names_mod.SUBDIR
            _cloud_names = cloud_names_mod.CloudNames(_locations, config_path, clips, audio_cfg.get("profile"))
            audio_engine.library_dirs.append(str(clips))
            audio_engine.name_clip = _cloud_names.file_of
        _circle = circle_sync_mod.CircleSync(_stats_db, _locations, config_path, __version__,
                                             voice_packs=lambda: list(_voicepack_plans()), on_voice=_voice_entry_changed,
                                             busy=_a_game_is_running, shared=_shared, account_scenes=_cloud_scenes, account_matches=_cloud_matches,
                                             account_names=_cloud_names)
        _stats_db.on_match_closed = _match_closed
        _stats_db.on_match_deleted = _circle.match_deleted
    _audio_engine = audio_engine
    _board_manager_url = board_manager_url
    if _streamdeck:
        _streamdeck.stop()
    _streamdeck = None
    if config_path and game_state:
        _streamdeck = streamdeck_mod.StreamDeckService(config_path, run_control, web_base=lambda: f"http://127.0.0.1:{_web_port}",
                                                       values=_game_values,
                                                       flags=lambda: {"fun_mode": bool(_scene_engine and _scene_engine.fun)},
                                                       sounds=lambda: scene_sounds.files(_audio_engine))
        _streamdeck.board_status = game_state.board_status
        game_state.board_status_listeners.append(_streamdeck.on_board_status)
    _dev_demo = dev_demo
    web_cfg = (cfg_mod.load(config_path) if config_path else {}).get("web", {})
    _elim_beat_hint = web_cfg.get("elimination_beat_hint") is True
    if config_path:
        _lowercase_voicepack_names()


def _lowercase_voicepack_names():
    """Player names are stored in lower case (names.py): the keys of the private voice-pack files and the voice
    files of those keys get the lower-case form too, once."""
    directory = Path(_config_path).parent / "voicepack"
    for file in sorted(directory.glob("*.toml")) if directory.is_dir() else []:
        try:
            renames = vo.lowercase_keys(file)
            if renames:
                moved = vo.rename_sound_files(_voicepack_out_dir(file.stem), renames)
                log.info("Voice pack %s: %d player keys and %d voice files changed to lower case",
                         file.stem, len(renames), len(moved))
        except (OSError, ValueError):
            log.exception("Player keys of %s could not be changed to lower case", file.name)


def _build_payload() -> dict:
    game_snap = _game_state.snapshot() if _game_state else {}
    if _elim_ctrl and _elim_ctrl.game:
        elim_snap = {**_elim_ctrl.game.snapshot(), "bot_paused": _elim_ctrl.bot_paused}
    elif _elim_ctrl:
        elim_snap = {"active": False}
    else:
        elim_snap = None
    if _tb_ctrl and _tb_ctrl.game:
        tb_snap = _tb_ctrl.game.snapshot()
    elif _tb_ctrl:
        tb_snap = {"active": False}
    else:
        tb_snap = None
    if _killer_ctrl and _killer_ctrl.game:
        killer_snap = {**_killer_ctrl.game.snapshot(), "bot_paused": _killer_ctrl.bot_paused}
    elif _killer_ctrl:
        killer_snap = {"active": False}
    else:
        killer_snap = None
    if _x01_ctrl and _x01_ctrl.game:
        x01_snap = {**_x01_ctrl.game.snapshot(), "bot_paused": _x01_ctrl.bot_paused}
    elif _x01_ctrl:
        x01_snap = {"active": False}
    else:
        x01_snap = None
    if _ft_ctrl and _ft_ctrl.game:
        ft_snap = _ft_ctrl.game.snapshot()
    elif _ft_ctrl:
        ft_snap = {"active": False}
    else:
        ft_snap = None
    if _bb_ctrl and _bb_ctrl.game:
        bb_snap = _bb_ctrl.game.snapshot()
    elif _bb_ctrl:
        bb_snap = {"active": False}
    else:
        bb_snap = None
    if _wu_ctrl and _wu_ctrl.game:
        wu_snap = _wu_ctrl.game.snapshot()
    elif _wu_ctrl:
        wu_snap = {"active": False}
    else:
        wu_snap = None
    if _co_ctrl and _co_ctrl.game:
        co_snap = _co_ctrl.game.snapshot()
    elif _co_ctrl:
        co_snap = {"active": False}
    else:
        co_snap = None
    session_stats = _stats_tracker.computed_session_stats() if _stats_tracker else {}
    known_players = kp.load(_stats_db)
    return {
        "game": game_snap,
        "board_darts": _game_state.board_darts.snapshot() if _game_state else None,
        "board_view": _board_view_darts(),
        "detection": _game_state.detection if _game_state else None,
        "elimination": elim_snap,
        "elimination_beat_hint": _elim_beat_hint,
        "target_battle": tb_snap,
        "killer": killer_snap,
        "x01": x01_snap,
        "tournament": _tournament_ctrl.snapshot() if _tournament_ctrl else None,
        "field_training": ft_snap,
        "black_belt": bb_snap,
        "warm_up": wu_snap,
        "checkout_training": co_snap,
        "known_players": known_players,
        "hidden_players": _stats_db.listed_hidden_players() if _stats_db else [],
        "player_colors": _stats_db.player_colors() if _stats_db else {},
        "elimination_wins": kp.load_wins(_stats_db),
        "x01_wins": kp.load_x01_wins(_stats_db),
        "players_missing_audio": (
            [n for n in known_players if not _audio_engine.has_name_audio(n.lower())]
            if _audio_engine else []
        ),
        "has_cloud_control": _cloud_client is not None,
        "session_stats": session_stats,
        "voicepack_generation": _voicepack_status,
        "dev_demo": _dev_demo.status() if _dev_demo else None,
        "online": _online.status() if _online and _online.active else None,
        "update": _update_checker.status() if _update_checker else None,
        "resume": _resume_offers.offers() if _resume_offers else [],
        "running_game": _running_game(),
    }


def _running_game():
    """The game in play that a restart or an update would end: {"mode", "resumable"}, None when there is none. A
    match of X01, Elimination or Killer is saved and offered again after the restart."""
    if _tournament_ctrl and _tournament_ctrl.running:
        return {"mode": "Tournament", "resumable": True}
    for mode, ctrl in (("X01", _x01_ctrl), ("Elimination", _elim_ctrl), ("Killer", _killer_ctrl)):
        game = ctrl.game if ctrl else None
        if game and game.state == "playing":
            return {"mode": mode, "resumable": not getattr(game, "online", None)}
    for mode, ctrl in (("Target Battle", _tb_ctrl), ("Field Training", _ft_ctrl), ("Black Belt", _bb_ctrl),
                       ("Warm-up", _wu_ctrl), ("Checkout Training", _co_ctrl)):
        if ctrl and ctrl.active:
            return {"mode": mode, "resumable": False}
    return None


def _board_view_darts():
    """The darts to draw on the board of a game view: those the board reports (none without a board
    connection) plus those of the turn in progress that were entered by hand."""
    if _game_state and _game_state.cloud_darts is not None:         # a match played in Autodarts: its darts are all there is
        return list(_game_state.cloud_darts)
    darts = (_game_state.board_darts.snapshot() if _game_state else None) or []
    for ctrl in (_x01_ctrl, _elim_ctrl, _tb_ctrl, _killer_ctrl, _ft_ctrl, _bb_ctrl, _wu_ctrl, _co_ctrl):
        game = ctrl.game if ctrl else None
        manual = game.manual_darts() if game and hasattr(game, "manual_darts") else []
        for index, dart in manual:
            darts.insert(min(index, len(darts)), dart)
    return [{**d, "n": i + 1} for i, d in enumerate(darts)]


def _board_index(ctrl, dart_index: int):
    """Where dart `dart_index` of the running turn sits among the darts the board reports, None for
    a dart that was entered by hand."""
    game = ctrl.game if ctrl else None
    return game.board_index(dart_index) if game else dart_index


def _move_board_dart(index: int | None, field: str, point: dict | None = None):
    """Show a corrected dart at the point it was tapped at, or at the center of its new field."""
    if index is not None and _game_state and _game_state.board_darts.override(index, field, point):
        push()


def _last_turn_throw(ctrl, dart_index: int):
    """Dart `dart_index` of the last finished turn as it is now, before a correction replaces it; None when there is none."""
    throws = getattr(ctrl.game, "_last_turn_throws", None) if ctrl and ctrl.game else None
    return dict(throws[dart_index]) if throws and 0 <= dart_index < len(throws) else None


def _turn_throw(ctrl, dart_index: int):
    """Dart `dart_index` of the turn in progress as it is now, before a correction replaces it, or the dart undo took back from
    that place; None when there is neither."""
    game = ctrl.game if ctrl else None
    throws = getattr(game, "_last_throws", None) or []
    n = min(len(throws), len(getattr(game, "_current_darts", None) or []))
    if 0 <= dart_index < n:
        return dict(throws[dart_index])
    taken = game.taken_back(dart_index) if hasattr(game, "taken_back") else None    # a dart undo took back, entered again
    return dict(taken) if taken else None


def _label_correction(old: dict | None, field: str, point: dict | None = None):
    """A dart was corrected: the own dart detection learns what it got wrong (a free label). A dart it counted is named by the
    position it gave it (`old` is the dart before the correction), so the label finds it also after the darts were pulled or the
    turn was undone; a dart it never counted, entered by hand, is an `unseen` label. A dart placed by hand before teaches nothing."""
    if not _detection_port:
        return
    from urllib.parse import quote
    coords = (old or {}).get("coords")
    if coords and (old or {}).get("detection") is not None:
        what = f"at=1&ax={coords['x']}&ay={coords['y']}"
    elif not coords:
        what = "unseen=1"
    else:
        return
    where = f"&x={point['x']}&y={point['y']}" if point else ""
    threading.Thread(target=_detection_call, daemon=True, args=("POST", f"/api/label?{what}&field={quote(field)}{where}")).start()


async def _send_to(clients: set, data: dict):
    dead = set()
    for ws in clients:
        try:
            await ws.send_json(data)
        except Exception:
            dead.add(ws)
    clients.difference_update(dead)


def _game_values():
    """What a Stream Deck key can show of the game in play (X01 or Elimination): the player on turn, his remaining
    score or lives, the darts of the turn and the round. None while no such game is running."""
    for ctrl in (_x01_ctrl, _elim_ctrl):
        game = ctrl.game if ctrl else None
        if not game or game.state != "playing":
            continue
        snap = game.snapshot()
        current = next((p for p in snap["players"] if p.get("current")), {})
        return {"player": snap["current_player"], "remaining": current.get("remaining"), "lives": current.get("lives"),
                "darts": len(snap["current_darts"]), "round": snap.get("round")}
    return None


def push():
    """Call from any thread after state changes to push to all browser clients."""
    if _streamdeck:
        _streamdeck.on_game_change()
    if _loop and _loop.is_running() and _clients:
        asyncio.run_coroutine_threadsafe(_send_to(_clients, _build_payload()), _loop)


def push_sound(instruction: dict):
    """Call from any thread to send a play instruction to audio-role clients."""
    if _loop and _loop.is_running() and _audio_clients:
        asyncio.run_coroutine_threadsafe(_send_to(_audio_clients, instruction), _loop)


def push_achievement(message: dict):
    """Call from any thread to tell every browser client about an earned achievement."""
    if _streamdeck:
        _streamdeck.flash()
    if _loop and _loop.is_running() and _clients:
        asyncio.run_coroutine_threadsafe(_send_to(_clients, message), _loop)


def push_scene(message: dict):
    """Call from any thread to show a scene's overlay on every browser client (the TV views draw it)."""
    if _loop and _loop.is_running() and _clients:
        asyncio.run_coroutine_threadsafe(_send_to(_clients, message), _loop)


def audio_client_count() -> int:
    return len(_audio_clients)


# ── FastAPI app ───────────────────────────────────────────────────────────────

app = FastAPI(title="Breakfast", docs_url="/docs", redoc_url=None,
              description="The REST API of Breakfast. The graph of a scene (nodes, edges, facts, limits) is described in SCENES.md.")
app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")
if os.path.isdir(os.path.join(_DIST_DIR, "assets")):
    app.mount("/assets", StaticFiles(directory=os.path.join(_DIST_DIR, "assets")), name="assets")


@app.get("/", response_class=HTMLResponse)
async def index():
    with open(_DIST_INDEX_PATH, encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/audio", response_class=HTMLResponse)
async def audio_page():
    with open(_DIST_AUDIO_HTML_PATH, encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(os.path.join(_STATIC_DIR, "favicon.ico"))


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    _clients.add(ws)
    # Only clients that opted in via /ws?role=audio receive play instructions,
    # so a phone glancing at the scoreboard doesn't start blaring calls.
    role = ws.query_params.get("role")
    if role == "audio":
        _audio_clients.add(ws)
    log.info("WS connected (role=%s, clients=%d)", role or "default", len(_clients))
    try:
        await ws.send_json(_build_payload())
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        _clients.discard(ws)
        _audio_clients.discard(ws)
        log.info("WS disconnected (role=%s, clients=%d)", role or "default", len(_clients))


@app.get("/api/sound/{filename}")
async def get_sound(filename: str, v: str | None = None):
    if not _audio_engine:
        raise HTTPException(status_code=404, detail="no audio engine configured")
    path = _audio_engine.resolve(filename)
    if not path:
        raise HTTPException(status_code=404, detail="unknown sound file")
    # The same filename (e.g. "matchon.mp3") can resolve to a different file
    # depending on the active [audio] profile, so the browser must not keep a
    # stale cached response after a profile change — but the profile can't
    # change without a full restart (it's not in config.py's RUNTIME_FIELDS),
    # so instead of forbidding all caching, the frontend appends `?v=` (see
    # AudioEngine.version, a hash of the resolved dir search path) to every
    # sound URL. `v` isn't used for resolution — it exists only so the URL
    # itself changes when the profile changes, which is all a cache needs to
    # invalidate correctly. This lets repeated sounds (e.g. a called number)
    # be served from cache instead of re-fetched every time.
    return FileResponse(path, media_type="audio/mpeg", headers={
        "Cache-Control": "public, max-age=31536000, immutable",
    })


# ── REST: state ───────────────────────────────────────────────────────────────

@app.get("/api/state")
async def get_state():
    return _build_payload()


@app.get("/api/changelog")
async def get_changelog():
    """CHANGELOG.md as versions with their sections, for the About page."""
    try:
        text = _CHANGELOG_PATH.read_text(encoding="utf-8")
    except OSError:
        return {"versions": []}
    return {"versions": changelog_mod.parse_changelog(text)}


SUPPORTED_LANGUAGES = ("en", "de")


_AURORA_KEYS = ("aurora_base", "aurora_1", "aurora_2", "aurora_3")
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
AURORA_PALETTES = ("ocean", "sunset", "forest", "northern", "ember", "lavender", "graphite", "sakura")
# [web] settings of the look that are whole numbers: (lowest, highest, default)
_LOOK_NUMBERS = {
    "aurora_speed": (25, 300, 100),         # % of the normal speed of the drift
    "aurora_intensity": (30, 115, 100),     # % of the normal strength of the color areas
    "aurora_blur": (30, 200, 100),          # % of the normal softness
    "aurora_pause_idle": (0, 240, 0),       # minutes without input until the aurora stops, 0 = never
    "glass_strength": (50, 200, 100),       # % of the normal milkiness of the glass panels
    "bar_opacity": (50, 100, 92),           # % the top bar covers the page that scrolls under it
}


def _palette(web: dict) -> str | None:
    """The palette in use: the chosen one, else the theme of an older config (the themes became palettes)."""
    for key in ("aurora_palette", "theme"):
        if web.get(key) in AURORA_PALETTES:
            return web[key]
    return None


def _look_number(web: dict, key: str) -> int:
    low, high, default = _LOOK_NUMBERS[key]
    value = web.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else default


def _bad_look_value(key: str, value):
    """The error message for a [web] look setting that is out of range, or None if it is fine."""
    if value is None:
        return None
    if key in _AURORA_KEYS and not _HEX_COLOR.match(str(value)):
        return f"{key} must be a color like #1a2b3c"
    if key in _LOOK_NUMBERS:
        low, high, _ = _LOOK_NUMBERS[key]
        if not (isinstance(value, int) and not isinstance(value, bool) and low <= value <= high):
            return f"{key} must be a whole number from {low} to {high}"
    if key == "aurora_palette" and value not in ("", *AURORA_PALETTES):
        return "aurora_palette must be one of: " + ", ".join(AURORA_PALETTES)
    if key in ("aurora_streaks", "elimination_beat_hint") and not isinstance(value, bool):
        return f"{key} must be true or false"
    return None


@app.get("/api/appearance")
async def get_appearance():
    """The look every page applies at start: the palette (None = the default one) and the accent color, the
    colors of the aurora (None = the one of the palette) and whether the aurora moves."""
    web = (cfg_mod.load(_config_path) if _config_path else {}).get("web", {})
    return {
        "accent_color": web.get("accent_color"),
        "aurora_animation": bool(web.get("aurora_animation", True)),
        "aurora": {key.removeprefix("aurora_"): (web.get(key) or None) for key in _AURORA_KEYS},
        "palette": _palette(web),
        "streaks": bool(web.get("aurora_streaks", True)),
        "speed": _look_number(web, "aurora_speed"),
        "intensity": _look_number(web, "aurora_intensity"),
        "blur": _look_number(web, "aurora_blur"),
        "pause_idle": _look_number(web, "aurora_pause_idle"),
        "glass": _look_number(web, "glass_strength"),
        "bar": _look_number(web, "bar_opacity"),
    }


@app.get("/api/language")
async def get_language():
    """The language of the interface, `[web] language`; anything unknown falls back to English."""
    raw = cfg_mod.load(_config_path) if _config_path else {}
    language = raw.get("web", {}).get("language", "en")
    return {"language": language if language in SUPPORTED_LANGUAGES else "en",
            "supported": list(SUPPORTED_LANGUAGES)}


@app.get("/api/telemetry")
async def get_telemetry():
    """What usage reporting would send and what it sent lately; disabled and empty before it is started."""
    t = telemetry_mod.get()
    if t is None:
        return {"enabled": False, "endpoint": None, "install_id": None, "version": None, "platform": None,
                "queued": [], "sent": []}
    return t.preview()


@app.post("/api/telemetry/client-error")
async def post_telemetry_client_error(body: dict):
    """An uncaught error of the web page: its name and where it happened, nothing else is taken over."""
    t = telemetry_mod.get()
    name = body.get("name")
    if t is not None and isinstance(name, str):
        t.error(name, "frontend", body.get("frames"), source="frontend")
    return {"ok": True}


@app.get("/api/joke")
async def get_joke():
    """Joke of the day; `[web] joke_of_the_day = false` turns it off and makes no outbound call."""
    raw = cfg_mod.load(_config_path) if _config_path else {}
    if not raw.get("web", {}).get("joke_of_the_day", True):
        return {"enabled": False, "joke": None, "source": None}
    return {"enabled": True, **await asyncio.to_thread(joke_mod.joke_of_the_day)}


@app.get("/api/health")
async def get_health():
    return {
        "version": __version__,
        "release_date": __release_date__,
        "build": _build_info,
        "uptime_s": round(time.time() - _start_time, 1),
        "mqtt": {
            "connected": _mqtt_pub.connected if _mqtt_pub else None,
        },
        "autodarts": {
            "connected": _cloud_client.connected if _cloud_client else None,
            "match_active": _cloud_client._match_active if _cloud_client else None,
            **(_cloud_client.match_status() if _cloud_client else {}),
        },
        "stats_db": {
            "enabled": _stats_db is not None,
        },
    }


@app.get("/api/board-address")
async def get_board_address():
    """Local Autodarts board manager URL, for a jump-off link in the UI.

    An explicit `[direct] board_manager_url` override always wins (e.g. a
    home-lab reverse-proxy domain); otherwise resolved from the Autodarts
    cloud API via the connected client — no DNS/cert needed, works
    unmodified at a clubhouse with neither.
    """
    if _board_manager_url:
        return {"address": _board_manager_url}
    if not _cloud_client:
        return {"address": None}
    address = await asyncio.to_thread(_cloud_client._get_board_address)
    return {"address": address}


# ── REST: board / match control ───────────────────────────────────────────────

def _run_in_thread(fn):
    threading.Thread(target=fn, daemon=True).start()


_CONTROLS = {
    # action: (what the log says, method of the cloud client, board manager call when board_manager_url is set)
    "undo": ("Undo", "undo_throw", None),
    "next_player": ("Next player", "next_player", None),
    "next_game": ("Next game", "next_game", None),
    "reset_board": ("Reset board", "reset_board", ("POST", "/api/reset", "reset")),
    "start_board": ("Start board", "start_board", ("PUT", "/api/start", "start")),
}


def _local_game():
    """The handlers (undo, next turn, cancel) of the game in play that Breakfast runs itself, None when there is none."""
    for ctrl, handlers in ((_x01_ctrl, (x01_undo, x01_next, x01_stop, x01_correct_dart)),
                           (_elim_ctrl, (elim_undo, elim_next, elim_stop, elim_correct_dart)),
                           (_killer_ctrl, (killer_undo, killer_next, killer_stop, killer_correct_dart)),
                           (_tb_ctrl, (tb_undo, tb_next, tb_stop, tb_correct_dart)),
                           (_ft_ctrl, (ft_undo, ft_next, ft_stop, ft_correct_dart)),
                           (_co_ctrl, (co_undo, co_next, co_stop, co_correct_dart)),
                           (_bb_ctrl, (bb_undo, bb_next, bb_stop, bb_correct_dart)),
                           (_wu_ctrl, (wu_undo, wu_next, wu_stop, wu_correct_dart))):
        game = ctrl.game if ctrl else None
        if game and getattr(game, "state", None) == "playing":
            return handlers
    return None


_LOCAL_CONTROLS = {"undo": 0, "next_player": 1, "cancel_game": 2}


def _run_local(handler, what):
    def run():
        result = asyncio.run(handler())
        if isinstance(result, dict) and result.get("error"):
            log.warning("%s: %s", what, result["error"])
    return run


def _toggle_fun_mode() -> dict:
    """Switch the fun mode of the settings (`[caller] fun`) on or off, as the Settings page does."""
    if not _config_path:
        return {"error": "config path not available"}
    new = cfg_mod.load(_config_path).get("caller", {}).get("fun") is not True
    cfg_mod.write(_config_path, {"caller": {"fun": new}})
    if _scene_engine:
        _scene_engine.fun = new
    if _streamdeck:
        _streamdeck.on_flags_change()
    log.info("Fun mode %s", "on" if new else "off")
    return {"ok": True, "fun": new}


_DART_FIELD = re.compile(r"0|25|50|[SDT](?:[1-9]|1\d|20)")


def _correct_dart(action: str) -> dict:
    """`correct_dart:<1-3>:<field>`: set a dart of the turn in play to a field, at the center of the field, as the
    correction of the TV view does for a dart set without a position."""
    parts = action.split(":")
    if len(parts) != 3 or parts[1] not in ("1", "2", "3") or not _DART_FIELD.fullmatch(parts[2]):
        return {"error": "bad dart correction"}
    handlers = _local_game()
    if not handlers:
        return {"error": "no game in play"}
    _run_in_thread(_run_local_with(handlers[3], CorrectDartBody(dart=int(parts[1]), field=parts[2]), action))
    return {"ok": True}


def _detection_note(what: str) -> dict:
    """`bouncer` or `mark` for the own dart detection: a dart that bounced off takes its place in the turn as a miss, a mark says that
    something was off at this moment."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = _detection_call("POST", f"/api/{what}")
    if code == 409:
        return {"error": "the turn is full"}
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


def _play_library_sound(name: str) -> dict:
    """Play a sound of the library (the files of Scenes → Sounds) on the connected audio pages."""
    if not _audio_engine or name not in scene_sounds.files(_audio_engine):
        return {"error": "not a sound of the library"}
    _audio_engine.play_file(name)
    return {"ok": True}


RANDOM_SOUND_SECONDS = 5


def _play_random_sound() -> dict:
    """Play one sound of the library shorter than RANDOM_SOUND_SECONDS beside everything else: on the ambient channel, so
    the voice calls neither wait for it nor are cut off by it."""
    if not _audio_engine:
        return {"error": "no audio engine"}
    short = scene_sounds.short_files(_audio_engine, RANDOM_SOUND_SECONDS)
    if not short:
        return {"error": "no sound shorter than %d seconds in the library" % RANDOM_SOUND_SECONDS}
    _audio_engine.play_file(random.choice(short), channel="ambient")
    return {"ok": True}


def _action_routes() -> list:
    """The routes of Breakfast that change something, for the picker of the custom actions of a Stream Deck key."""
    found = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/") or "{" in path or path.startswith("/api/streamdeck"):
            continue
        for method in getattr(route, "methods", None) or ():
            if method in ("POST", "PUT", "PATCH", "DELETE"):
                found.add((path, method))
    return [{"path": p, "method": m} for p, m in sorted(found)]


def _run_local_with(handler, body, what):
    def run():
        result = asyncio.run(handler(body))
        if isinstance(result, dict) and result.get("error"):
            log.warning("%s: %s", what, result["error"])
    return run


def run_control(action: str) -> dict:
    """Run a board control by name: the routes below and the Stream Deck keys both come here. A game that Breakfast
    runs itself takes undo, next player and cancel; otherwise they go to the board's match."""
    if action == "reset_board" and _detection_port:        # the own detection is the board: a reset means a new empty-board picture
        code, _, _ = _detection_call("POST", "/api/reset")
        return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}
    if action == "fun_mode":
        return _toggle_fun_mode()
    if action.startswith("correct_dart:"):
        return _correct_dart(action)
    if action in ("detect_bouncer", "detect_mark"):
        return _detection_note(action[len("detect_"):])
    if action == "random_sound":
        return _play_random_sound()
    if action.startswith("sound:"):
        return _play_library_sound(action[len("sound:"):])
    if action in _LOCAL_CONTROLS:
        handlers = _local_game()
        if handlers:
            _run_in_thread(_run_local(handlers[_LOCAL_CONTROLS[action]], action))
            return {"ok": True}
    if action not in _CONTROLS:
        return {"error": "no game in play"}
    what, method, direct = _CONTROLS[action]
    log.debug("%s requested", what)
    if direct and _board_manager_url:
        _run_in_thread(_board_manager_call(*direct))
        return {"ok": True}
    if not _cloud_client:
        return {"error": "cloud control not available"}
    _run_in_thread(getattr(_cloud_client, method))
    return {"ok": True}


def _board_manager_call(method: str, path: str, what: str):
    """Send one command straight to the board manager at the configured `[direct] board_manager_url`."""
    def run():
        try:
            requests.request(method, f"{_board_manager_url.rstrip('/')}{path}", timeout=5)
            log.info("Board %s sent", what)
        except Exception as e:
            log.error("Board %s failed: %s", what, e)
    return run


@app.post("/api/control/undo")
async def control_undo():
    return run_control("undo")


@app.post("/api/control/next-player")
async def control_next_player():
    return run_control("next_player")


@app.post("/api/control/next-game")
async def control_next_game():
    return run_control("next_game")


def _detection_call(method, path, timeout=10, data=None):
    """Ask the worker of the own dart detection (its diagnostics server on this machine). Returns (status, body, content type)."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(f"http://127.0.0.1:{_detection_port}{path}", method=method,
                                 data=(data if data is not None else b"") if method == "POST" else None,
                                 headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), r.headers.get("Content-Type", "application/octet-stream")
    except urllib.error.HTTPError as e:                    # an answer with a status (the worker refused): pass it on
        return e.code, e.read(), e.headers.get("Content-Type", "application/json")
    except Exception as e:
        log.warning("detection worker not reachable: %s", e)
        return 503, b"", "text/plain"


@app.get("/api/detection/status")
async def detection_status():
    """What the worker of the own dart detection reports: cameras, board state, the last events, notes. {enabled: false} without it."""
    if not _detection_port:
        return {"enabled": False}
    code, body, _ = await asyncio.to_thread(_detection_call, "GET", "/status.json")
    if code != 200:
        why = ((_game_state.detection if _game_state else None) or {}).get("status")       # `no_model`: the worker waits for a board model
        return {"enabled": True, "reachable": False, **({"status": why} if why else {})}
    return {"enabled": True, "reachable": True, **json.loads(body)}


@app.get("/diagnostics", include_in_schema=False)
async def detection_diagnostics_root():
    return RedirectResponse("/diagnostics/")


@app.api_route("/diagnostics/{path:path}", methods=["GET", "POST"], include_in_schema=False)
async def detection_diagnostics(path: str, request: Request):
    """The diagnostics page of the dart detection worker (or its setup page), passed through so it opens from every device."""
    if not _detection_port:
        return Response(status_code=404)
    target = "/" + path + (f"?{request.url.query}" if request.url.query else "")
    data = await request.body() if request.method == "POST" else None
    code, body, ctype = await asyncio.to_thread(_detection_call, request.method, target, 30, data)
    return Response(content=body, status_code=code, media_type=ctype, headers={"Cache-Control": "no-store"})


@app.get("/api/detection/frame/{cam}")
async def detection_frame(cam: int, raw: bool = False):
    """The latest picture of a camera with the board model drawn in (raw: without)."""
    if not _detection_port:
        return Response(status_code=404)
    code, body, ctype = await asyncio.to_thread(_detection_call, "GET", f"/frame/{cam}.jpg" + ("?raw=1" if raw else ""))
    return Response(content=body, status_code=code, media_type=ctype, headers={"Cache-Control": "no-store"})


_camera_formats: dict = {}            # USB port -> the picture sizes the camera offers (asked once per port)
_formats_task = None                  # on Windows: the background job that tries the sizes of the cameras, one after the other


async def _ask_formats(ports):
    for port in ports:
        if _camera_formats.get(port) is None:            # None: the camera could not be asked (held by another program), ask again
            _camera_formats[port] = await asyncio.to_thread(camera_devices.formats, camera_devices.path_of(port))


@app.get("/api/detection/cameras")
async def detection_cameras():
    """The three cameras of the board by USB port (`[cameras] ports`, empty slots without it) with the picture size of each, the cameras
    that are plugged in now and the sizes each of them offers (MJPG at 30 pictures per second), and whether the darts are looked for in
    the whole picture, and whether Breakfast runs on Windows (no installer there). Works without the detection running: it reads the config and the folder the udev rule fills (on Windows
    the USB ports Windows reports; trying the sizes there needs the camera free and takes seconds per camera, once)."""
    cams = (cfg_mod.load(_config_path).get("cameras", {}) if _config_path else {})
    ports = cams.get("ports") if camera_devices.valid_ports(cams.get("ports")) else [None, None, None]
    sizes = [camera_devices.size_key(s) for s in camera_devices.sizes(cams)]
    plugged = await asyncio.to_thread(camera_devices.found)
    if not camera_devices.WINDOWS:
        await _ask_formats(plugged)                       # a few ioctls
    elif any(_camera_formats.get(p) is None for p in plugged):
        global _formats_task                              # seconds per camera: the list answers at once, the sizes follow
        if _formats_task is None or _formats_task.done():
            _formats_task = asyncio.create_task(_ask_formats(plugged))
    return {"slots": [{"index": i, "port": p, "found": p in plugged, "resolution": sizes[i]} for i, p in enumerate(ports)],
            "found": plugged, "formats": {p: _camera_formats.get(p) or [] for p in plugged}, "detect_full": camera_devices.detect_full(cams),
            "windows": camera_devices.WINDOWS}


@app.get("/api/detection/cameras/frame/{port}")
async def detection_camera_frame(port: str):
    """A picture of the camera on a USB port (for choosing the cameras): the running detection's picture when it has the camera,
    else one taken from the device."""
    if not camera_devices.PORT_RE.match(port) or port not in await asyncio.to_thread(camera_devices.found):
        return Response(status_code=404)
    ports = (cfg_mod.load(_config_path).get("cameras", {}).get("ports") if _config_path else None)
    if _detection_port and camera_devices.valid_ports(ports) and port in ports:
        code, body, ctype = await asyncio.to_thread(_detection_call, "GET", f"/frame/{ports.index(port)}.jpg?raw=1")
        if code == 200:
            return Response(content=body, media_type=ctype, headers={"Cache-Control": "no-store"})
    jpg = await asyncio.to_thread(camera_devices.snapshot, camera_devices.path_of(port))
    return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"}) if jpg else Response(status_code=503)


@app.post("/api/detection/reset")
async def detection_reset():
    """The next still picture is taken as the empty board (the dart count starts again at 0)."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/reset")
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


@app.get("/api/detection/labels")
async def detection_labels():
    """The numbers of the corrections and confirmations the player gave to the own dart detection."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, body, _ = await asyncio.to_thread(_detection_call, "GET", "/api/labels")
    return json.loads(body) if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/labels/reset")
async def detection_labels_reset():
    """Start the counter of the corrections since reset again; the closed period goes into the history of the worker."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, body, _ = await asyncio.to_thread(_detection_call, "POST", "/api/labels/reset")
    return json.loads(body) if code == 200 else {"error": "dart detection not reachable"}


@app.get("/api/detection/settings")
async def detection_settings():
    """The settings of the own dart detection that can be changed while it runs, with their values and ranges."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, body, _ = await asyncio.to_thread(_detection_call, "GET", "/api/settings")
    return {"settings": json.loads(body)} if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/settings")
async def detection_settings_set(request: Request):
    """Change some of them: a JSON object {name: value}. Answers which were applied and which refused (with the reason)."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, body, _ = await asyncio.to_thread(_detection_call, "POST", "/api/settings", 10, await request.body())
    return json.loads(body) if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/settings/reset")
async def detection_settings_reset():
    """Back to the values of config.toml."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, body, _ = await asyncio.to_thread(_detection_call, "POST", "/api/settings/reset")
    return {"settings": json.loads(body)} if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/drift/accept")
async def detection_drift_accept():
    """Take the empty board as it is now as the reference picture of the drift check."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/drift/accept")
    if code == 409:
        return {"error": "The board is not empty."}
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


async def _calibrate_body(request):
    """The camera of an auto calibrate of one camera ({"cam": 2}), passed on as it is; an empty body means every camera."""
    body = await request.body()
    try:
        cam = json.loads(body or b"{}").get("cam")
    except (ValueError, AttributeError):
        cam = None
    return json.dumps({"cam": int(cam)} if isinstance(cam, int) else {}).encode()


@app.post("/api/detection/calibrate")
async def detection_calibrate(request: Request):
    """Auto calibrate and use the result at once: the board is looked for anew in every camera's picture (it must be empty), or with
    {"cam": 2} in that camera's picture only (the others stay as they are). A camera whose model from before does not tell where the
    20 is waits for a click on the 20 (`/api/detection/calibrate/click`)."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/calibrate", 10, await _calibrate_body(request))
    if code == 409:
        return {"error": "Auto calibrate cannot start now: another calibration is running or darts are on the board."}
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/drift/dismiss")
async def detection_drift_dismiss():
    """OK in the camera moved pop-up of the TV screen: it comes back only when another camera moves or an offset grows."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/drift/dismiss")
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/calibrate/click")
async def detection_calibrate_click(request: Request):
    """Auto calibrate waits for it: the player clicked on the 20 in a camera's picture, {"cam": 0, "x": 410, "y": 120} in picture pixels."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/calibrate/click", 10, await request.body())
    if code == 409:
        return {"error": "Auto calibrate is not waiting for this camera."}
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/calibrate/cancel")
async def detection_calibrate_cancel():
    """Stop an auto calibrate that waits for a click on the 20; nothing changes."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/calibrate/cancel")
    return {"ok": True} if code in (200, 409) else {"error": "dart detection not reachable"}


@app.post("/api/detection/setup/search")
async def detection_setup_search():
    """First setup, step 1: look for the board in the picture of every camera (the board must be empty)."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/setup/search")
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/setup/click")
async def detection_setup_click(request: Request):
    """First setup, step 2: the player clicked on the 20 in a camera's picture: {"cam": 0, "x": 410, "y": 120} in picture pixels."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/setup/click", 10, await request.body())
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/setup/fit")
async def detection_setup_fit():
    """First setup, step 3: fit the board model on the pictures and use it."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/setup/fit")
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


@app.get("/api/detection/model")
async def detection_model():
    """The board model as reference points for the page of the manual adjustment (pixels per camera, the radii)."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, body, _ = await asyncio.to_thread(_detection_call, "GET", "/api/model")
    return json.loads(body) if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/model/move")
async def detection_model_move(request: Request):
    """Move one of the 17 points of a camera: {"cam": 0, "id": "162@99", "xy": [x, y]}. The model is fitted again and returned."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, body, _ = await asyncio.to_thread(_detection_call, "POST", "/api/model/move", 30, await request.body())
    return json.loads(body) if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/model/discard")
async def detection_model_discard():
    """Put all points back where the model in use has them."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, body, _ = await asyncio.to_thread(_detection_call, "POST", "/api/model/discard", 30)
    return json.loads(body) if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/model/auto")
async def detection_model_auto(request: Request):
    """Fit the model on the empty board automatically and move the points of the adjustment page to the result (nothing is saved).
    With {"cam": 2} only that camera is looked for and only its points move."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/model/auto", 10, await _calibrate_body(request))
    if code == 409:
        return {"error": "Auto calibrate cannot start now: another calibration is running or darts are on the board."}
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/model/save")
async def detection_model_save():
    """Fit the model to the points and use it (the previous one is kept)."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/model/save", 60)
    return {"ok": True} if code == 200 else {"error": "dart detection not reachable"}


@app.post("/api/detection/model/revert")
async def detection_model_revert():
    """Take the board model back that was in use before the last save."""
    if not _detection_port:
        return {"error": "dart detection is off"}
    code, _, _ = await asyncio.to_thread(_detection_call, "POST", "/api/model/revert")
    return {"ok": True} if code == 200 else {"error": "There is no previous calibration."}


@app.post("/api/detection/bouncer")
async def detection_bouncer():
    """A dart bounced off the board: it takes its place in the turn as a miss, and a label says when it happened."""
    return await asyncio.to_thread(_detection_note, "bouncer")


@app.post("/api/detection/mark")
async def detection_mark():
    """Something was off at this moment (a block, an arm in the picture, a strange count): a label with the time."""
    return await asyncio.to_thread(_detection_note, "mark")


@app.post("/api/control/reset-board")
async def control_reset_board():
    return run_control("reset_board")


@app.post("/api/control/start-board")
async def control_start_board():
    return run_control("start_board")


@app.post("/api/control/force-clear-match")
async def control_force_clear_match():
    """Manually unblock Elimination/freeplay when a match on the Autodarts
    side was abandoned (no finish/delete event ever arrives)."""
    log.info("Force-clear-match requested via UI")
    if not _cloud_client:
        return {"error": "cloud control not available"}
    _run_in_thread(_cloud_client.force_clear_match)
    return {"ok": True}


@app.post("/api/resume/{key}")
async def resume_match(key: str):
    """Play on a match that was in play before the restart."""
    if not _resume_offers:
        return {"error": "nothing to resume"}
    error = _resume_offers.resume(key)
    return {"error": error} if error else {"ok": True}


@app.post("/api/resume/{key}/discard")
async def discard_resume(key: str):
    if not (_resume_offers and _resume_offers.discard(key)):
        return {"error": "nothing to discard"}
    return {"ok": True}


@app.post("/api/control/restart")
async def control_restart():
    """Deliberately exit the whole process — everything else
    (MQTT, board WS, web server) runs as daemon threads off this one, so
    killing it is enough. Relies on the surrounding supervisor
    (docker-compose's `restart: unless-stopped`, systemd, etc.) to bring
    it back up; a bare `python main.py` run with no supervisor just stops.
    Delayed so this response reaches the browser before the process dies."""
    log.info("Restart requested via UI")
    threading.Timer(0.5, _end_now).start()
    return {"ok": True}


def _end_now():
    from breakfast import source_direct
    source_direct.stop_detection()
    os._exit(0)


class CorrectThrowBody(BaseModel):
    dart: int   # 1, 2, or 3
    field: str  # e.g. "T20", "D16", "25", "0"
    x: float | None = None   # where on the board the dart was pressed (unit = outer edge of the double ring, y up)
    y: float | None = None

    @property
    def point(self):
        return {"x": self.x, "y": self.y} if self.x is not None and self.y is not None else None


@app.post("/api/control/correct-throw")
async def control_correct_throw(body: CorrectThrowBody):
    log.debug("Correct-throw requested: dart=%s field=%s", body.dart, body.field)
    if not _cloud_client:
        return {"error": "cloud control not available"}
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    _run_in_thread(lambda: _cloud_client.correct_throw(body.dart, body.field, body.point))
    _move_board_dart(body.dart - 1, body.field, body.point)
    return {"ok": True}


# ── REST: elimination ─────────────────────────────────────────────────────────

def _x01_guard():
    """An X01 match played in Breakfast blocks the other games while it runs; a finished one is closed
    (it would still hold the board stream). Returns an error to send back, else None."""
    if _tournament_ctrl and _tournament_ctrl.running:
        return {"error": "a tournament is running, abort it first"}
    if not _x01_ctrl or not _x01_ctrl.game:
        return None
    if _x01_ctrl.active:
        return {"error": "an X01 match is running, cancel it first"}
    _x01_ctrl.stop()
    return None


# Player names are stored in lower case (see names.py): every body that carries one normalises it.
PlayerName = Annotated[str, AfterValidator(names_mod.normalize)]


class StartBody(BaseModel):
    players: list[PlayerName]
    lives: int = 3
    bots: dict[PlayerName, int] = {}   # name -> stage 1 to 5 of the players the computer plays, see bot.X01_LEVELS


def _check_bots(players, bots, levels=None):
    """The bots of a game start as {name: level}, or an error text. A bot is one of the players,
    has a level that exists (on the scale *levels*, `bot.LEVELS` unless the game has its own), is not a
    known player and does not play alone (except in dev mode, to watch bots play each other)."""
    from breakfast.bot import LEVELS
    levels = levels or LEVELS
    bots = {k.strip(): v for k, v in bots.items() if k.strip()}
    if not bots:
        return {}, None
    if any(name not in players for name in bots):
        return None, "a bot has to be one of the players"
    if any(level not in levels for level in bots.values()):
        return None, "unknown bot level"
    known = {n.lower() for n in kp.load(_stats_db)}
    if any(name.lower() in known for name in bots):
        return None, "a bot cannot have the name of a player"
    if len(bots) >= len(players) and not _dev_enabled():
        return None, "at least one player has to be human"
    return bots, None


class CorrectBody(BaseModel):
    total: int


class CorrectDartBody(BaseModel):
    dart: int   # 1, 2, or 3
    field: str  # e.g. "T20", "D16", "25", "50", "0"
    x: float | None = None   # where on the board the dart was tapped (unit = outer edge of the double ring, y up)
    y: float | None = None

    @property
    def point(self):
        return {"x": self.x, "y": self.y} if self.x is not None and self.y is not None else None


@app.post("/api/elimination/start")
async def elim_start(body: StartBody):
    # elimination.py's own EliminationGame logs the "Game started" INFO
    # milestone once it actually starts — this is just the REST-layer
    # entry, not a duplicate of that.
    log.debug("Elimination start requested: players=%s lives=%s", body.players, body.lives)
    if not _elim_ctrl:
        return {"error": "no elimination controller"}
    if _online and _online.active:
        return {"error": "an online match is open, leave it first"}
    if (error := _x01_guard()):
        return error
    if _tb_ctrl and _tb_ctrl.active:
        return {"error": "a Target Battle is running, cancel it first"}
    if _killer_ctrl and _killer_ctrl.active:
        return {"error": "a Killer game is running, cancel it first"}
    if _ft_ctrl and _ft_ctrl.active:
        return {"error": "a Field Training run is open, cancel it first"}
    if _bb_ctrl and _bb_ctrl.active:
        return {"error": "a Black Belt run is open, cancel it first"}
    if _wu_ctrl and _wu_ctrl.active:
        return {"error": "a Warm-up run is open, cancel it first"}
    if _co_ctrl and _co_ctrl.active:
        return {"error": "a Checkout Training run is open, cancel it first"}
    players = [p.strip() for p in body.players if p.strip()]
    if len(players) < 2:
        return {"error": "need at least 2 players"}
    bots, error = _check_bots(players, body.bots, X01_LEVELS)
    if error:
        return {"error": error}
    _elim_ctrl.start(players, max(1, body.lives), bots=bots)
    return {"ok": True}


@app.post("/api/elimination/stop")
async def elim_stop():
    log.debug("Elimination stop requested")
    if _online and _online.active:
        await asyncio.to_thread(_online.leave)
    if _elim_ctrl:
        _elim_ctrl.stop()
    return {"ok": True}


@app.post("/api/elimination/correct")
async def elim_correct(body: CorrectBody):
    log.debug("Elimination correct requested: total=%s", body.total)
    if _elim_ctrl and _elim_ctrl.game:
        _elim_ctrl._correct(lambda game: game.correct_turn(body.total))
    return {"ok": True}


@app.post("/api/elimination/undo")
async def elim_undo():
    log.debug("Elimination undo requested")
    if not (_elim_ctrl and _elim_ctrl.game):
        return {"error": "no active or finished game"}
    if _elim_ctrl.game.online:
        try:
            await asyncio.to_thread(_online.undo)
        except online_mod.RelayError as e:
            return {"error": str(e)}
        return {"ok": True}
    if not _elim_ctrl.undo():
        return {"error": "nothing to undo"}
    return {"ok": True}


@app.post("/api/elimination/next")
async def elim_next():
    """End the turn by hand, like pulling the darts from the board."""
    if not (_elim_ctrl and _elim_ctrl.game):
        return {"error": "no active game"}
    if not _elim_ctrl.next_turn():
        return {"error": "no turn to end"}
    return {"ok": True}


@app.post("/api/elimination/continue-bot")
async def elim_continue_bot():
    """Let the bot that is held after an undo or a correction play on."""
    if not (_elim_ctrl and _elim_ctrl.release_bots()):
        return {"error": "no bot is paused"}
    return {"ok": True}


@app.post("/api/elimination/correct-dart")
async def elim_correct_dart(body: CorrectDartBody):
    log.debug("Elimination correct-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    old = _turn_throw(_elim_ctrl, body.dart - 1)
    if _elim_ctrl and _elim_ctrl.game:
        _elim_ctrl._correct(lambda game: game.correct_current_dart(body.dart - 1, body.field, body.point))
    _move_board_dart(_board_index(_elim_ctrl, body.dart - 1), body.field, body.point)
    _label_correction(old, body.field, body.point)
    return {"ok": True}


@app.post("/api/elimination/correct-last-dart")
async def elim_correct_last_dart(body: CorrectDartBody):
    """Correct a dart of the last finished turn, also after it ended the match."""
    log.debug("Elimination correct-last-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    if not (_elim_ctrl and _elim_ctrl.game):
        return {"error": "no active or finished game"}
    if _elim_ctrl.game.online:
        return {"error": "correcting a finished turn is not available in an online match yet"}
    old = _last_turn_throw(_elim_ctrl, body.dart - 1)
    if not _elim_ctrl._correct(lambda game: game.correct_last_dart(body.dart - 1, body.field, body.point)):
        return {"error": "no turn to correct"}
    _label_correction(old, body.field, body.point)
    _move_board_dart(body.dart - 1, body.field, body.point)
    return {"ok": True}


# ── REST: target battle ───────────────────────────────────────────────────────

class TargetBattleStartBody(BaseModel):
    players: list[PlayerName]
    rounds: int = 10
    targets: list[int] | None = None     # one target per round, None for a random one each round
    scoring: str = "standard"            # standard, singles, doubles or triples
    tiebreak: bool = False


@app.post("/api/target-battle/start")
async def tb_start(body: TargetBattleStartBody):
    log.debug("Target Battle start requested: players=%s rounds=%s scoring=%s",
              body.players, body.rounds, body.scoring)
    if not _tb_ctrl:
        return {"error": "no target battle controller"}
    if _online and _online.active:
        return {"error": "an online match is open, leave it first"}
    if (error := _x01_guard()):
        return error
    if _elim_ctrl and _elim_ctrl.active:
        return {"error": "an Elimination game is running, cancel it first"}
    if _killer_ctrl and _killer_ctrl.active:
        return {"error": "a Killer game is running, cancel it first"}
    if _ft_ctrl and _ft_ctrl.active:
        return {"error": "a Field Training run is open, cancel it first"}
    if _bb_ctrl and _bb_ctrl.active:
        return {"error": "a Black Belt run is open, cancel it first"}
    if _wu_ctrl and _wu_ctrl.active:
        return {"error": "a Warm-up run is open, cancel it first"}
    if _co_ctrl and _co_ctrl.active:
        return {"error": "a Checkout Training run is open, cancel it first"}
    players = [p.strip() for p in body.players if p.strip()]
    try:
        _tb_ctrl.start(players, rounds=body.rounds, targets=body.targets,
                       scoring=body.scoring, tiebreak=body.tiebreak)
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/target-battle/stop")
async def tb_stop():
    log.debug("Target Battle stop requested")
    if _tb_ctrl:
        _tb_ctrl.stop()
    return {"ok": True}


@app.post("/api/target-battle/correct")
async def tb_correct(body: CorrectBody):
    log.debug("Target Battle correct requested: total=%s", body.total)
    if _tb_ctrl and _tb_ctrl.game:
        _tb_ctrl.game.correct_turn(body.total)
    return {"ok": True}


@app.post("/api/target-battle/undo")
async def tb_undo():
    log.debug("Target Battle undo requested")
    if not (_tb_ctrl and _tb_ctrl.game):
        return {"error": "no active or finished game"}
    if not _tb_ctrl.game.undo():
        return {"error": "nothing to undo"}
    return {"ok": True}


@app.post("/api/target-battle/next")
async def tb_next():
    """End the turn by hand, like pulling the darts from the board."""
    if not (_tb_ctrl and _tb_ctrl.game):
        return {"error": "no active game"}
    if not _tb_ctrl.next_turn():
        return {"error": "no turn to end"}
    return {"ok": True}


@app.post("/api/target-battle/correct-dart")
async def tb_correct_dart(body: CorrectDartBody):
    log.debug("Target Battle correct-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    old = _turn_throw(_tb_ctrl, body.dart - 1)
    if _tb_ctrl and _tb_ctrl.game:
        _tb_ctrl.game.correct_current_dart(body.dart - 1, body.field, body.point)
    _move_board_dart(_board_index(_tb_ctrl, body.dart - 1), body.field, body.point)
    _label_correction(old, body.field, body.point)
    return {"ok": True}


# ── REST: killer ──────────────────────────────────────────────────────────────

class KillerStartBody(BaseModel):
    players: list[PlayerName]
    own_goal: bool = False     # a valid hit on the own number costs an active killer a life
    singles: bool = False      # singles take lives too, not only doubles
    bull_off: bool = True      # the closest dart at the bull starts
    throw_numbers: bool = True # everybody throws a dart for their number, else they are drawn
    killer_by: Literal["double", "two_singles", "three_singles"] = "double"  # besides the double: singles on the own number
    triple_swap: bool = False  # a triple on another player's number swaps their killer status
    triple_life: bool = False  # a triple on another player's number gives them a life
    bots: dict[PlayerName, int] = {}  # name -> stage 1 to 5 of the players the computer plays, see bot.X01_LEVELS


@app.post("/api/killer/start")
async def killer_start(body: KillerStartBody):
    log.debug("Killer start requested: players=%s own_goal=%s singles=%s",
              body.players, body.own_goal, body.singles)
    if not _killer_ctrl:
        return {"error": "no killer controller"}
    if _online and _online.active:
        return {"error": "an online match is open, leave it first"}
    if (error := _x01_guard()):
        return error
    if _elim_ctrl and _elim_ctrl.active:
        return {"error": "an Elimination game is running, cancel it first"}
    if _tb_ctrl and _tb_ctrl.active:
        return {"error": "a Target Battle is running, cancel it first"}
    if _ft_ctrl and _ft_ctrl.active:
        return {"error": "a Field Training run is open, cancel it first"}
    if _bb_ctrl and _bb_ctrl.active:
        return {"error": "a Black Belt run is open, cancel it first"}
    if _wu_ctrl and _wu_ctrl.active:
        return {"error": "a Warm-up run is open, cancel it first"}
    if _co_ctrl and _co_ctrl.active:
        return {"error": "a Checkout Training run is open, cancel it first"}
    players = [p.strip() for p in body.players if p.strip()]
    bots, error = _check_bots(players, body.bots, X01_LEVELS)
    if error:
        return {"error": error}
    try:
        _killer_ctrl.start(players, own_goal=body.own_goal, singles=body.singles,
                           bull_off=body.bull_off, throw_numbers=body.throw_numbers, bots=bots,
                           killer_by=body.killer_by, triple_swap=body.triple_swap, triple_life=body.triple_life)
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/killer/stop")
async def killer_stop():
    log.debug("Killer stop requested")
    if _killer_ctrl:
        _killer_ctrl.stop()
    return {"ok": True}


@app.post("/api/killer/undo")
async def killer_undo():
    log.debug("Killer undo requested")
    if not (_killer_ctrl and _killer_ctrl.game):
        return {"error": "no active or finished game"}
    if not _killer_ctrl.undo():
        return {"error": "nothing to undo"}
    return {"ok": True}


@app.post("/api/killer/next")
async def killer_next():
    """End the turn by hand, like pulling the darts from the board."""
    if not (_killer_ctrl and _killer_ctrl.game):
        return {"error": "no active game"}
    if not _killer_ctrl.next_turn():
        return {"error": "no turn to end"}
    return {"ok": True}


@app.post("/api/killer/continue-bot")
async def killer_continue_bot():
    """Let the bot that is held after an undo or a correction play on."""
    if not (_killer_ctrl and _killer_ctrl.release_bots()):
        return {"error": "no bot is paused"}
    return {"ok": True}


@app.post("/api/killer/correct-dart")
async def killer_correct_dart(body: CorrectDartBody):
    """Correct a dart of the turn in progress."""
    log.debug("Killer correct-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    old = _turn_throw(_killer_ctrl, body.dart - 1)
    if _killer_ctrl and _killer_ctrl.game:
        _killer_ctrl._correct(lambda game: game.correct_current_dart(body.dart - 1, body.field, body.point))
    _move_board_dart(_board_index(_killer_ctrl, body.dart - 1), body.field, body.point)
    _label_correction(old, body.field, body.point)
    return {"ok": True}


@app.post("/api/killer/correct-last-dart")
async def killer_correct_last_dart(body: CorrectDartBody):
    """Correct a dart of the last finished turn, also after it ended the game."""
    log.debug("Killer correct-last-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    if not (_killer_ctrl and _killer_ctrl.game):
        return {"error": "no active or finished game"}
    old = _last_turn_throw(_killer_ctrl, body.dart - 1)
    if not _killer_ctrl._correct(lambda game: game.correct_last_dart(body.dart - 1, body.field, body.point)):
        return {"error": "no turn to correct"}
    _label_correction(old, body.field, body.point)
    return {"ok": True}


@app.post("/api/killer/throw-dart")
async def killer_throw_dart(body: CorrectDartBody):
    """Enter a dart by hand before the game, for the player who is up (see KillerGame.throw_before_game)."""
    log.debug("Killer throw-dart requested: field=%s", body.field)
    if not (_killer_ctrl and _killer_ctrl.game):
        return {"error": "no active game"}
    if not _killer_ctrl.game.throw_before_game(body.field, body.point):
        return {"error": "no dart can be set now"}
    return {"ok": True}


# ── REST: X01 played in Breakfast ─────────────────────────────────────────────

class X01StartBody(BaseModel):
    players: list[PlayerName]
    start: int = 501           # the score to count down from
    in_mode: str = "straight"  # straight, double or master: what the first scoring dart has to be
    out_mode: str = "double"   # straight, double or master: what the finishing dart has to be
    legs: int = 1              # legs to win
    bull_off: bool = True      # the closest dart at the bull throws first, else the order is drawn
    max_rounds: int | None = None   # after this many rounds without a checkout a bull-off decides the leg; None is no limit
    bots: dict[PlayerName, int] = {}   # name -> stage 1 to 5 of the players the computer plays, see bot.X01_LEVELS
    keep_order: bool = False   # without a bull-off the order is the given one instead of a drawn one (a rematch)


@app.post("/api/x01/start")
async def x01_start(body: X01StartBody):
    log.debug("X01 start requested: players=%s start=%s in=%s out=%s legs=%s",
              body.players, body.start, body.in_mode, body.out_mode, body.legs)
    if not _x01_ctrl:
        return {"error": "no X01 controller"}
    if _tournament_ctrl and _tournament_ctrl.running:
        return {"error": "a tournament is running, abort it first"}
    if _online and _online.active:
        return {"error": "an online match is open, leave it first"}
    for ctrl, message in ((_elim_ctrl, "an Elimination game is running, cancel it first"),
                          (_tb_ctrl, "a Target Battle is running, cancel it first"),
                          (_killer_ctrl, "a Killer game is running, cancel it first"),
                          (_ft_ctrl, "a Field Training run is open, cancel it first"),
                          (_bb_ctrl, "a Black Belt run is open, cancel it first"),
                          (_wu_ctrl, "a Warm-up run is open, cancel it first"),
                          (_co_ctrl, "a Checkout Training run is open, cancel it first")):
        if ctrl and ctrl.active:
            return {"error": message}
    players = [p.strip() for p in body.players if p.strip()]
    bots, error = _check_bots(players, body.bots, X01_LEVELS)
    if error:
        return {"error": error}
    try:
        _x01_ctrl.start(players, start=body.start, in_mode=body.in_mode, out_mode=body.out_mode,
                        legs=body.legs, bull_off=body.bull_off, max_rounds=body.max_rounds, bots=bots,
                        keep_order=body.keep_order)
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/x01/stop")
async def x01_stop():
    log.debug("X01 stop requested")
    if _tournament_ctrl and _tournament_ctrl.running:
        return {"error": "a tournament is running, abort it first"}
    if _online and _online.active and _x01_ctrl and _x01_ctrl.game and _x01_ctrl.game.online:
        await asyncio.to_thread(_online.leave)
    if _x01_ctrl:
        _x01_ctrl.stop()
    return {"ok": True}


@app.post("/api/x01/undo")
async def x01_undo():
    log.debug("X01 undo requested")
    if not (_x01_ctrl and _x01_ctrl.game):
        return {"error": "no active or finished match"}
    if _x01_ctrl.game.online:
        try:
            await asyncio.to_thread(_online.undo)
        except online_mod.RelayError as e:
            return {"error": str(e)}
        return {"ok": True}
    if not _x01_ctrl.undo():
        return {"error": "nothing to undo"}
    return {"ok": True}


@app.post("/api/x01/next")
async def x01_next():
    """End the turn by hand, like pulling the darts from the board."""
    if not (_x01_ctrl and _x01_ctrl.game):
        return {"error": "no active match"}
    if not _x01_ctrl.next_turn():
        return {"error": "no turn to end"}
    return {"ok": True}


@app.post("/api/x01/continue-bot")
async def x01_continue_bot():
    """Let the bot that is held after an undo or a correction play on."""
    if not (_x01_ctrl and _x01_ctrl.release_bots()):
        return {"error": "no bot is paused"}
    return {"ok": True}


@app.post("/api/x01/correct-dart")
async def x01_correct_dart(body: CorrectDartBody):
    """Correct a dart of the turn in progress."""
    log.debug("X01 correct-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    old = _turn_throw(_x01_ctrl, body.dart - 1)
    if _x01_ctrl and _x01_ctrl.game:
        _x01_ctrl._correct(lambda game: game.correct_current_dart(body.dart - 1, body.field, body.point))
    _move_board_dart(_board_index(_x01_ctrl, body.dart - 1), body.field, body.point)
    _label_correction(old, body.field, body.point)
    return {"ok": True}


@app.post("/api/x01/correct-last-dart")
async def x01_correct_last_dart(body: CorrectDartBody):
    """Correct a dart of the last finished turn, also after it ended the match."""
    log.debug("X01 correct-last-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    if not (_x01_ctrl and _x01_ctrl.game):
        return {"error": "no active or finished match"}
    old = _last_turn_throw(_x01_ctrl, body.dart - 1)
    if not _x01_ctrl._correct(lambda game: game.correct_last_dart(body.dart - 1, body.field, body.point)):
        return {"error": "no turn to correct"}
    _label_correction(old, body.field, body.point)
    return {"ok": True}


# ── REST: X01 tournaments ─────────────────────────────────────────────────────

class TournamentDrawBody(BaseModel):
    players: list[PlayerName]
    groups: int | None = None     # a group stage with this many groups instead of a bracket
    advance: int = 1              # with groups: players per group who move on into the knockout bracket


class TournamentPrizeBody(BaseModel):
    pot: int                   # the prize pot in whole units
    currency: str = "CHF"      # free text, also for prizes that are not money
    split: list[int]           # percent per paying place, 1st first; 1 to 3 places, adds up to 100


class TournamentStartBody(BaseModel):
    seats: list[PlayerName | None] | None = None   # the first round in order, seats 2k and 2k+1 face each other; null is a bye
    start: int = 501
    in_mode: str = "straight"
    out_mode: str = "double"
    legs_by_round: list[int] | None = None     # legs to win per round, first round first; default one leg each
    bull_off: bool = True      # a bull-off decides who throws first in the first leg of a match, else it is drawn
    max_rounds: int | None = None   # after this many rounds without a checkout a bull-off decides the leg; None is no limit
    bots: dict[PlayerName, int] = {}   # name -> stage 1 to 5 of the seats the computer plays, see bot.X01_LEVELS
    auto_next: bool = True     # the next match starts by itself after a result, else only when it is chosen
    prize: TournamentPrizeBody | None = None   # None: no prize money; three places add a third-place match
    groups: list[list[PlayerName]] | None = None   # a group stage instead of seats: the names per group
    advance: int = 1           # with groups: players per group who move on (1 or 2)
    group_legs: int = 1        # with groups: legs to win in a group match
    seeds: list[dict | None] | None = None   # with groups: the bracket seats as {group, place}, null a bye; drawn if absent


class TournamentPickBody(BaseModel):
    round: int | None = None   # a match of the bracket
    group: int | None = None   # or a match of the group stage
    index: int

    def key(self):
        return ("g", self.group, self.index) if self.group is not None else (self.round or 0, self.index)


class TournamentWalkoverBody(TournamentPickBody):
    absent: PlayerName


class TournamentIdBody(BaseModel):
    id: str


def _tournament_blocked():
    """Another game in play keeps a tournament from starting or resuming. Returns an error to send back, else None
    (a finished X01 match that is left over is closed)."""
    if _online and _online.active:
        return {"error": "an online match is open, leave it first"}
    for ctrl, message in ((_elim_ctrl, "an Elimination game is running, cancel it first"),
                          (_tb_ctrl, "a Target Battle is running, cancel it first"),
                          (_killer_ctrl, "a Killer game is running, cancel it first"),
                          (_ft_ctrl, "a Field Training run is open, cancel it first"),
                          (_bb_ctrl, "a Black Belt run is open, cancel it first"),
                          (_wu_ctrl, "a Warm-up run is open, cancel it first"),
                          (_co_ctrl, "a Checkout Training run is open, cancel it first")):
        if ctrl and ctrl.active:
            return {"error": message}
    if _x01_ctrl and _x01_ctrl.game:
        if _x01_ctrl.active:
            return {"error": "an X01 match is running, cancel it first"}
        _x01_ctrl.stop()
    return None


@app.post("/api/tournament/draw")
async def tournament_draw(body: TournamentDrawBody):
    """Random seats for these players, byes included. Nothing is stored: the setup page moves the seats around and
    starts with the final ones."""
    players = [p.strip() for p in body.players if p.strip()]
    try:
        if body.groups:
            if body.advance not in tournament_mod.ADVANCE_CHOICES or body.groups * body.advance < 2:
                return {"error": "at least two players have to move on into the knockout round"}
            return {"groups": tournament_mod.draw_groups(players, body.groups),
                    "seeds": tournament_mod.seed_layout(body.groups, body.advance)}
        return {"seats": tournament_mod.draw(players)}
    except ValueError as e:
        return {"error": str(e)}


@app.post("/api/tournament/start")
async def tournament_start(body: TournamentStartBody):
    log.debug("Tournament start requested: seats=%s start=%s", body.seats, body.start)
    if not _tournament_ctrl:
        return {"error": "no tournament controller"}
    if _tournament_ctrl.running:
        return {"error": "a tournament is already running"}
    blocked = _tournament_blocked()
    if blocked:
        return blocked
    groups = [[n.strip() for n in g] for g in body.groups] if body.groups else None
    seats = [s.strip() if isinstance(s, str) and s.strip() else None for s in body.seats or []]
    if not groups and not seats:
        return {"error": "a tournament needs at least 2 players"}
    names = [n for g in groups for n in g] if groups else [s for s in seats if s]
    bots, error = _check_bots(names, body.bots, X01_LEVELS)
    if error:
        return {"error": error}
    try:
        _tournament_ctrl.start(seats or None, start=body.start, in_mode=body.in_mode, out_mode=body.out_mode,
                               legs_by_round=body.legs_by_round, bull_off=body.bull_off,
                               max_rounds=body.max_rounds, bots=bots, auto_next=body.auto_next,
                               prize=body.prize.model_dump() if body.prize else None, groups=groups,
                               advance=body.advance, group_legs=body.group_legs, seeds=body.seeds)
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/tournament/next")
async def tournament_next(body: TournamentPickBody | None = None):
    """Go on at once: start the next match without waiting (or the pairing given in the body), or finish the
    tournament after the final."""
    pick = body.key() if body else None
    if not (_tournament_ctrl and _tournament_ctrl.next(pick)):
        return {"error": "nothing to go on with"}
    return {"ok": True}


@app.post("/api/tournament/pause")
async def tournament_pause():
    """Pause the tournament between its matches; the board is free for other games until it is resumed."""
    if not (_tournament_ctrl and _tournament_ctrl.pause()):
        return {"error": "the tournament can only be paused between its matches"}
    return {"ok": True}


@app.post("/api/tournament/resume")
async def tournament_resume(body: TournamentIdBody):
    """Play on a paused tournament."""
    if not _tournament_ctrl:
        return {"error": "no tournament controller"}
    if _tournament_ctrl.running:
        return {"error": "a tournament is already running"}
    blocked = _tournament_blocked()
    if blocked:
        return blocked
    try:
        _tournament_ctrl.resume(body.id)
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/tournament/walkover")
async def tournament_walkover(body: TournamentWalkoverBody):
    """The absent player of an open pairing gives a walkover: the other one moves on without a match."""
    if not _tournament_ctrl:
        return {"error": "no tournament controller"}
    try:
        _tournament_ctrl.walkover(body.key(), body.absent.strip())
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/tournament/walkover/undo")
async def tournament_walkover_undo(body: TournamentPickBody):
    """Take a walkover back while the next match of the player who moved on has not started."""
    if not _tournament_ctrl:
        return {"error": "no tournament controller"}
    try:
        _tournament_ctrl.undo_walkover(body.key())
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/tournament/abort")
async def tournament_abort(body: TournamentIdBody | None = None):
    """End the tournament and mark it as aborted; the matches played and their statistics stay. With an id in
    the body it aborts that paused tournament."""
    if not (_tournament_ctrl and _tournament_ctrl.abort(body.id if body else None)):
        return {"error": "no tournament is running"}
    return {"ok": True}


@app.post("/api/tournament/close")
async def tournament_close():
    """Clear a finished tournament from the screens."""
    if not (_tournament_ctrl and _tournament_ctrl.close()):
        return {"error": "no finished tournament"}
    return {"ok": True}


@app.get("/api/tournament/history")
async def tournament_history():
    """The tournaments played so far, newest first: when, how it ended, who won, and with whom."""
    if not _stats_db:
        return []
    return [{"id": t["id"], "created_at": t["created_at"], "ended_at": t["ended_at"], "status": t["status"],
             "winner": t["data"].get("winner"), "players": t["data"]["config"]["players"],
             "config": t["data"]["config"]} for t in _stats_db.list_tournaments()]


@app.get("/api/tournament/{tournament_id}/summary")
async def tournament_summary(tournament_id: str):
    """The summary of a tournament: places, prize money, the figures of every player over the matches played, the
    walkovers and the bracket."""
    row = _stats_db.get_tournament(tournament_id) if _stats_db else None
    if not row:
        raise HTTPException(status_code=404, detail="no such tournament")
    return tournament_mod.summary(row, _stats_db)


# ── REST: field training ──────────────────────────────────────────────────────

class FieldTrainingStartBody(BaseModel):
    player: PlayerName
    field: int                 # 1 to 20, or 25 for the bull
    darts: int | None = None   # None for the standard number: 100 at a number, 50 at the bull


@app.post("/api/field-training/start")
async def ft_start(body: FieldTrainingStartBody):
    log.debug("Field Training start requested: player=%s field=%s darts=%s",
              body.player, body.field, body.darts)
    if not _ft_ctrl:
        return {"error": "no field training controller"}
    if _online and _online.active:
        return {"error": "an online match is open, leave it first"}
    if (error := _x01_guard()):
        return error
    if _elim_ctrl and _elim_ctrl.active:
        return {"error": "an Elimination game is running, cancel it first"}
    if _tb_ctrl and _tb_ctrl.active:
        return {"error": "a Target Battle is running, cancel it first"}
    if _killer_ctrl and _killer_ctrl.active:
        return {"error": "a Killer game is running, cancel it first"}
    if _bb_ctrl and _bb_ctrl.active:
        return {"error": "a Black Belt run is open, cancel it first"}
    if _wu_ctrl and _wu_ctrl.active:
        return {"error": "a Warm-up run is open, cancel it first"}
    if _co_ctrl and _co_ctrl.active:
        return {"error": "a Checkout Training run is open, cancel it first"}
    try:
        _ft_ctrl.start(body.player, body.field, darts=body.darts)
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/field-training/stop")
async def ft_stop():
    log.debug("Field Training stop requested")
    if _ft_ctrl:
        _ft_ctrl.stop()
    return {"ok": True}


@app.post("/api/field-training/finish")
async def ft_finish():
    """End the run early and keep what was thrown as practice; a run without a dart is dropped."""
    log.debug("Field Training finish requested")
    if not _ft_ctrl:
        return {"error": "no field training controller"}
    if not _ft_ctrl.finish_early():
        _ft_ctrl.stop()
    return {"ok": True}


@app.post("/api/field-training/undo")
async def ft_undo():
    log.debug("Field Training undo requested")
    if not (_ft_ctrl and _ft_ctrl.game):
        return {"error": "no active or finished run"}
    if not _ft_ctrl.game.undo():
        return {"error": "nothing to undo"}
    return {"ok": True}


@app.post("/api/field-training/next")
async def ft_next():
    """End the turn by hand, like pulling the darts from the board."""
    if not (_ft_ctrl and _ft_ctrl.game):
        return {"error": "no active game"}
    if not _ft_ctrl.next_turn():
        return {"error": "no turn to end"}
    return {"ok": True}


@app.post("/api/field-training/correct-dart")
async def ft_correct_dart(body: CorrectDartBody):
    log.debug("Field Training correct-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    old = _turn_throw(_ft_ctrl, body.dart - 1)
    if _ft_ctrl and _ft_ctrl.game:
        _ft_ctrl.game.correct_current_dart(body.dart - 1, body.field, body.point)
    _move_board_dart(_board_index(_ft_ctrl, body.dart - 1), body.field, body.point)
    _label_correction(old, body.field, body.point)
    return {"ok": True}


# ── REST: black belt ──────────────────────────────────────────────────────────

class BlackBeltStartBody(BaseModel):
    player: PlayerName
    backwards: bool = False    # D20 down to D1, the bull's eye still last


@app.post("/api/black-belt/start")
async def bb_start(body: BlackBeltStartBody):
    log.debug("Black Belt start requested: player=%s backwards=%s", body.player, body.backwards)
    if not _bb_ctrl:
        return {"error": "no black belt controller"}
    if _online and _online.active:
        return {"error": "an online match is open, leave it first"}
    if (error := _x01_guard()):
        return error
    if _elim_ctrl and _elim_ctrl.active:
        return {"error": "an Elimination game is running, cancel it first"}
    if _tb_ctrl and _tb_ctrl.active:
        return {"error": "a Target Battle is running, cancel it first"}
    if _killer_ctrl and _killer_ctrl.active:
        return {"error": "a Killer game is running, cancel it first"}
    if _ft_ctrl and _ft_ctrl.active:
        return {"error": "a Field Training run is open, cancel it first"}
    if _co_ctrl and _co_ctrl.active:
        return {"error": "a Checkout Training run is open, cancel it first"}
    if _wu_ctrl and _wu_ctrl.active:
        return {"error": "a Warm-up run is open, cancel it first"}
    try:
        _bb_ctrl.start(body.player, backwards=body.backwards)
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/black-belt/stop")
async def bb_stop():
    log.debug("Black Belt stop requested")
    if _bb_ctrl:
        _bb_ctrl.stop()
    return {"ok": True}


@app.post("/api/black-belt/finish")
async def bb_finish():
    """End the run and keep what was thrown; a run without a dart is dropped."""
    log.debug("Black Belt finish requested")
    if not _bb_ctrl:
        return {"error": "no black belt controller"}
    if not _bb_ctrl.finish_early():
        _bb_ctrl.stop()
    return {"ok": True}


@app.post("/api/black-belt/undo")
async def bb_undo():
    log.debug("Black Belt undo requested")
    if not (_bb_ctrl and _bb_ctrl.game):
        return {"error": "no active or finished run"}
    if not _bb_ctrl.game.undo():
        return {"error": "nothing to undo"}
    return {"ok": True}


@app.post("/api/black-belt/next")
async def bb_next():
    """End the turn by hand, like pulling the darts from the board."""
    if not (_bb_ctrl and _bb_ctrl.game):
        return {"error": "no active game"}
    if not _bb_ctrl.next_turn():
        return {"error": "no turn to end"}
    return {"ok": True}


@app.post("/api/black-belt/correct-dart")
async def bb_correct_dart(body: CorrectDartBody):
    log.debug("Black Belt correct-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    old = _turn_throw(_bb_ctrl, body.dart - 1)
    if _bb_ctrl and _bb_ctrl.game:
        _bb_ctrl.game.correct_current_dart(body.dart - 1, body.field, body.point)
    _move_board_dart(_board_index(_bb_ctrl, body.dart - 1), body.field, body.point)
    _label_correction(old, body.field, body.point)
    return {"ok": True}


# ── REST: warm-up ───────────────────────────────────────────────────

class WarmUpStartBody(BaseModel):
    player: PlayerName
    stations: list[str] | None = None    # the kinds of field to go over (big, bull, small, double, eye, triple), none: all


@app.post("/api/warm-up/start")
async def wu_start(body: WarmUpStartBody):
    log.debug("Warm-up start requested: player=%s stations=%s", body.player, body.stations)
    if not _wu_ctrl:
        return {"error": "no warm-up controller"}
    if _online and _online.active:
        return {"error": "an online match is open, leave it first"}
    if (error := _x01_guard()):
        return error
    for ctrl, message in ((_elim_ctrl, "an Elimination game is running, cancel it first"),
                          (_tb_ctrl, "a Target Battle is running, cancel it first"),
                          (_killer_ctrl, "a Killer game is running, cancel it first"),
                          (_ft_ctrl, "a Field Training run is open, cancel it first"),
                          (_bb_ctrl, "a Black Belt run is open, cancel it first"),
                          (_co_ctrl, "a Checkout Training run is open, cancel it first")):
        if ctrl and ctrl.active:
            return {"error": message}
    try:
        _wu_ctrl.start(body.player, body.stations)
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/warm-up/stop")
async def wu_stop():
    log.debug("Warm-up stop requested")
    if _wu_ctrl:
        _wu_ctrl.stop()
    return {"ok": True}


@app.post("/api/warm-up/finish")
async def wu_finish():
    """End the run and keep what was thrown; a run without a dart is dropped."""
    log.debug("Warm-up finish requested")
    if not _wu_ctrl:
        return {"error": "no warm-up controller"}
    if not _wu_ctrl.finish_early():
        _wu_ctrl.stop()
    return {"ok": True}


@app.post("/api/warm-up/undo")
async def wu_undo():
    log.debug("Warm-up undo requested")
    if not (_wu_ctrl and _wu_ctrl.game):
        return {"error": "no active or finished run"}
    if not _wu_ctrl.game.undo():
        return {"error": "nothing to undo"}
    return {"ok": True}


@app.post("/api/warm-up/next")
async def wu_next():
    """End the turn by hand, like pulling the darts from the board."""
    if not (_wu_ctrl and _wu_ctrl.game):
        return {"error": "no active game"}
    if not _wu_ctrl.next_turn():
        return {"error": "no turn to end"}
    return {"ok": True}


@app.post("/api/warm-up/correct-dart")
async def wu_correct_dart(body: CorrectDartBody):
    log.debug("Warm-up correct-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    old = _turn_throw(_wu_ctrl, body.dart - 1)
    if _wu_ctrl and _wu_ctrl.game:
        _wu_ctrl.game.correct_current_dart(body.dart - 1, body.field, body.point)
    _move_board_dart(_board_index(_wu_ctrl, body.dart - 1), body.field, body.point)
    _label_correction(old, body.field, body.point)
    return {"ok": True}


# ── REST: online Elimination ─────────────────────────────────────────────────

class OnlineCreateBody(BaseModel):
    password: str = ""        # empty: only linked locations can join
    site: str | None = None


class OnlineOpenBody(OnlineCreateBody):
    game: str | None = None            # the game the lobby starts with; None: elimination
    lives: int = 3
    rules: dict | None = None


class OnlineJoinBody(OnlineCreateBody):
    code: str
    game: str | None = None   # the game of the page the user joins from: a match of the other game is refused


class OnlineLinkedJoinBody(BaseModel):
    code: str
    site: str | None = None
    game: str | None = None


class OnlineReadyBody(BaseModel):
    ready: bool


class OnlinePlayersBody(BaseModel):
    players: list[PlayerName]


class OnlineRulesBody(BaseModel):
    game: str = "elimination"          # elimination or x01
    lives: int = 3                     # Elimination
    rules: dict | None = None          # X01: start, in_mode, out_mode, legs, bull_off, max_rounds


class OnlineStartBody(OnlineRulesBody):
    order: list[str]


def _online_rules_error(body):
    """Why the game and rules of an online lobby cannot be played, or None."""
    if body.game not in online_mod.GAMES:
        return "game must be elimination or x01"
    if body.game == "x01":
        if not _x01_ctrl:
            return "X01 is not available"
        return online_mod.x01_rules_error(body.rules)
    return None


class OnlineDecisionBody(BaseModel):
    choice: str


def _online_settings() -> tuple[str | None, str | None]:
    raw = cfg_mod.load(_config_path) if _config_path else {}
    section = raw.get("online", {})
    return section.get("relay_url") or None, section.get("site_name") or None


@app.get("/api/online")
async def online_status():
    relay_url, site_name = _online_settings()
    located = _locations.status() if _locations else {}
    return {"configured": bool(relay_url), "site_name": site_name, "location_name": located.get("name"),
            "status": _online.status() if _online and _online.active else None}


async def _online_call(fn, *args):
    if not _online:
        return {"error": "online play is not available"}
    try:
        result = await asyncio.to_thread(fn, *args)
    except (online_mod.RelayError, locations_mod.LocationError) as e:
        return {"error": str(e)}
    return {"ok": True, **({"code": result} if isinstance(result, str) else {})}


def _online_site(requested):
    """The name of this site in a match: the one asked for, else `[online] site_name`, else the location's name."""
    _, site_name = _online_settings()
    located = _locations.status()["name"] if _locations else None
    return (requested or site_name or located or "").strip()


def _online_blocked():
    relay_url, _ = _online_settings()
    if not relay_url:
        return None, {"error": "set the Breakfast Cloud address in Settings first"}
    if _elim_ctrl and _elim_ctrl.game and _elim_ctrl.game.state == "playing":
        return None, {"error": "a game is running, cancel it first"}
    return relay_url, None


@app.post("/api/online/create")
async def online_create(body: OnlineOpenBody):
    relay_url, blocked = _online_blocked()
    if blocked:
        return blocked
    if body.game is not None:
        problem = _online_rules_error(body)
        if problem:
            return {"error": problem}
    site = _online_site(body.site)
    if not site:
        return {"error": "give this site a name"}
    sign = _locations.signer_for(relay_url) if _locations else None
    return await _online_call(_online.create, relay_url, site, body.password, sign, body.game, body.lives, body.rules)


@app.post("/api/online/join")
async def online_join(body: OnlineJoinBody):
    relay_url, blocked = _online_blocked()
    if blocked:
        return blocked
    site = _online_site(body.site)
    if not site:
        return {"error": "give this site a name"}
    if not body.password:
        return {"error": "enter the match password"}
    return await _online_call(_online.join, relay_url, body.code, site, body.password, None, body.game)


@app.get("/api/online/open")
async def online_open():
    """The open matches of the linked locations, fetched when asked."""
    relay_url, _ = _online_settings()
    if not (_locations and relay_url and _locations.signer_for(relay_url)):
        return {"ok": True, "registered": False, "matches": []}
    try:
        matches = await asyncio.to_thread(_locations.open_matches)
    except locations_mod.LocationError as e:
        return {"error": str(e)}
    return {"ok": True, "registered": True, "matches": matches}


@app.post("/api/online/join-linked")
async def online_join_linked(body: OnlineLinkedJoinBody):
    relay_url, blocked = _online_blocked()
    if blocked:
        return blocked
    if not (_locations and _locations.signer_for(relay_url)):
        return {"error": "register this location first"}
    site = _online_site(body.site)
    if not site:
        return {"error": "give this site a name"}

    def join():
        _online.join(relay_url, body.code, site, ticket=_locations.join_ticket(body.code), game=body.game)

    return await _online_call(join)


@app.post("/api/online/voice")
async def online_voice():
    """The address of the voice chat of the open match (a page on the relay, to open in a tab)."""
    if not _online:
        return {"error": "online play is not available"}
    raw = cfg_mod.load(_config_path) if _config_path else {}
    language = raw.get("web", {}).get("language", "en")
    try:
        url = await asyncio.to_thread(_online.voice_url, language if language in SUPPORTED_LANGUAGES else "en")
    except online_mod.RelayError as e:
        return {"error": str(e)}
    return {"ok": True, "url": url}


@app.get("/api/voice/channels")
async def voice_channels():
    """The voice chat channels of the circle that this site sees."""
    if not _locations:
        return {"error": "locations are not available"}
    try:
        return {"channels": await asyncio.to_thread(_locations.voice_channels)}
    except locations_mod.LocationError as e:
        return {"error": str(e)}


@app.post("/api/voice/channels/{channel_id}/open")
async def voice_channel_open(channel_id: str):
    """The address of the voice chat page for a channel (a page on the relay, to open in a tab)."""
    if not _locations:
        return {"error": "locations are not available"}
    raw = cfg_mod.load(_config_path) if _config_path else {}
    language = raw.get("web", {}).get("language", "en")
    try:
        url = await asyncio.to_thread(_locations.voice_channel_url, channel_id, language if language in SUPPORTED_LANGUAGES else "en")
    except locations_mod.LocationError as e:
        return {"error": str(e)}
    return {"ok": True, "url": url}


@app.post("/api/online/ready")
async def online_ready(body: OnlineReadyBody):
    return await _online_call(_online.set_ready, body.ready)


@app.post("/api/online/players")
async def online_players(body: OnlinePlayersBody):
    return await _online_call(_online.set_players, [p.strip() for p in body.players if p.strip()])


@app.post("/api/online/rules")
async def online_rules(body: OnlineRulesBody):
    """Host only: the game and its rules, which the other sites see in the lobby."""
    problem = _online_rules_error(body)
    if problem:
        return {"error": problem}
    return await _online_call(_online.set_rules, body.game, body.lives, body.rules)


@app.post("/api/online/start")
async def online_start(body: OnlineStartBody):
    problem = _online_rules_error(body)
    if problem:
        return {"error": problem}
    return await _online_call(_online.start, body.lives, body.order, body.game, body.rules)


@app.post("/api/online/decision")
async def online_decision(body: OnlineDecisionBody):
    return await _online_call(_online.decide, body.choice)


@app.post("/api/online/rematch")
async def online_rematch():
    return await _online_call(_online.rematch)


@app.post("/api/online/leave")
async def online_leave():
    result = await _online_call(_online.leave)
    if _elim_ctrl and _elim_ctrl.game and _elim_ctrl.game.online:
        _elim_ctrl.stop()
    if _x01_ctrl and _x01_ctrl.game and _x01_ctrl.game.online:
        _x01_ctrl.stop()
    return result


# ── REST: locations ──────────────────────────────────────────────────────────

class LocationRegisterBody(BaseModel):
    name: str
    pin: str


class LocationPinBody(BaseModel):
    pin: str


class LocationNewPinBody(LocationPinBody):
    new_pin: str


class LocationRenameBody(LocationPinBody):
    name: str


class LocationJoinBody(LocationPinBody):
    code: str


class LocationUnlinkBody(LocationPinBody):
    link_id: str


async def _location_call(fn, *args):
    if not _locations:
        return {"error": "locations are not available"}
    try:
        return {"ok": True, **await asyncio.to_thread(fn, *args)}
    except locations_mod.LocationError as e:
        return {"error": str(e)}


@app.get("/api/circle")
async def circle_status():
    """The sync with the circle of friends: switch, state of the last round, what is waiting."""
    if not _circle:
        return {"available": False}
    return {"available": True, **_circle.status()}


class CircleEnabledBody(BaseModel):
    enabled: bool


@app.post("/api/circle/enabled")
async def circle_enabled(body: CircleEnabledBody):
    if not _circle:
        return {"error": "the sync is not available"}
    await asyncio.to_thread(_circle.set_enabled, body.enabled)
    return {"ok": True, **_circle.status()}


class CircleShareSoundsBody(BaseModel):
    enabled: bool


@app.post("/api/circle/share-achievement-sounds")
async def circle_share_achievement_sounds(body: CircleShareSoundsBody):
    """Publish the sounds assigned to achievements in the circle (or take them back)."""
    if not _circle:
        return {"error": "the sync is not available"}
    await asyncio.to_thread(_circle.set_share_achievement_sounds, body.enabled)
    return {"ok": True, **_circle.status()}


@app.post("/api/circle/send-all")
async def circle_send_all():
    """Queue every finished match played here that the circle does not have yet; the outbox sends them in rounds."""
    if not _circle:
        return {"error": "the sync is not available"}
    queued = await asyncio.to_thread(_circle.send_all)
    return {"ok": True, "queued": queued, **_circle.status()}


@app.post("/api/circle/sync")
async def circle_sync_now():
    """Run a round now and answer with the state."""
    if not _circle:
        return {"error": "the sync is not available"}
    return {"ok": True, **await asyncio.to_thread(_circle.run_once)}


@app.get("/api/locations")
async def locations_status():
    if not _locations:
        return {"available": False}
    relay_url, _ = _online_settings()
    return {"available": True, "relay_configured": bool(relay_url), "removed": bool(_circle and _circle.removed()),
            **_locations.status()}


@app.post("/api/locations/register")
async def locations_register(body: LocationRegisterBody):
    relay_url, _ = _online_settings()
    return await _location_call(lambda: {"location": _locations.register(relay_url, body.name, body.pin)})


@app.post("/api/locations/rename")
async def locations_rename(body: LocationRenameBody):
    return await _location_call(lambda: {"location": _locations.rename(body.name, body.pin)})


@app.post("/api/locations/unregister")
async def locations_unregister(body: LocationPinBody):
    return await _location_call(lambda: _locations.unregister(body.pin) or {})


@app.post("/api/locations/change-pin")
async def locations_change_pin(body: LocationNewPinBody):
    return await _location_call(lambda: _locations.change_pin(body.pin, body.new_pin) or {})


@app.post("/api/locations/pin")
async def locations_set_pin(body: LocationPinBody):
    return await _location_call(lambda: _locations.set_pin(body.pin) or {})


class CloudSwitchBody(LocationPinBody):
    address: str


@app.get("/api/cloud")
async def cloud_status():
    """The account this installation is paired with at the server. `available` is false while it is not registered or
    the server has no accounts (the relay)."""
    if not _locations or not _locations.status()["registered"]:
        return {"available": False}
    try:
        return await asyncio.to_thread(_locations.account)
    except locations_mod.LocationError as e:
        return {"available": False, "error": str(e)}


def _match_closed(match_id):
    """A match was finished: the circle gets it, and the round that follows sends it to the account too."""
    _circle.match_closed(match_id)
    _circle.wake()


def _players_changed():
    """Players were merged or deleted: the matches at the account carry the old names."""
    if _cloud_matches:
        _cloud_matches.send_again()
        _circle.wake()


class CloudPlayerBody(BaseModel):
    player: str
    pin: str | None = None


@app.get("/api/cloud/players")
async def cloud_players():
    """The players that are linked with an account (`linked`), those that are not (`players`), and how many matches were sent."""
    if not _cloud_matches or not _locations.status()["registered"]:
        return {"available": False}
    try:
        return {"available": True, **await asyncio.to_thread(_cloud_matches.players), "names": _cloud_names.status() if _cloud_names else None}
    except locations_mod.LocationError as e:
        return {"available": False} if e.status in (404, 503) else {"available": False, "error": str(e)}


@app.get("/api/cloud/join")
async def cloud_join():
    """The QR code beside the player selection: whoever opens it becomes a player here with the own account. `linked` tells who has one.
    `available` is false for an installation without an account."""
    if not _cloud_matches or not _locations.status()["registered"]:
        return {"available": False}
    try:
        shown, new = await asyncio.to_thread(_cloud_matches.join)
    except locations_mod.LocationError as e:               # 403: no account here; 404 and 503: a server without them
        return {"available": False} if e.status in (403, 404, 503) else {"available": False, "error": str(e)}
    if new:
        push()
    return {"available": True, **shown}


@app.post("/api/cloud/players/link")
async def cloud_player_link(body: CloudPlayerBody):
    """A code with which somebody links the player with his account. A player who is here already needs the PIN, a new name does not."""
    if not _cloud_matches:
        return {"error": "locations are not available"}
    return await _location_call(_cloud_matches.link, body.player, body.pin)


@app.post("/api/cloud/players/unlink")
async def cloud_player_unlink(body: CloudPlayerBody):
    if not _cloud_matches:
        return {"error": "locations are not available"}
    return await _location_call(_cloud_matches.unlink, body.player, body.pin)


class CloudNamesBody(BaseModel):
    enabled: bool


@app.post("/api/cloud/names")
async def cloud_names_enable(body: CloudNamesBody):
    """Say the players with the clips of their accounts, or with the voice pack only."""
    if not _cloud_names:
        return {"error": "audio not configured"}
    return {"ok": True, **await asyncio.to_thread(_cloud_names.set_enabled, body.enabled)}


@app.post("/api/cloud/matches/sync")
async def cloud_matches_sync():
    """Send the matches the account lacks and load the spoken names now, instead of at the next round."""
    if not _cloud_matches:
        return {"error": "locations are not available"}
    await asyncio.to_thread(_cloud_matches.sync)
    if _cloud_names:
        await asyncio.to_thread(_cloud_names.sync)
    return {"ok": True, **await asyncio.to_thread(_cloud_matches.status)}


@app.get("/api/cloud/scenes")
async def cloud_scenes_status():
    """The scenes loaded from the account (`loaded`), the own ones that can go there (`own`) and those that are shared with the
    circle and stay (`own_shared`)."""
    return {"available": _cloud_scenes is not None, **(await asyncio.to_thread(_cloud_scenes.status) if _cloud_scenes else {})}


@app.post("/api/cloud/scenes/sync")
async def cloud_scenes_sync():
    """Load the scenes of the account now instead of at the next round (every few minutes)."""
    if not _cloud_scenes:
        return {"error": "scenes are not available"}
    return {"ok": True, **await asyncio.to_thread(_cloud_scenes.sync)}


@app.post("/api/cloud/scenes/import")
async def cloud_scenes_import(body: LocationPinBody):
    """Bring the own scenes of this installation with their sounds into the account; they are edited in the portal from then on."""
    def bring_in():
        _locations.verify_pin(body.pin)
        return _cloud_scenes.bring_in()
    if not _cloud_scenes:
        return {"error": "scenes are not available"}
    return await _location_call(bring_in)


@app.post("/api/cloud/pair")
async def cloud_pair(body: LocationPinBody):
    return await _location_call(lambda: _locations.pair(body.pin))


@app.post("/api/cloud/unpair")
async def cloud_unpair(body: LocationPinBody):
    return await _location_call(lambda: _locations.unpair(body.pin) or {})


@app.post("/api/cloud/switch")
async def cloud_switch(body: CloudSwitchBody):
    """Move this location to a Breakfast Cloud server: the identity file and the addresses in the config change together."""
    def switch():
        base = _locations.move_to(body.address, body.pin)
        updates = {"online": {"relay_url": online_mod.ws_base(base)}}
        reports = bool((cfg_mod.load(_config_path) if _config_path else {}).get("telemetry", {}).get("url"))
        if reports:                                     # an address of its own for the reports moves along
            updates["telemetry"] = {"url": base}
        if _config_path:
            cfg_mod.write(_config_path, updates)
        return {"relay": base, "relay_url": updates["online"]["relay_url"], "telemetry_url": base if reports else None}
    return await _location_call(switch)


@app.post("/api/locations/invite")
async def locations_invite(body: LocationPinBody):
    def invite():
        code = _locations.invite(body.pin)
        return {"code": code, "qr": locations_mod.qr_svg(code)}
    return await _location_call(invite)


@app.post("/api/locations/join")
async def locations_join(body: LocationJoinBody):
    return await _location_call(lambda: {"link": _locations.join(body.code, body.pin)})


@app.get("/api/locations/links")
async def locations_links():
    return await _location_call(lambda: {"links": _locations.links()})


@app.post("/api/locations/unlink")
async def locations_unlink(body: LocationUnlinkBody):
    return await _location_call(lambda: _locations.unlink(body.link_id, body.pin) or {})


# ── REST: stats ──────────────────────────────────────────────────────────────

@app.get("/api/stats/players")
async def stats_players():
    if not _stats_db:
        return []
    return _stats_db.all_players_stats()


@app.get("/api/stats/player/{name}")
async def stats_player(name: str):
    if not _stats_db:
        return {}
    return _stats_db.player_stats(name) or {}


@app.get("/api/achievements/{name}")
async def achievements_player(name: str):
    engine = _stats_db.achievement_engine if _stats_db else None
    return {"player": name, "achievements": engine.overview(name) if engine else []}


@app.get("/api/stats/match/{match_id}/achievements")
async def stats_match_achievements(match_id: str):
    """The achievements earned in a finished match."""
    engine = _stats_db.achievement_engine if _stats_db else None
    return {"match_id": match_id, "achievements": engine.match_achievements(match_id) if engine else []}


@app.get("/api/stats/matches")
async def stats_matches(mode: str | None = Query(default=None, pattern="^(x01|elimination|target_battle|killer|field_training|black_belt|warm_up|checkout_training)$")):
    if not _stats_db:
        return []
    return _stats_db.recent_matches(mode=mode)


@app.get("/api/stats/x01/overview")
async def stats_x01_overview():
    if not _stats_db:
        return {"summary": {}, "records": {}}
    return _stats_db.x01_overview()


@app.get("/api/stats/elimination/overview")
async def stats_elimination_overview():
    if not _stats_db:
        return {"summary": {}, "head_to_head": [], "game_lengths": [],
                "records": {"highest_score": None, "highest_lost_score": None}, "players": []}
    form = _stats_db.elimination_form()
    return {
        "summary": _stats_db.elimination_summary(),
        "head_to_head": _stats_db.elimination_head_to_head(),
        "game_lengths": _stats_db.elimination_game_lengths(),
        "records": _stats_db.elimination_records(),
        "players": [
            {**p, "form": form.get(p["player"], {"games": [], "current_streak": 0, "best_streak": 0})}
            for p in _stats_db.all_elimination_stats()
        ],
    }


@app.get("/api/stats/target-battle/overview")
async def stats_target_battle_overview(scoring: str = Query(default="standard", pattern="^(standard|singles|doubles|triples)$")):
    if not _stats_db:
        return {"scoring": scoring, "summary": {}, "records": {"best_game": None, "best_turn": None},
                "players": [], "head_to_head": []}
    return _stats_db.target_battle_overview(scoring)


@app.get("/api/stats/killer/overview")
async def stats_killer_overview():
    if not _stats_db:
        return {}
    return _stats_db.killer_overview()


@app.get("/api/stats/field-training/overview")
async def stats_field_training_overview():
    if not _stats_db:
        return {"players": []}
    return _stats_db.field_training_overview()


@app.get("/api/stats/checkout-training/overview")
async def stats_checkout_training_overview():
    if not _stats_db:
        return {"players": []}
    return _stats_db.checkout_training_overview()


@app.get("/api/stats/black-belt/overview")
async def stats_black_belt_overview():
    if not _stats_db:
        return {"players": []}
    return _stats_db.black_belt_overview()


@app.get("/api/stats/warm-up/overview")
async def stats_warm_up_overview():
    if not _stats_db:
        return {"players": []}
    return _stats_db.warm_up_overview()


@app.get("/api/stats/match/{match_id}")
async def stats_match(match_id: str):
    if not _stats_db:
        return {}
    return _stats_db.match_stats(match_id)


def _running_match_ids() -> set:
    """The ids of the matches in play now."""
    ctrls = (_elim_ctrl, _tb_ctrl, _killer_ctrl, _x01_ctrl, _ft_ctrl, _bb_ctrl, _wu_ctrl, _co_ctrl)
    ids = {c.game.match_id for c in ctrls if c and c.active}
    if _game_state and _game_state.match_started and _stats_tracker:
        ids.add(getattr(_stats_tracker, "_match_id", None))
    return ids


def _pin_error(request: Request) -> str | None:
    """Deleting asks for the PIN of this location when one is set; the text of the problem, or None."""
    if not _locations:
        return None
    try:
        _locations.verify_pin(request.headers.get("x-pin"))
    except locations_mod.LocationError as e:
        return str(e)
    return None


@app.get("/api/delete-guard")
async def delete_guard():
    """Whether the delete actions ask for a PIN."""
    return {"pin_required": bool(_locations and _locations.pin_required())}


@app.delete("/api/stats/match/{match_id}")
async def stats_delete_match(match_id: str, request: Request):
    log.info("Deleting match: %s", match_id)
    if not _stats_db:
        return {"error": "stats not enabled"}
    problem = await asyncio.to_thread(_pin_error, request)
    if problem:
        return {"error": problem}
    if match_id in _running_match_ids():
        return {"error": "the match is in play"}
    result = _stats_db.delete_match(match_id)
    if "error" not in result:
        push()
    return result


@app.get("/api/stats/x01/match/{match_id}/summary")
async def stats_x01_match_summary(match_id: str):
    if not _stats_db:
        return {"error": "stats not enabled"}
    summary = _stats_db.x01_match_summary(match_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="unknown match")
    return summary


@app.get("/api/players/delete-preview")
async def delete_player_preview(name: str):
    """What deleting a player would do, for the confirmation."""
    if not _stats_db:
        return {"error": "stats not enabled"}
    return _stats_db.delete_player_preview(name)


@app.delete("/api/stats/player/{name}")
async def stats_delete_player(name: str, request: Request):
    """Delete a player: their own matches are deleted, in shared matches they become "Deleted player". A copy
    of stats.db is made first."""
    # Destructive and irreversible (unlike hiding) — worth INFO, not DEBUG.
    log.info("Deleting player stats: %s", name)
    if not _stats_db:
        return {"error": "stats not enabled"}
    problem = await asyncio.to_thread(_pin_error, request)
    if problem:
        return {"error": problem}
    if _a_game_is_running():
        return {"error": "finish the running game first"}
    result = _stats_db.delete_player(name)
    _players_changed()
    push()
    return result


@app.get("/api/stats/dashboard/{name}")
async def stats_dashboard(
    name: str,
    points_start: int | None = None,
    mode: str = Query(default="all", pattern="^(all|x01|elimination)$"),
):
    """Advanced per-player dashboard — one bundled fetch."""
    if not _stats_db:
        return {}
    return _stats_db.player_dashboard(name, points_start=points_start, mode=mode)


# ── REST: leaderboard ────────────────────────────────────────────────────────

@app.get("/api/leaderboard")
async def get_leaderboard(
    metric: str = Query(default="avg3"),
    limit: int = Query(default=10, ge=1, le=100),
):
    if not _stats_db:
        return []
    try:
        return _stats_db.leaderboard(metric, limit)
    except ValueError:
        return []


# ── REST: config ─────────────────────────────────────────────────────────────

_MASK = "●●●●●"
_SECRET_KEYS = {"password"}


def _mask(d: dict, keys: set) -> dict:
    return {k: (_MASK if k in keys and v else v) for k, v in d.items()}


@app.get("/api/voice-packs")
async def get_voice_packs():
    """Installed voice-pack profile names under the configured `[audio] dir`
    — lets the Settings form offer a dropdown instead of a free-text field
    the user has to already know the exact folder name for."""
    if not _config_path:
        return {"profiles": []}
    raw = cfg_mod.load(_config_path)
    audio_dir = raw.get("audio", {}).get("dir")
    if not audio_dir:
        return {"profiles": []}
    return {"profiles": voicepack.list_profiles(audio_dir)}


@app.get("/api/config")
async def get_config():
    if not _config_path:
        return {"error": "config path not available"}
    raw = cfg_mod.load(_config_path)
    mqtt = raw.get("mqtt", {})
    log  = raw.get("logging", {})
    stats = raw.get("stats", {})
    web  = raw.get("web", {})
    direct = raw.get("direct", {})
    audio = raw.get("audio", {})
    caller = raw.get("caller", {})
    record = raw.get("record", {})
    return {
        "mode": raw.get("mode"),
        "mqtt": _mask({
            "enabled":    mqtt.get("enabled", True),
            "host":       mqtt.get("host"),
            "port":       mqtt.get("port", 1883),
            "username":   mqtt.get("username"),
            "password":   mqtt.get("password"),
            "base_topic": mqtt.get("base_topic", "autodarts"),
        }, _SECRET_KEYS),
        "logging": {
            "level":  log.get("level", "INFO"),
            "file":   log.get("file"),
            "events": log.get("events", False),
        },
        "stats": {
            "db": stats.get("db", "stats.db"),
            "timezone": stats.get("timezone"),
        },
        "web": {
            "port":         web.get("port", 8080),
            "accent_color": web.get("accent_color"),
            "joke_of_the_day": web.get("joke_of_the_day", True),
            "language":     web.get("language", "en"),
            "aurora_animation": bool(web.get("aurora_animation", True)),
            **{key: web.get(key) for key in _AURORA_KEYS},
            "aurora_palette": _palette(web) or "",
            "aurora_streaks": bool(web.get("aurora_streaks", True)),
            "elimination_beat_hint": web.get("elimination_beat_hint") is True,
            **{key: _look_number(web, key) for key in _LOOK_NUMBERS},
        },
        "direct": _mask({
            "email":         direct.get("email"),
            "password":      direct.get("password"),
            "board_id":      direct.get("board_id"),
            "board_ws_url":  direct.get("board_ws_url", "ws://localhost:3180/api/events"),
            "board_manager_url": direct.get("board_manager_url"),
        }, _SECRET_KEYS),
        "audio": {
            "dir":     audio.get("dir"),
            "profile": audio.get("profile"),
        },
        "caller": {
            "enabled":         caller.get("enabled", True),
            "per_dart":        caller.get("per_dart", True),
            "turn_total":      caller.get("turn_total", True),
            "checkout_limit":  caller.get("checkout_limit", 1),
            "announce_change": caller.get("announce_change", True),
            "call_player":     caller.get("call_player", True),
            "ambient_volume":  caller.get("ambient_volume", 0.6),
            "call_misses":     caller.get("call_misses", True),
            "fun":             caller.get("fun", False),
        },
        "record": {
            "file": record.get("file"),
        },
        "online": {
            "relay_url": raw.get("online", {}).get("relay_url"),
            "site_name": raw.get("online", {}).get("site_name"),
        },
        "telemetry": {
            "enabled": raw.get("telemetry", {}).get("enabled") is True,
            "url": raw.get("telemetry", {}).get("url"),
        },
        "cameras": {"enabled": raw.get("cameras", {}).get("enabled") is True,
                    "ports": raw.get("cameras", {}).get("ports") if camera_devices.valid_ports(raw.get("cameras", {}).get("ports")) else None,
                    "resolutions": [camera_devices.size_key(s) for s in camera_devices.sizes(raw.get("cameras", {}))],
                    "detect_full": camera_devices.detect_full(raw.get("cameras", {}))},
        "updates": {"check": raw.get("updates", {}).get("check") is not False,
                    "auto_install": raw.get("updates", {}).get("auto_install") is True},
        "runtime_fields": list(cfg_mod.RUNTIME_FIELDS),
        # Read-only — not part of the editable Settings form. True when
        # either `[dev] enabled = true` in config.toml, or the version-tap
        # runtime unlock (POST /api/dev/unlock) fired this session. Only
        # gates whether the Settings "Dev" tab (and its /api/dev/demo/*
        # endpoints) are exposed.
        "dev": {
            "enabled": _dev_enabled(raw),
        },
    }


@app.patch("/api/config")
async def patch_config(body: dict):
    if not _config_path:
        return {"error": "config path not available"}

    # Strip masked placeholders so secrets aren't overwritten with "●●●●●"
    def _clean(section: dict) -> dict:
        return {k: v for k, v in section.items() if v != _MASK}

    updates: dict = {}
    changed_keys: list[str] = []
    changed_non_runtime: list[str] = []
    current = cfg_mod.load(_config_path)

    for section, values in body.items():
        if not isinstance(values, dict):
            continue
        cleaned = _clean(values)
        if not cleaned:
            continue
        updates[section] = cleaned
        stored = current.get(section, {})
        for key, value in cleaned.items():
            flat = f"{section}.{key}"
            changed_keys.append(flat)
            # A restart is only needed for a value that differs from the one in the file (None removes the key).
            differs = key in stored if value is None else stored.get(key) != value
            if differs and key not in cfg_mod.RUNTIME_FIELDS and flat not in cfg_mod.RUNTIME_FIELDS:
                changed_non_runtime.append(flat)

    # Key names only, never values — matches the masking discipline
    # /api/config's own response already applies to secret fields.
    log.debug("Config PATCH requested: keys=%s", changed_keys)

    for key, value in updates.get("web", {}).items():
        problem = _bad_look_value(key, value)
        if problem:
            return {"saved": False, "error": problem}

    ports = updates.get("cameras", {}).get("ports")
    if ports is not None and not camera_devices.valid_ports(ports):
        return {"saved": False, "error": "Choose three different cameras"}
    resolutions = updates.get("cameras", {}).get("resolutions")
    if resolutions is not None and not camera_devices.valid_resolutions(resolutions):
        return {"saved": False, "error": "Choose a resolution for every camera"}
    if "detect_full" in updates.get("cameras", {}) and not isinstance(updates["cameras"]["detect_full"], bool):
        return {"saved": False, "error": "detect_full must be true or false"}
    stored_cams = current.get("cameras", {})
    camera_changes = {k: v for k, v in updates.get("cameras", {}).items()
                      if k in ("ports", "resolutions", "detect_full") and stored_cams.get(k) != v}

    if "cameras.enabled" in changed_non_runtime and _running_game():
        return {"saved": False, "error": "The dart detection cannot be switched while a match is running"}

    if "aurora_palette" in updates.get("web", {}) and "theme" in current.get("web", {}):
        updates["web"]["theme"] = None   # the palette replaces the theme of an older config
    cfg_mod.write(_config_path, updates)
    cfg_mod.apply_runtime(updates.get("logging", {}))
    global _elim_beat_hint
    if "elimination_beat_hint" in updates.get("web", {}):
        _elim_beat_hint = updates["web"]["elimination_beat_hint"] is True
        push()

    if "fun" in updates.get("caller", {}) and _scene_engine:
        _scene_engine.fun = updates["caller"]["fun"] is True

    if "telemetry" in updates and telemetry_mod.get():
        telemetry_mod.get().settings_changed()

    if camera_changes:                    # the dart detection opens the cameras anew with them; Breakfast goes on running
        from breakfast import source_direct
        source_direct.restart_detection(camera_changes)

    log.info("Config saved: keys=%s restart_required=%s", changed_keys, changed_non_runtime)
    return {"saved": True, "restart_required": changed_non_runtime}


# ── REST: voice pack ──────────────────────────────────────────────────────────

def _run_async_in_thread(coro_fn):
    threading.Thread(target=lambda: asyncio.run(coro_fn()), daemon=True).start()


_TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"


def _own_plans_dir() -> Path | None:
    """The folder of the plans that were copied for recording, next to `config.toml`; None without a config file."""
    return Path(_config_path).parent / "voicepack" / "plans" if _config_path else None


def _voicepack_plans() -> dict[str, Path]:
    """Every plan file `tools/voicepack_*.toml` and every plan copied for recording, by the name of the profile folder it
    generates."""
    plans = {}
    own = _own_plans_dir()
    for path in [*sorted(_TOOLS_DIR.glob("voicepack_*.toml")), *(sorted(own.glob("*.toml")) if own and own.is_dir() else [])]:
        try:
            with open(path, "rb") as f:
                name = voicepack.profile_name(tomllib.load(f))
        except (OSError, tomllib.TOMLDecodeError, KeyError):
            continue
        plans.setdefault(name, path)
    return plans


def _voicepack_plan_path(pack: str | None = None) -> Path | None:
    """The plan of *pack*; without one the plan of the active `[audio] profile`, else the first
    plan found. None if there is no such plan."""
    plans = _voicepack_plans()
    if pack is None:
        cfg = cfg_mod.load(_config_path) if _config_path else {}
        active = cfg.get("audio", {}).get("profile")
        pack = active if active in plans else next(iter(plans), None)
    return plans.get(pack)


def _voicepack_overlay_file(pack_name: str) -> Path | None:
    """The private player-name file of a pack, next to `config.toml`; None without a config file."""
    return vo.overlay_path(Path(_config_path).parent, pack_name) if _config_path else None


def _voicepack_doc(pack: str | None, overlay: bool = True):
    """(plan path, parsed plan) for *pack*, or (None, error answer). With *overlay* the private
    player names are merged in, for everything but writing a plan: never save that copy."""
    path = _voicepack_plan_path(pack)
    if path is None:
        return None, {"error": "unknown voice pack" if pack else "no voice-pack plan"}
    doc = ve.load_plan(path)
    file = _voicepack_overlay_file(ve.profile_dir_name(doc)) if overlay else None
    if file is not None:
        try:
            doc = ve.merge_overlay(doc, vo.read_entries(file))
        except ValueError as e:
            return None, {"error": f"private player file: {e}"}
    return path, doc


def _voicepack_save(plan_path: Path, doc, group_name: str):
    """Write the edited *doc*: the private file for the player names, else the plan. Returns an
    error answer or None."""
    if group_name != vo.PLAYER_GROUP:
        ve.save_plan(plan_path, doc)
        return None
    file = _voicepack_overlay_file(ve.profile_dir_name(doc))
    if file is None:
        return {"error": "no config file, so no place for the private player names"}
    try:
        ve.write_overlay(file, ve.overlay_changes(ve.load_plan(plan_path), doc))
    except ValueError as e:
        return {"error": str(e)}
    return None


def _voicepack_out_dir(profile_name: str) -> Path:
    cfg = cfg_mod.load(_config_path) if _config_path else {}
    audio_dir = cfg.get("audio", {}).get("dir", "sounds")
    return Path(audio_dir) / "profiles" / profile_name


class VoicepackGenerateBody(BaseModel):
    force: bool = False
    pack: str | None = None


@app.get("/api/voicepack/packs")
async def voicepack_packs():
    """The packs the Voice Pack tab can edit: one per plan file, with the one to start on."""
    plans = _voicepack_plans()
    default = _voicepack_plan_path(None)
    default_name = next((n for n, p in plans.items() if p == default), None)
    packs = []
    for name, path in plans.items():
        with open(path, "rb") as f:
            voice = tomllib.load(f)["voice"]
        packs.append({"name": name, "voice": voice, "plan": path.name, "own": path.parent != _TOOLS_DIR})
    return {"packs": packs, "default": default_name}


def _voicepack_generate_start(pack: str | None, force: bool, only_if_missing: bool = False) -> dict:
    """Start the generation in the background. With *only_if_missing* nothing starts (and nothing is pushed) while
    every file of the plan exists. Returns {"ok": True}, {"ok": False} when there was nothing to do, or {"error": ...}."""
    if _voicepack_status["running"]:
        return {"error": "generation already running"}
    if not _audio_engine:
        return {"error": "audio not configured"}

    from tools.generate_voicepack import resolve_entries, run as generate_run

    plan_path = _voicepack_plan_path(pack)
    if plan_path is None:
        return {"error": "unknown voice pack" if pack else "no voice-pack plan"}
    with open(plan_path, "rb") as f:
        plan = tomllib.load(f)
    name = voicepack.profile_name(plan)
    file = _voicepack_overlay_file(name)
    if file is not None:
        try:
            vo.merge_into_plan(plan, vo.read_entries(file))
        except ValueError as e:
            return {"error": f"private player file: {e}"}
    out_dir = _voicepack_out_dir(name)
    if only_if_missing and all((out_dir / f"{entry[1]}.mp3").exists() for entry in resolve_entries(plan)):
        return {"ok": False}

    _voicepack_status.update(running=True, done=0, skipped=0, total=0, error=None)
    log.info("Voice-pack generation started (force=%s)", force)
    push()

    async def task():
        def on_progress(done, skipped, total):
            _voicepack_status.update(done=done, skipped=skipped, total=total)
            push()
        try:
            await generate_run(plan, out_dir, only=None, force=force,
                                dry_run=False, trim=True, on_progress=on_progress,
                                keep=voicepack.read_recorded(out_dir))
            log.info("Voice-pack generation finished: done=%d skipped=%d",
                      _voicepack_status["done"], _voicepack_status["skipped"])
        except Exception as e:
            log.exception("Voice-pack generation failed")
            _voicepack_status["error"] = str(e)
        finally:
            _audio_engine.invalidate_all()     # a name looked up before its file existed would stay silent
            _voicepack_status["running"] = False
            push()

    _run_async_in_thread(task)
    return {"ok": True}


@app.post("/api/voicepack/generate")
async def voicepack_generate(body: VoicepackGenerateBody):
    """Regenerate the voice pack — force=False only fills in
    missing keys (fast), force=True re-generates everything, including
    keys whose text changed since the last generation (slow, several
    minutes for the full pack)."""
    log.debug("Voice-pack generate requested: force=%s", body.force)
    return _voicepack_generate_start(body.pack, body.force)


def _voice_entry_changed(pack: str, key: str):
    """The voice entry of a player was changed from outside (the circle): drop his old files so that they are made again."""
    out_dir = _voicepack_out_dir(pack)
    if out_dir.is_dir():
        stale = re.compile(rf"{re.escape(key)}(\+\d+)?\.mp3")
        recorded = voicepack.read_recorded(out_dir)
        for file in out_dir.iterdir():
            if stale.fullmatch(file.name) and file.name not in recorded:
                file.unlink()
    if _audio_engine:
        _audio_engine.invalidate(key)
    _voicepack_generate_start(pack, False)


AUTO_GENERATE_MINUTES = 10      # `[audio] auto_generate_minutes`, 0 switches it off


def _auto_generate_minutes() -> int:
    try:
        minutes = cfg_mod.load(_config_path).get("audio", {}).get("auto_generate_minutes", AUTO_GENERATE_MINUTES)
    except Exception:
        return AUTO_GENERATE_MINUTES
    return minutes if isinstance(minutes, int) and not isinstance(minutes, bool) and minutes >= 0 else AUTO_GENERATE_MINUTES


def start_voicepack_auto_generate():
    """Fill in the missing voice files by itself every `[audio] auto_generate_minutes` minutes (the config is re-read
    each round), the same as generating without force from the Voice Pack tab."""
    def loop():
        time.sleep(60)
        while True:
            minutes = _auto_generate_minutes()
            if minutes:
                result = _voicepack_generate_start(None, False, only_if_missing=True)
                if result.get("error") and result["error"] not in ("generation already running", "audio not configured"):
                    log.warning("Automatic voice-pack generation: %s", result["error"])
            time.sleep(minutes * 60 if minutes else 60)
    threading.Thread(target=loop, name="voicepack-auto", daemon=True).start()


@app.get("/api/voicepack/groups")
async def voicepack_groups(pack: str | None = None):
    plan_path, doc = _voicepack_doc(pack)
    if plan_path is None:
        return doc
    return {"groups": ve.list_groups(doc)}


@app.get("/api/voicepack/entries")
async def voicepack_entries(group: str, pack: str | None = None):
    plan_path, doc = _voicepack_doc(pack)
    if plan_path is None:
        return doc
    entries = ve.list_entries(doc, group, _voicepack_out_dir(ve.profile_dir_name(doc)))
    if entries is None:
        return {"error": "unknown group"}
    return {"entries": entries}


@app.get("/api/voicepack/file/{filename}")
async def voicepack_file(filename: str, pack: str | None = None):
    """Serves an already-generated variant file straight from the plan's
    own output directory — independent of AudioEngine/the currently active
    `[audio] profile`, so browsing/listening in the editor works the same
    whether or not this pack happens to be the one currently in use."""
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=404, detail="unknown sound file")
    plan_path, doc = _voicepack_doc(pack)
    if plan_path is None:
        raise HTTPException(status_code=404, detail="unknown voice pack")
    path = _voicepack_out_dir(ve.profile_dir_name(doc)) / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="unknown sound file")
    return FileResponse(path, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


class VoicepackPreviewBody(BaseModel):
    group: str
    text: str
    pack: str | None = None


@app.post("/api/voicepack/preview")
async def voicepack_preview(body: VoicepackPreviewBody):
    """Synthesize *text* on the fly with *group*'s voice/rate/pitch/volume,
    for a "how would this sound" check before saving — writes to a scratch
    file that's deleted right after the response is sent, never touches the
    plan or the profile directory."""
    if not body.text.strip():
        return {"error": "text is required"}
    plan_path, doc = _voicepack_doc(body.pack)
    if plan_path is None:
        return doc
    groups = {g["name"]: g for g in doc["group"]}
    if body.group not in groups:
        return {"error": "unknown group"}
    group = next(g for g in doc["group"] if g["name"] == body.group)
    rate = group.get("rate", "+0%")
    pitch = group.get("pitch", "+0Hz")
    volume = group.get("volume", "+0%")

    from tools.generate_voicepack import synthesize

    fd, tmp_path = tempfile.mkstemp(suffix=".mp3", prefix="voicepack-preview-")
    os.close(fd)
    dest = Path(tmp_path)
    try:
        await synthesize(doc["voice"], body.text, rate, pitch, volume, dest, trim=True)
    except Exception as e:
        dest.unlink(missing_ok=True)
        log.warning("Voice-pack preview synth failed: %s", e)
        return {"error": f"synthesis failed: {e}"}
    return FileResponse(
        dest, media_type="audio/mpeg", headers={"Cache-Control": "no-store"},
        background=BackgroundTask(dest.unlink, missing_ok=True),
    )


class VoicepackEntryBody(BaseModel):
    group: str
    key: str
    variants: list[str]
    pack: str | None = None


@app.post("/api/voicepack/entries")
async def voicepack_save_entry(body: VoicepackEntryBody):
    """Add or replace a key's variants: synthesizes every variant file,
    updates the plan (comment-preserving), and prunes any now-stale
    trailing file from a previously longer variant list."""
    key = body.key.strip()
    if body.group == vo.PLAYER_GROUP:
        key = names_mod.normalize(key)
    variants = [v.strip() for v in body.variants if v.strip()]
    if not key:
        return {"error": "key is required"}
    if not variants:
        return {"error": "at least one variant is required"}

    plan_path, doc = _voicepack_doc(body.pack, overlay=body.group == vo.PLAYER_GROUP)
    if plan_path is None:
        return doc
    groups = {g["name"]: g for g in doc["group"]}
    group = groups.get(body.group)
    if group is None:
        return {"error": "unknown group"}
    if "range" in group:
        try:
            key = str(int(key))
        except ValueError:
            return {"error": "key must be a whole number for this group"}

    prosody = ve.entry_prosody(doc, body.group, key)
    out_dir = _voicepack_out_dir(ve.profile_dir_name(doc))
    recorded = voicepack.read_recorded(out_dir)
    result = ve.upsert_entry(doc, body.group, key, variants)

    try:
        await ve.synthesize_entry(doc["voice"], prosody["rate"], prosody["pitch"],
                                   prosody["volume"], out_dir, result["stem"], variants, keep=recorded)
    except Exception as e:
        log.warning("Voice-pack entry synth failed for key=%s: %s", key, e)
        return {"error": f"synthesis failed: {e}"}

    ve.prune_extra_variant_files(out_dir, result["stem"], keep_count=len(variants), recorded=recorded)
    error = _voicepack_save(plan_path, doc, body.group)
    if error:
        return error
    if _audio_engine:
        _audio_engine.invalidate(result["stem"])
    log.info("Voice-pack entry saved: group=%s key=%s variants=%d", body.group, key, len(variants))
    return {"ok": True}


class VoicepackDeleteVariantBody(BaseModel):
    group: str
    key: str
    variant_index: int
    pack: str | None = None


@app.delete("/api/voicepack/entries")
async def voicepack_delete_variant(body: VoicepackDeleteVariantBody):
    """Remove one variant, renumbering the remaining higher-indexed files
    down so none of them silently fall past AudioEngine's gap-stops-the-
    scan cutoff — and keeps the plan's variants list in sync."""
    plan_path, doc = _voicepack_doc(body.pack, overlay=body.group == vo.PLAYER_GROUP)
    if plan_path is None:
        return doc
    out_dir = _voicepack_out_dir(ve.profile_dir_name(doc))
    key = names_mod.normalize(body.key) if body.group == vo.PLAYER_GROUP else body.key
    result = ve.remove_variant(doc, body.group, key, body.variant_index)
    if result is None:
        return {"error": "entry not found"}

    error = _voicepack_save(plan_path, doc, body.group)
    if error:
        return error
    recorded = voicepack.read_recorded(out_dir)
    ve.renumber_after_delete(out_dir, result["stem"], body.variant_index, result["new_count"], recorded)
    voicepack.write_recorded(out_dir, recorded)
    if _audio_engine:
        _audio_engine.invalidate(result["stem"])
    log.info("Voice-pack variant deleted: group=%s key=%s index=%d",
              body.group, body.key, body.variant_index)
    return {"ok": True}


# ── REST: recording a voice pack ──────────────────────────────────────────────

def _recording_ctx(pack: str | None):
    """(doc, out_dir, None) for the pack to record, or (None, None, error answer)."""
    plan_path, doc = _voicepack_doc(pack)
    if plan_path is None:
        return None, None, doc
    return doc, _voicepack_out_dir(ve.profile_dir_name(doc)), None


@app.get("/api/voicepack/recording")
async def voicepack_recording(group: str, pack: str | None = None):
    """The keys of a group for the recording view with their status (recorded, generated, missing), and the counts of
    the whole pack."""
    doc, out_dir, error = _recording_ctx(pack)
    if error:
        return error
    recorded = voicepack.read_recorded(out_dir)
    rows = ve.recording_rows(doc, group, out_dir, recorded)
    if rows is None:
        return {"error": "unknown group"}
    return {"rows": rows, "counts": ve.recording_counts(doc, out_dir, recorded)}


async def _recording_source(request: Request, out_dir: Path, source: str):
    """The sound to edit: the request body, or *source*, a file of the profile folder. (bytes, None) or (None, error)."""
    if source:
        if "/" in source or "\\" in source or ".." in source or not (out_dir / source).is_file():
            return None, {"error": "not a file of this pack"}
        return (out_dir / source).read_bytes(), None
    return await request.body(), None


@app.post("/api/voicepack/recording/edit")
async def voicepack_store_recording(request: Request, name: str = Query(...), pack: str | None = Query(None),
                                    start: float = Query(0), end: float = Query(...), fade_in: float = Query(0),
                                    fade_out: float = Query(0), source: str = Query(""), trim: float = Query(0),
                                    curve_in: float = Query(1), curve_out: float = Query(1), low_cut: bool = Query(False),
                                    noise: str = Query(""), compress: str = Query(""), overwrite: bool = Query(True)):
    """Cut, fade and level a sound and store it as the file *name* of the pack, marked as recorded: an existing variant is
    replaced, the next free index adds one. The sound is the request body (a recording) or *source*, a file of the pack."""
    doc, out_dir, error = _recording_ctx(pack)
    if error:
        return error
    target = ve.recording_target(doc, name, out_dir)
    if isinstance(target, str):
        return {"error": target}
    data, error = await _recording_source(request, out_dir, source)
    if error:
        return error
    result = await asyncio.to_thread(sound_edit_mod.render, data, start, end, fade_in, fade_out, trim, curve_in, curve_out,
                                     low_cut, noise, compress)
    if isinstance(result, str):
        return {"error": result}
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / f"{name}.part"
    tmp.write_bytes(result)
    tmp.replace(out_dir / name)
    recorded = voicepack.read_recorded(out_dir)
    recorded.add(name)
    voicepack.write_recorded(out_dir, recorded)
    if _audio_engine:
        _audio_engine.invalidate(target[0])
        _audio_engine.files_changed()
    log.info("Voice-pack recording stored: pack=%s file=%s (%.2f to %.2f s)", pack, name, start, end)
    return {"ok": True, "file": name}


@app.post("/api/voicepack/recording/preview")
async def voicepack_preview_recording(request: Request, pack: str | None = Query(None), start: float = Query(0),
                                      end: float = Query(...), fade_in: float = Query(0), fade_out: float = Query(0),
                                      source: str = Query(""), trim: float = Query(0), curve_in: float = Query(1),
                                      curve_out: float = Query(1), low_cut: bool = Query(False), noise: str = Query(""),
                                      compress: str = Query("")):
    """As the edit route, to listen to: the first seconds of the selection as mp3, nothing is stored."""
    doc, out_dir, error = _recording_ctx(pack)
    if error:
        return error
    data, error = await _recording_source(request, out_dir, source)
    if error:
        return error
    return await _sound_preview(data, start, end, fade_in, fade_out, trim, curve_in, curve_out, low_cut, noise, compress)


@app.delete("/api/voicepack/recording")
async def voicepack_delete_recording(filename: str, pack: str | None = None):
    """Delete one variant file of a key (recorded or generated); the higher variants move down so that none is left behind
    a gap. The plan is not changed."""
    doc, out_dir, error = _recording_ctx(pack)
    if error:
        return error
    target = ve.recording_target(doc, filename, out_dir)
    if isinstance(target, str):
        return {"error": target}
    if not (out_dir / filename).is_file():
        return {"error": "not a file of this pack"}
    recorded = voicepack.read_recorded(out_dir)
    ve.renumber_after_delete(out_dir, target[0], target[1], 0, recorded)
    voicepack.write_recorded(out_dir, recorded)
    if _audio_engine:
        _audio_engine.invalidate(target[0])
        _audio_engine.files_changed()
    log.info("Voice-pack file deleted: pack=%s file=%s", pack, filename)
    return {"ok": True}


class VoicepackCopyBody(BaseModel):
    source: str
    name: str


@app.post("/api/voicepack/packs/copy")
async def voicepack_copy_pack(body: VoicepackCopyBody):
    """Copy a plan as a new pack for recordings: the keys and the texts to read, a folder of its own for the files. The copy
    lives next to config.toml, never in the tracked plans."""
    name = body.name.strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", name):
        return {"error": "the name must be 2 to 32 letters, digits and _ and start with a letter"}
    own = _own_plans_dir()
    if own is None:
        return {"error": "no config file, so no place for the copy"}
    if name in _voicepack_plans():
        return {"error": "a pack with this name exists already"}
    source = _voicepack_plan_path(body.source)
    if source is None:
        return {"error": "unknown voice pack"}
    text = re.sub(r"^profile\s*=.*\n", "", source.read_text(encoding="utf-8"), flags=re.M)
    text, n = re.subn(r"^(voice\s*=.*)$", lambda m: f'{m.group(1)}\nprofile = "{name}"', text, count=1, flags=re.M)
    if not n:
        return {"error": "the plan has no voice"}
    own.mkdir(parents=True, exist_ok=True)
    (own / f"{name}.toml").write_text(text, encoding="utf-8")
    log.info("Voice-pack plan copied: %s to %s", body.source, name)
    return {"ok": True, "name": name}


# ── REST: checkout training ───────────────────────────────────────────────────

class CheckoutTrainingStartBody(BaseModel):
    player: PlayerName
    range: str | None = None       # low (2 to 40), mid (41 to 100), high (101 to 170) or all
    low: int = 2                   # used when no named range is given
    high: int = 170
    attempts: int = 10
    show_route: bool = False


@app.post("/api/checkout-training/start")
async def co_start(body: CheckoutTrainingStartBody):
    log.debug("Checkout Training start requested: player=%s range=%s attempts=%s", body.player, body.range, body.attempts)
    if not _co_ctrl:
        return {"error": "no checkout training controller"}
    if _online and _online.active:
        return {"error": "an online match is open, leave it first"}
    if (error := _x01_guard()):
        return error
    for ctrl, message in ((_elim_ctrl, "an Elimination game is running, cancel it first"),
                          (_tb_ctrl, "a Target Battle is running, cancel it first"),
                          (_killer_ctrl, "a Killer game is running, cancel it first"),
                          (_ft_ctrl, "a Field Training run is open, cancel it first"),
                          (_bb_ctrl, "a Black Belt run is open, cancel it first"),
                          (_wu_ctrl, "a Warm-up run is open, cancel it first")):
        if ctrl and ctrl.active:
            return {"error": message}
    if body.range is not None and body.range not in CHECKOUT_RANGES:
        return {"error": "range must be low, mid, high or all"}
    low, high = CHECKOUT_RANGES[body.range] if body.range else (body.low, body.high)
    try:
        _co_ctrl.start(body.player, low=low, high=high, attempts=body.attempts, show_route=body.show_route)
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True}


@app.post("/api/checkout-training/stop")
async def co_stop():
    log.debug("Checkout Training stop requested")
    if _co_ctrl:
        _co_ctrl.stop()
    return {"ok": True}


@app.post("/api/checkout-training/finish")
async def co_finish():
    """End the run early and keep the attempts so far; a run without a finished attempt is dropped."""
    log.debug("Checkout Training finish requested")
    if not _co_ctrl:
        return {"error": "no checkout training controller"}
    if not _co_ctrl.finish_early():
        _co_ctrl.stop()
    return {"ok": True}


@app.post("/api/checkout-training/undo")
async def co_undo():
    log.debug("Checkout Training undo requested")
    if not (_co_ctrl and _co_ctrl.game):
        return {"error": "no active or finished run"}
    if not _co_ctrl.game.undo():
        return {"error": "nothing to undo"}
    return {"ok": True}


@app.post("/api/checkout-training/next")
async def co_next():
    """End the turn by hand, like pulling the darts from the board."""
    if not (_co_ctrl and _co_ctrl.game):
        return {"error": "no active game"}
    if not _co_ctrl.next_turn():
        return {"error": "no turn to end"}
    return {"ok": True}


@app.post("/api/checkout-training/correct-dart")
async def co_correct_dart(body: CorrectDartBody):
    log.debug("Checkout Training correct-dart requested: dart=%s field=%s", body.dart, body.field)
    if body.dart not in (1, 2, 3):
        return {"error": "dart must be 1, 2, or 3"}
    old = _turn_throw(_co_ctrl, body.dart - 1)
    if _co_ctrl and _co_ctrl.game:
        _co_ctrl.game.correct_current_dart(body.dart - 1, body.field, body.point)
    _move_board_dart(_board_index(_co_ctrl, body.dart - 1), body.field, body.point)
    _label_correction(old, body.field, body.point)
    return {"ok": True}


# The pure side of the trainer, for the route quiz and the setup shots (no darts, also on a phone).

_FIELD_PATTERN = "^(S([1-9]|1[0-9]|20)|D([1-9]|1[0-9]|20)|T([1-9]|1[0-9]|20)|25|50|0)$"


@app.get("/api/checkout/random")
async def checkout_random(low: int = Query(2, ge=2, le=170), high: int = Query(170, ge=2, le=170),
                          avoid: int | None = None):
    """A finishable score from low to high, not *avoid* if another is left."""
    try:
        score = co_routes.draw(low, high, avoid=(avoid,) if avoid else ())
    except ValueError as e:
        return {"error": str(e)}
    return {"score": score}


@app.get("/api/checkout/route")
async def checkout_route(score: int = Query(..., ge=1, le=999)):
    """The standard route of a score, how many darts it takes at the least and which first darts are valid."""
    return {"score": score, "finishable": co_routes.finishable(score), "route": co_routes.standard_route(score),
            "darts": co_routes.darts_to_finish(score), "first_darts": co_routes.valid_first_darts(score)}


class CheckoutJudgeBody(BaseModel):
    score: int
    field: str = Field(pattern=_FIELD_PATTERN)


@app.post("/api/checkout/judge")
async def checkout_judge(body: CheckoutJudgeBody):
    """Route quiz: how a first dart at a score is rated, "standard", "valid" or "invalid"."""
    if not co_routes.finishable(body.score):
        return {"error": "that score cannot be finished with three darts"}
    return {"verdict": co_routes.judge_first_dart(body.score, body.field), "route": co_routes.standard_route(body.score)}


class CheckoutSetupBody(BaseModel):
    score: int
    fields: list[str] = Field(max_length=3)


@app.post("/api/checkout/setup")
async def checkout_setup(body: CheckoutSetupBody):
    """Setup shots: what is left of a score after the darts, and what that rest allows."""
    if any(not re.match(_FIELD_PATTERN, f) for f in body.fields):
        return {"error": "unknown field"}
    after = co_routes.after_darts(body.score, body.fields)
    left = 3 - len(body.fields)
    allowed = None
    if after["state"] == "open" and left > 0:
        allowed = co_routes.darts_to_finish(after["rest"], left)
    return {**after, "darts_left": left, "darts_to_finish": allowed,
            "route": co_routes.standard_route(after["rest"]) if allowed else None,
            "best_first": co_routes.standard_route(body.score)}


# ── REST: achievement sounds ─────────────────────────────────────────────────

def assigned_achievement_sounds(achievement_id: str) -> list:
    """The files assigned to an achievement in `config.toml` that exist, for the unlock sound. Read
    from the file each time, so a change on the page takes effect without a restart."""
    if not (_config_path and _audio_engine):
        return []
    own = ach_sounds.files_for(_audio_engine, cfg_mod.load(_config_path), achievement_id)
    if own or not _shared or _audio_engine.variants(f"achievement_{achievement_id}"):
        return own
    return _shared.achievement_files(achievement_id)         # a sound of the circle, only where there is none of your own


def _admin_locked():
    """The admin area opens like the Dev tab: `[dev] enabled`, or the version-number tap."""
    if not _dev_enabled():
        return {"error": "locked: unlock the Dev tab first"}
    if not (_config_path and _audio_engine):
        return {"error": "no config file or sound directory"}
    return None


@app.get("/api/admin/achievement-sounds")
async def admin_achievement_sounds():
    locked = _admin_locked()
    if locked:
        return locked
    result = ach_sounds.overview(_audio_engine, cfg_mod.load(_config_path), ach_mod.ACHIEVEMENTS)
    if _shared:
        for a in result["achievements"]:
            if a["plays_now"]["source"] != "assigned":
                a["shared"] = _shared.achievement_shared(a["id"]) if a["plays_now"]["source"] != "id" else None
                if a["shared"]:
                    a["plays_now"] = {"source": "circle", "files": a["shared"]["files"]}
    result["share"] = bool(_circle and _circle.status().get("share_achievement_sounds"))
    return result


@app.post("/api/admin/achievement-sounds/{achievement_id}/adopt")
async def admin_adopt_achievement_sounds(achievement_id: str):
    """Make the shared sound of an achievement (from another site of the circle) your own assignment: it stays when the
    other site changes or takes its sound back."""
    locked = _admin_locked()
    if locked:
        return locked
    if achievement_id not in ach_mod.BY_ID:
        return {"error": "unknown achievement"}
    shared = _shared.achievement_shared(achievement_id) if _shared else None
    if not shared:
        return {"error": "no shared sound for this achievement"}
    if ach_sounds.assignments(cfg_mod.load(_config_path)).get(achievement_id):
        return {"error": "this achievement has a sound of its own already"}
    stored = ach_sounds.set_assignment(_config_path, achievement_id, shared["files"])
    log.info("Achievement sound taken over from the circle: %s -> %s", achievement_id, stored)
    return {"ok": True, "assigned": stored}


class AchievementSoundsBody(BaseModel):
    files: list[str] = []      # an empty list clears the assignment


@app.put("/api/admin/achievement-sounds/{achievement_id}")
async def admin_set_achievement_sounds(achievement_id: str, body: AchievementSoundsBody):
    locked = _admin_locked()
    if locked:
        return locked
    if achievement_id not in ach_mod.BY_ID:
        return {"error": "unknown achievement"}
    unknown = [f for f in body.files if not ach_sounds.playable(_audio_engine, f)]
    if unknown:
        return {"error": f"not a sound of the achievements folder: {', '.join(unknown)}"}
    stored = ach_sounds.set_assignment(_config_path, achievement_id, list(dict.fromkeys(body.files)))
    log.info("Achievement sound set: %s -> %s", achievement_id, stored)
    if _circle:
        _circle.wake()
    return {"ok": True, "assigned": stored}


class RenameSoundBody(BaseModel):
    name: str


@app.patch("/api/admin/achievement-sounds/files/{filename}")
async def admin_rename_achievement_sound(filename: str, body: RenameSoundBody):
    """Rename a file of the achievements folder, also in the assignments that use it."""
    locked = _admin_locked()
    if locked:
        return locked
    problem = ach_sounds.rename_file(_audio_engine, _config_path, filename, body.name)
    if problem:
        return {"error": problem}
    log.info("Achievement sound renamed: %s -> %s", filename, body.name)
    return {"ok": True, "file": body.name}


@app.delete("/api/admin/achievement-sounds/files/{filename}")
async def admin_delete_achievement_sound(filename: str):
    """Delete a file of the achievements folder and take it out of the assignments."""
    locked = _admin_locked()
    if locked:
        return locked
    problem = ach_sounds.delete_file(_audio_engine, _config_path, filename)
    if problem:
        return {"error": problem}
    log.info("Achievement sound deleted: %s", filename)
    return {"ok": True}


@app.post("/api/admin/achievement-sounds/edit")
async def admin_edit_achievement_sound(request: Request, name: str = Query(...), start: float = Query(0),
                                       end: float = Query(...), fade_in: float = Query(0), fade_out: float = Query(0),
                                       source: str = Query(""), overwrite: bool = Query(False), trim: float = Query(0), curve_in: float = Query(1),
                           curve_out: float = Query(1), low_cut: bool = Query(False), noise: str = Query(""),
                           compress: str = Query("")):
    """Cut, fade and level a sound into the achievements folder. The source is the request body (any audio file) or
    `source`, a file of the folder. `low_cut`, `noise` and `compress` are the optional effects of sound_edit."""
    locked = _admin_locked()
    if locked:
        return locked
    data = await request.body()
    if source:
        if not ach_sounds.playable(_audio_engine, source):
            return {"error": "not a sound of the achievements folder"}
        data = (ach_sounds.sound_dir(_audio_engine) / source).read_bytes()
    problem = await asyncio.to_thread(ach_sounds.save_edit, _audio_engine, name, data, start, end, fade_in, fade_out,
                                      overwrite, trim, curve_in, curve_out, low_cut, noise, compress)
    if problem:
        return {"error": problem}
    log.info("Achievement sound edited: %s (%.2f to %.2f s)", name, start, end)
    return {"ok": True, "file": name}


@app.post("/api/admin/achievement-sounds/preview")
async def admin_preview_achievement_sound(request: Request, start: float = Query(0), end: float = Query(...),
                                          fade_in: float = Query(0), fade_out: float = Query(0), source: str = Query(""),
                                          trim: float = Query(0), curve_in: float = Query(1), curve_out: float = Query(1),
                                          low_cut: bool = Query(False), noise: str = Query(""), compress: str = Query("")):
    """As the edit route, to listen to: the first seconds of the selection as mp3, nothing is stored."""
    locked = _admin_locked()
    if locked:
        return locked
    data = await request.body()
    if source:
        if not ach_sounds.playable(_audio_engine, source):
            return {"error": "not a sound of the achievements folder"}
        data = (ach_sounds.sound_dir(_audio_engine) / source).read_bytes()
    return await _sound_preview(data, start, end, fade_in, fade_out, trim, curve_in, curve_out, low_cut, noise, compress)


@app.post("/api/admin/achievement-sounds/upload")
async def admin_upload_achievement_sound(request: Request, name: str = Query(...)):
    """Upload an mp3 into the achievements folder; the file is the request body."""
    locked = _admin_locked()
    if locked:
        return locked
    data = await request.body()
    problem = ach_sounds.save_upload(_audio_engine, name, data)
    if problem:
        return {"error": problem}
    log.info("Achievement sound uploaded: %s (%d bytes)", name, len(data))
    return {"ok": True, "file": name}


# ── The groups of the API description (/docs) ─────────────────────────────────

# The groups in the order of the page, with what they hold: a path belongs to the group with the prefix that fits it (whole path
# segments), a path that fits none is in "Other", and a test fails for it, so a new area gets its group.
_API_GROUPS = [
    ("Scenes", "Scenes and their sound library. The graph of a scene is described in SCENES.md.", ("/api/scenes", "/api/sound")),
    ("X01", "The X01 game.", ("/api/x01",)),
    ("Elimination", "The Elimination game.", ("/api/elimination",)),
    ("Killer", "The Killer game.", ("/api/killer",)),
    ("Target Battle", "The Target Battle game.", ("/api/target-battle",)),
    ("Field Training", "The Field Training drill.", ("/api/field-training",)),
    ("Black Belt", "The Black Belt drill.", ("/api/black-belt",)),
    ("Checkout", "The Checkout trainer and the checkout routes.", ("/api/checkout", "/api/checkout-training")),
    ("Warm-up", "The Warm-up drill.", ("/api/warm-up",)),
    ("Tournament", "X01 tournaments.", ("/api/tournament",)),
    ("Resume", "Offers to resume an interrupted match.", ("/api/resume",)),
    ("Players", "Players, their profiles and name sounds.", ("/api/players",)),
    ("Stats", "Statistics, the leaderboard and achievements.", ("/api/stats", "/api/leaderboard", "/api/achievements")),
    ("Voice pack", "The voice packs of the caller: plans, generating, recording.", ("/api/voicepack", "/api/voice-packs")),
    ("Voice chat", "Voice chat channels of the circle.", ("/api/voice",)),
    ("Circle", "The sync with the circle of friends.", ("/api/circle",)),
    ("Locations", "This installation as a location at the relay: identity, invitations, links, and its account at Breakfast Cloud.", ("/api/locations", "/api/cloud")),
    ("Online", "Online matches through the relay.", ("/api/online",)),
    ("Control and state", "The state of the game and the board, control actions and the settings in `config.toml`.",
     ("/api/control", "/api/state", "/api/health", "/api/config", "/api/board-address", "/api/web-port", "/api/delete-guard")),
    ("Stream Deck", "The keys of a Stream Deck at the board: layout, pictures, previews.", ("/api/streamdeck",)),
    ("Dart detection", "The dart detection from the board cameras: status, board model, settings, labels, frames.", ("/api/detection",)),
    ("Admin", "The admin area, the dev tools, usage reports and updates.", ("/api/admin", "/api/dev", "/api/telemetry", "/api/updates")),
    ("UI", "Appearance, language and the pages themselves.", ("/api/appearance", "/api/language", "/api/joke", "/api/changelog", "/audio", "/")),
]


def api_group(path: str) -> str:
    for name, _, prefixes in _API_GROUPS:
        if any(path == p or (p != "/" and path.startswith(p + "/")) for p in prefixes):
            return name
    return "Other"


def _openapi():
    """The description of the API with the routes in groups (a tag for each), so /docs is not one list of 190 routes."""
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(title=app.title, version=__version__, description=app.description, routes=app.routes)
    used = set()
    for path, operations in schema["paths"].items():
        for operation in operations.values():
            operation["tags"] = [api_group(path)]
            used.add(operation["tags"][0])
    schema["tags"] = [{"name": n, "description": d} for n, d, _ in _API_GROUPS if n in used]
    if "Other" in used:
        schema["tags"].append({"name": "Other", "description": "Not sorted into a group yet."})
    app.openapi_schema = schema
    return schema


app.openapi = _openapi


# ── REST: scenes ──────────────────────────────────────────────────────────────

_SCENE_SAMPLE = {"score": 180, "remaining": 100, "leg": 1, "target": 60, "lives": 2, "next": 61, "freipass": 0, "margin": 60,
                 "close": 0, "preview": 1, "last": 0, "announce": 1, "change": 1, "total": 1, "checkout": 0,
                 "combo": "t20t20t20", "bracket": 150, "number": 20, "multiplier": 3, "points": 60, "dart": 1, "miss": 0,
                 "id": "bullseye", "tier": 1, "difficulty": 2, "secret": 0, "first": 1,
                 "turn_points": 60, "dart1_points": 60, "dart2_points": 0, "round": 1, "final": 0}


_SCENE_EXAMPLE = {"nodes": [{"id": "t", "type": "trigger", "event": "x01.turn_start", "x": 40, "y": 40},
                            {"id": "c", "type": "condition", "kind": "chance", "percent": 5, "x": 40, "y": 160},
                            {"id": "s", "type": "action", "kind": "sound", "files": [{"file": "o-curva.mp3", "weight": 1}],
                             "channel": "ambient", "x": 40, "y": 280}],
                  "edges": [{"from": "t", "to": "c"}, {"from": "c", "to": "s"}]}


class SceneBody(BaseModel):
    name: str = Field("", description="The name of the scene, up to 80 characters.")
    enabled: bool = Field(True, description="Whether the scene runs.")
    graph: dict = Field({}, description="`{nodes: [...], edges: [...]}`: triggers, conditions and actions with the edges between them. "
                        "Every node kind, field, fact and limit is described in SCENES.md.", examples=[_SCENE_EXAMPLE])
    shared: bool | None = Field(None, description="Share the scene with the circle of friends; left out, the sharing stays as it is.")


class SceneOrderBody(BaseModel):
    ids: list[int] = []


class VoiceCheckBody(BaseModel):
    id: int | None = None
    graph: dict = {}


def _scene_list() -> list:
    return _scene_engine.scenes() if _scene_engine else []


@app.get("/api/scenes")
async def get_scenes():
    """The scenes, the events and building blocks the editor offers, and the sound library."""
    return {
        "available": _scene_engine is not None,
        "scenes": [{**s, "problems": _shared.problems(s["graph"])} if s.get("source") and _shared else s for s in _scene_list()],
        "events": {k: {"label": v["label"], "game": v["game"], "fields": v["fields"]}
                   for k, v in scenes_mod.EVENTS.items()},
        "operators": list(scenes_mod.OPERATORS),
        "animations": list(scenes_mod.ANIMATIONS),
        "call_keys": [*scenes_default_mod.TOKENS, *scenes_default_mod.CALL_KEYS],
        "achievements": [{"id": a.id, "name": a.names.get("en") or a.id, "tiers": len(a.tiers) if a.tiers else 1}
                         for a in ach_mod.ACHIEVEMENTS],
        "sounds": scene_sounds.overview(_audio_engine, _scene_list()),
    }


def _scene_ref(ref: str):
    """The id of a scene of the user (a number) or the slug of a default scene, None when it is neither."""
    if ref.isdigit():
        return int(ref)
    return ref if ref in scenes_default_mod.BY_SLUG else None


def _save_scene(ref, body: SceneBody):
    if not _scene_engine:
        return {"error": "scenes are not available"}
    data = scenes_mod.clean_scene(body.model_dump())
    current = _scene_engine.find(ref) if ref is not None else None
    if current and current.get("source"):
        # the copy of a scene of another site is read-only: only switching it on or off is taken
        data = {"name": current["name"], "enabled": data["enabled"], "graph": current["graph"]}
    elif body.shared is not None and not isinstance(ref, str):
        data["shared"] = body.shared
    saved = _scene_engine.save(ref, data)
    if saved is None:
        return {"error": "unknown scene"}
    if _circle and (data.get("shared") is not None or (current and current.get("shared"))):
        _circle.wake()
    return {"ok": True, "id": saved}


@app.post("/api/scenes")
async def create_scene(body: SceneBody):
    return _save_scene(None, body)


@app.post("/api/scenes/order")
async def order_scenes(body: SceneOrderBody):
    """Put the scenes of the user in this order (the first one that plays on the voice channel at a moment takes the slot)."""
    if not _scene_engine:
        return {"error": "scenes are not available"}
    _scene_engine.reorder(body.ids)
    return {"ok": True}


@app.post("/api/scenes/voice-check")
async def check_voice_slot(body: VoiceCheckBody):
    """The earlier scenes of the user that take the voice slot before this scene (`id`, None when it is not saved yet) with
    this graph: [{scene, name, event, level}], level `note` or `warning` (the earlier scene always takes it)."""
    if not _scene_engine:
        return {"overridden_by": []}
    graph = scenes_mod.clean_graph(body.graph)
    return {"overridden_by": scene_slot.overridden_by(_scene_engine.scenes(), body.id, graph)}


@app.put("/api/scenes/{ref}")
async def update_scene(ref: str, body: SceneBody):
    ref = _scene_ref(ref)
    return _save_scene(ref, body) if ref is not None else {"error": "unknown scene"}


@app.delete("/api/scenes/{ref}")
async def delete_scene(ref: str):
    """Delete a scene of the user; for a default scene this takes an edited copy away (a reset)."""
    ref = _scene_ref(ref)
    if not _scene_engine or ref is None or not _scene_engine.delete(ref):
        return {"error": "unknown scene"}
    return {"ok": True}


@app.post("/api/scenes/{ref}/copy")
async def copy_scene(ref: str):
    """Make a scene of your own from a copy of another site's scene (or from any scene): same steps, not shared, switched off
    until you check it. The sounds of a copy are in the library already."""
    ref = _scene_ref(ref)
    scene = _scene_engine.find(ref) if _scene_engine and ref is not None else None
    if not scene:
        return {"error": "unknown scene"}
    name = scenes_mod.clean_scene({"name": f"{scene['name']} (copy)"})["name"]
    saved = _scene_engine.save(None, {"name": name, "enabled": False, "graph": scene["graph"]})
    return {"ok": True, "id": saved}


@app.post("/api/scenes/{ref}/test")
async def test_scene(ref: str):
    """Run a scene once for each of its triggers with sample values, whether it is switched on or not. It is heard
    and seen on the connected views."""
    ref = _scene_ref(ref)
    scene = _scene_engine.find(ref) if _scene_engine and ref is not None else None
    if not scene:
        return {"error": "unknown scene"}
    trace = []
    for node in scene["graph"]["nodes"]:
        if node["type"] == "trigger":
            _scene_engine.fire(node["event"], {"player": "test", **_SCENE_SAMPLE}, only=scene["id"], trace=trace)
    return {"ok": True, "trace": trace}


@app.get("/api/scenes/audio-clients")
async def scene_audio_clients():
    """How many audio pages (the /audio page, the TV views with sound) are connected: the Scenes page checks it
    before a test, so a sound is not played twice."""
    return {"count": audio_client_count()}


@app.get("/api/scenes/sounds")
async def list_scene_sounds():
    """The sound library alone, without scenes: `{sounds: [{name, size, used_by}]}`, `used_by` the names of the scenes that play
    the file. Empty without a sound directory."""
    return {"sounds": scene_sounds.overview(_audio_engine, _scene_list())}


@app.post("/api/scenes/sounds/upload")
async def upload_scene_sound(request: Request, name: str = Query(...)):
    """Upload an mp3 into the sound library; the file is the request body."""
    data = await request.body()
    problem = scene_sounds.save_upload(_audio_engine, name, data)
    if problem:
        return {"error": problem}
    log.info("Scene sound uploaded: %s (%d bytes)", name, len(data))
    return {"ok": True, "file": name}


@app.post("/api/scenes/sounds/edit")
async def edit_scene_sound(request: Request, name: str = Query(...), start: float = Query(0), end: float = Query(...),
                           fade_in: float = Query(0), fade_out: float = Query(0), source: str = Query(""),
                           overwrite: bool = Query(False), trim: float = Query(0), curve_in: float = Query(1),
                           curve_out: float = Query(1), low_cut: bool = Query(False), noise: str = Query(""),
                           compress: str = Query("")):
    """Cut, fade and level a sound into the library under *name*. The source is the request body (any audio file) or
    `source`, a file of the library. `low_cut`, `noise` and `compress` are the optional effects of sound_edit."""
    data = await request.body()
    if source:
        path = scene_sounds.folder(_audio_engine)
        if source not in scene_sounds.files(_audio_engine) or path is None:
            return {"error": "not a sound of the library"}
        data = (path / source).read_bytes()
    problem = await asyncio.to_thread(scene_sounds.save_edit, _audio_engine, name, data, start, end, fade_in, fade_out,
                                      overwrite, trim, curve_in, curve_out, low_cut, noise, compress)
    if problem:
        return {"error": problem}
    log.info("Scene sound edited: %s (%.2f to %.2f s)", name, start, end)
    return {"ok": True, "file": name}


async def _sound_preview(data, start, end, fade_in, fade_out, trim, curve_in, curve_out, low_cut, noise, compress):
    """The first seconds of an edited sound as audio, or {error}: for "Listen with effects", the browser cannot play the
    filters of ffmpeg."""
    result = await asyncio.to_thread(sound_edit_mod.preview, data, start, end, fade_in, fade_out, trim, curve_in, curve_out,
                                     low_cut, noise, compress)
    if isinstance(result, str):
        return {"error": result}
    return Response(content=result, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/scenes/sounds/preview")
async def preview_scene_sound(request: Request, start: float = Query(0), end: float = Query(...), fade_in: float = Query(0),
                              fade_out: float = Query(0), source: str = Query(""), trim: float = Query(0),
                              curve_in: float = Query(1), curve_out: float = Query(1), low_cut: bool = Query(False),
                              noise: str = Query(""), compress: str = Query("")):
    """As the edit route, to listen to: the first seconds of the selection as mp3, nothing is stored."""
    data = await request.body()
    if source:
        path = scene_sounds.folder(_audio_engine)
        if source not in scene_sounds.files(_audio_engine) or path is None:
            return {"error": "not a sound of the library"}
        data = (path / source).read_bytes()
    return await _sound_preview(data, start, end, fade_in, fade_out, trim, curve_in, curve_out, low_cut, noise, compress)


class SpeechBody(BaseModel):
    text: str = ""
    pack: str = ""           # the voice: the name of a voice-pack plan, see /api/voicepack/packs
    rate: int = 0            # percent, -50 to 100
    pitch: int = 0           # Hz, -50 to 50
    name: str = ""
    overwrite: bool = False


def _speech_voice(pack: str):
    """The voice of the plan *pack* (edge-tts name), None for a pack that does not exist."""
    path = _voicepack_plans().get(pack)
    if path is None:
        return None
    with open(path, "rb") as f:
        return tomllib.load(f)["voice"]


@app.post("/api/scenes/sounds/speech/preview")
async def preview_scene_speech(body: SpeechBody):
    """The text spoken by a voice of the voice-pack plans, as mp3 for listening. Nothing is stored."""
    voice = _speech_voice(body.pack)
    problem = "unknown voice" if voice is None else scene_sounds.speech_problem(body.text, body.rate, body.pitch)
    if problem:
        return {"error": problem}
    result = await scene_sounds.speak(voice, body.text, body.rate, body.pitch)
    if isinstance(result, str):
        return {"error": result}
    return Response(content=result, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/scenes/sounds/speech")
async def create_scene_speech(body: SpeechBody):
    """Speak the text and store it as a file of the sound library (made once, playing it needs no internet)."""
    voice = _speech_voice(body.pack)
    problem = ("unknown voice" if voice is None else scene_sounds.speech_problem(body.text, body.rate, body.pitch)
               or scene_sounds.name_problem(_audio_engine, body.name, body.overwrite))
    if problem:
        return {"error": problem}
    result = await scene_sounds.speak(voice, body.text, body.rate, body.pitch)
    if isinstance(result, str):
        return {"error": result}
    problem = scene_sounds.save_upload(_audio_engine, body.name, result, body.overwrite)
    if problem:
        return {"error": problem}
    log.info("Scene speech created: %s", body.name)
    return {"ok": True, "file": body.name}


class SoundRenameBody(BaseModel):
    name: str = ""


@app.post("/api/scenes/sounds/{filename}/rename")
async def rename_scene_sound(filename: str, body: SoundRenameBody):
    problem = scene_sounds.rename_file(_audio_engine, _scene_engine, filename, body.name)
    if problem:
        return {"error": problem}
    if _stats_db:
        _stats_db.rename_player_sound_file(filename, body.name)
    log.info("Scene sound renamed: %s to %s", filename, body.name)
    return {"ok": True, "file": body.name}


@app.delete("/api/scenes/sounds/{filename}")
async def delete_scene_sound(filename: str):
    problem = scene_sounds.delete_file(_audio_engine, filename)
    if problem:
        return {"error": problem}
    log.info("Scene sound deleted: %s", filename)
    return {"ok": True}


# ── REST: dev demo ────────────────────────────────────────────────────────────

# In-memory only — never written to config.toml, so it always resets to
# False on the next process restart (the Android "tap the version number"
# pattern: unlocked for this running instance only, never persisted).
_dev_unlocked = False


def _dev_enabled(raw: dict | None = None) -> bool:
    if _dev_unlocked:
        return True
    if raw is None:
        if not _config_path:
            return False
        raw = cfg_mod.load(_config_path)
    return bool(raw.get("dev", {}).get("enabled", False))


@app.post("/api/dev/unlock")
async def dev_unlock():
    """Runtime-only Dev-tab unlock, triggered by repeatedly tapping the
    version number in the Home footer — no config.toml write, so it's gone
    again the next time the process restarts."""
    global _dev_unlocked
    _dev_unlocked = True
    log.info("Dev tab unlocked for this run (version-number tap)")
    return {"unlocked": True}


@app.get("/api/dev/achievements")
async def dev_achievements():
    """Every achievement with its condition, for the list in the Dev tab (secret ones included, so it opens like the Dev tab)."""
    if not _dev_enabled():
        return {"error": "locked: unlock the Dev tab first"}
    return {"achievements": [
        {"id": a.id, "mode": a.mode, "difficulty": a.difficulty, "names": a.names, "descriptions": a.descriptions,
         "applies": a.game_modes, "hidden": a.hidden, "label": a.label, "motif": a.motif or a.id, "tiers": list(a.tiers) if a.tiers else None,
         "peak": a.peak, "practice": a.practice, "live": a.live}
        for a in ach_mod.ACHIEVEMENTS]}


@app.post("/api/dev/demo/x01")
async def dev_demo_x01():
    log.debug("X01 demo requested")
    if not _dev_enabled():
        return {"started": False, "error": "[dev] not enabled in config"}
    if not _dev_demo:
        return {"started": False, "error": "demo unavailable"}
    started, error = _dev_demo.start_x01()
    if started:
        push()
    return {"started": started, "error": error}


@app.post("/api/dev/demo/elimination")
async def dev_demo_elimination():
    log.debug("Elimination demo requested")
    if not _dev_enabled():
        return {"started": False, "error": "[dev] not enabled in config"}
    if not _dev_demo:
        return {"started": False, "error": "demo unavailable"}
    started, error = _dev_demo.start_elimination()
    if started:
        push()
    return {"started": started, "error": error}


# ── REST: self-update ────────────────────────────────────────────────────────

# `updater` is the compose service name — only resolvable over the
# compose-internal network the two containers share, see docker-compose.yml.
_UPDATER_URL = os.environ.get("BREAKFAST_UPDATER_URL", "http://updater:8090")


def _updater_get(path: str) -> dict:
    r = requests.get(f"{_UPDATER_URL}{path}", timeout=10)
    r.raise_for_status()
    return r.json()


def _updater_post(path: str, body: dict | None = None) -> dict:
    r = requests.post(f"{_UPDATER_URL}{path}", json=body, timeout=10)
    r.raise_for_status()
    return r.json()


def update_check() -> dict:
    """What the newest release is: {current, latest, update_available}, or {error}."""
    if frozen.is_frozen():
        return self_update.check(__version__)
    try:
        return _updater_get("/check")
    except Exception as e:
        log.warning("Updater unreachable on /check: %s", e)
        return {"error": f"updater unreachable: {e}"}


def start_circle_sync():
    """The sync with the circle of friends runs in the background, see circle_sync.py."""
    if _circle:
        _circle.start()


def start_streamdeck():
    """Keep a Stream Deck at the board in step with the board status when `[streamdeck] enabled` is set."""
    if _streamdeck:
        _streamdeck.start()


def _streamdeck_snapshot():
    return {**_streamdeck.snapshot(), "routes": _action_routes()}


@app.get("/api/streamdeck")
async def streamdeck_get():
    if not _streamdeck:
        return {"error": "Stream Deck not available"}
    return _streamdeck_snapshot()


@app.post("/api/streamdeck/preview")
async def streamdeck_preview(body: dict):
    """A key that is still being edited, drawn the way the device draws it, for the design editor."""
    if not _streamdeck:
        raise HTTPException(status_code=404)
    try:
        png = _streamdeck.preview_entry(body)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


class StreamDeckBody(BaseModel):
    enabled: bool | None = None
    brightness: int | None = None
    keys: list[dict] | None = None
    actions: list[dict] | None = None
    overrides: list[dict] | None = None
    folders: list[dict] | None = None


@app.put("/api/streamdeck")
async def streamdeck_put(body: StreamDeckBody):
    if not _streamdeck:
        return {"error": "Stream Deck not available"}
    try:
        _streamdeck.update(**body.model_dump(exclude_unset=True))
    except ValueError as e:
        return {"error": str(e)}
    return _streamdeck_snapshot()


@app.post("/api/streamdeck/default")
async def streamdeck_default():
    """Replace the keys by those of the layout that comes with Breakfast."""
    if not _streamdeck:
        return {"error": "Stream Deck not available"}
    _streamdeck.load_default()
    return _streamdeck_snapshot()


@app.get("/api/streamdeck/images/{name}")
async def streamdeck_image(name: str):
    if not _streamdeck or not streamdeck_mod.IMAGE_NAME.match(name):
        raise HTTPException(status_code=404)
    path = _streamdeck.image_path(name)
    if not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path)


@app.post("/api/streamdeck/images")
async def streamdeck_image_upload(request: Request, name: str = Query(...)):
    """Upload a picture for the keys; the file is the request body."""
    if not _streamdeck:
        return {"error": "Stream Deck not available"}
    data = await request.body()
    try:
        _streamdeck.save_image(name, data)
    except ValueError as e:
        return {"error": str(e)}
    log.info("Stream Deck image uploaded: %s (%d bytes)", name, len(data))
    return {"ok": True, "file": name}


@app.delete("/api/streamdeck/images/{name}")
async def streamdeck_image_delete(name: str):
    if not _streamdeck:
        return {"error": "Stream Deck not available"}
    try:
        _streamdeck.delete_image(name)
    except ValueError as e:
        return {"error": str(e)}
    return _streamdeck_snapshot()


@app.get("/api/streamdeck/key/{key}.png")
async def streamdeck_key_png(key: int, folder: str = "", page: int = 0):
    """A configured key as the device shows it now, for the preview in the Stream Deck tab."""
    png = _streamdeck.preview(key, folder or None, page) if _streamdeck else None
    if png is None:
        raise HTTPException(status_code=404)
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


def start_update_check():
    """Look for a newer release by itself, see update_check.py."""
    global _update_checker
    _update_checker = UpdateChecker(update_check, _config_path, on_change=push, install=install_update,
                                    busy=lambda: _running_game() is not None)
    _update_checker.start()


@app.get("/api/updates/check")
async def updates_check():
    log.debug("Update check requested")
    return await asyncio.to_thread(update_check)


def install_update() -> dict:
    """Start the update: the standalone build does it itself, else the updater service."""
    if frozen.is_frozen():
        return self_update.apply(__version__, db_path=_stats_db.path if _stats_db else None)
    return _updater_post("/apply")


@app.post("/api/updates/apply")
async def updates_apply():
    log.info("Update apply requested via UI")
    try:
        return await asyncio.to_thread(install_update)
    except Exception as e:
        log.warning("Updater unreachable on /apply: %s", e)
        return {"error": f"updater unreachable: {e}"}


@app.get("/api/updates/backup")
async def updates_backup():
    """The newest copy of the statistics database taken before an update, `{"backup": null}` when there is none."""
    return {"backup": db_backup.latest(_stats_db.path) if _stats_db else None}


@app.get("/api/updates/status")
async def updates_status():
    log.debug("Update status requested")
    if frozen.is_frozen():
        return self_update.status()
    try:
        return await asyncio.to_thread(_updater_get, "/status")
    except Exception as e:
        log.warning("Updater unreachable on /status: %s", e)
        return {"error": f"updater unreachable: {e}"}


# ── REST: web UI port ────────────────────────────────────────────────────────

WEB_PORT_MIN, WEB_PORT_MAX = 1024, 65535


def _in_docker() -> bool:
    return not frozen.is_frozen() and Path("/.dockerenv").exists()


@app.get("/api/web-port")
async def web_port_get():
    """Where the port is set: in Docker the port published at the host (the updater service keeps it in `.env`),
    elsewhere `[web] port` of the config. `{mode, port}`, in Docker also `supported` and the state of a change."""
    if not _in_docker():
        raw = cfg_mod.load(_config_path) if _config_path else {}
        return {"mode": "config", "port": raw.get("web", {}).get("port", 8080)}
    try:
        return {"mode": "docker", **await asyncio.to_thread(_updater_get, "/port")}
    except Exception as e:
        log.warning("Updater unreachable on /port: %s", e)
        return {"mode": "docker", "error": f"updater unreachable: {e}"}


@app.post("/api/web-port")
async def web_port_set(body: dict):
    """Docker only: the updater checks that the port is free at the host, writes it to `.env` and recreates the
    container. Elsewhere the port is part of the config (PATCH /api/config) and needs a restart."""
    port = body.get("port")
    if not isinstance(port, int) or isinstance(port, bool) or not WEB_PORT_MIN <= port <= WEB_PORT_MAX:
        return {"ok": False, "code": "invalid", "error": "the port must be a number from 1024 to 65535"}
    if not _in_docker():
        return {"ok": False, "code": "not_docker", "error": "the port is set in the config outside Docker"}
    log.info("Web UI port change requested via UI: %s", port)
    try:
        return await asyncio.to_thread(_updater_post, "/port", {"port": port})
    except Exception as e:
        log.warning("Updater unreachable on /port: %s", e)
        return {"ok": False, "error": f"updater unreachable: {e}"}


# ── REST: players ─────────────────────────────────────────────────────────────

class PlayerBody(BaseModel):
    name: PlayerName


@app.get("/api/players")
async def list_players():
    return kp.load(_stats_db)


@app.post("/api/players")
async def add_player(body: PlayerBody):
    log.debug("Add player requested: %s", body.name)
    name = body.name.strip()
    if not name:
        return {"error": "empty name"}
    players = kp.add(name, _stats_db)
    push()
    return players


class HiddenBody(BaseModel):
    hidden: bool


@app.patch("/api/players/{name}/hidden")
async def set_player_hidden(name: str, body: HiddenBody):
    """Hide/unhide a player from the Players tab and from
    leaderboard()/all_players_stats() (same flag controls both) —
    non-destructive and reversible, unlike DELETE /api/stats/player/{name}."""
    log.info("Player %s: %s", "hidden" if body.hidden else "unhidden", name)
    if not _stats_db:
        return {"error": "stats not enabled"}
    _stats_db.upsert_player(name, hidden=body.hidden)
    push()
    return {"ok": True}


class NameSoundsBody(BaseModel):
    files: list[str] = []


@app.get("/api/players/sounds")
async def player_name_sounds():
    """The sounds assigned to players as their name call, and the files of the sound library to pick from."""
    if not _stats_db:
        return {"error": "stats not enabled"}
    library = scene_sounds.files(_audio_engine)
    return {"sounds": _stats_db.player_sounds(), "files": library}


@app.put("/api/players/{name}/sounds")
async def set_player_name_sounds(name: str, body: NameSoundsBody):
    """Replace the sounds of a player's name call (files of the sound library; several play at random)."""
    if not _stats_db:
        return {"error": "stats not enabled"}
    name = names_mod.normalize(name)
    library = scene_sounds.files(_audio_engine)
    files = list(dict.fromkeys(body.files))
    unknown = [f for f in files if f not in library]
    if unknown:
        return {"error": "not a sound of the library"}
    if not _stats_db.set_player_sounds(name, files):
        return {"error": f"unknown player: {name}"}
    log.info("Name sounds of %s: %s", name, files)
    push()
    return {"ok": True, "files": files}


class ColorBody(BaseModel):
    color: str | None = None


@app.patch("/api/players/{name}/color")
async def set_player_color(name: str, body: ColorBody):
    """Set a player's color (`#rrggbb`), or clear it with `null`. Games use it to draw the
    player's darts; a player without one gets a random color for the game."""
    if not _stats_db:
        return {"error": "stats not enabled"}
    try:
        found = _stats_db.set_player_color(name, body.color)
    except ValueError as e:
        return {"error": str(e)}
    if not found:
        return {"error": "unknown player"}
    log.info("Player %s: color %s", name, body.color or "cleared")
    push()
    return {"ok": True}


def _a_game_is_running() -> bool:
    """A match is being played, in any mode: names are in use in memory then."""
    ctrls = (_elim_ctrl, _tb_ctrl, _killer_ctrl, _ft_ctrl, _bb_ctrl, _wu_ctrl, _co_ctrl)
    return any(c and c.active for c in ctrls) or bool(_game_state and _game_state.match_started)


class MergeBody(BaseModel):
    source: str
    target: str


@app.get("/api/players/merge-preview")
async def merge_players_preview(source: str, target: str):
    """What merging `source` into `target` would move, or why it cannot be done."""
    if not _stats_db:
        return {"error": "stats not enabled"}
    return _stats_db.merge_preview(source, target)


@app.post("/api/players/merge")
async def merge_players(body: MergeBody):
    """Merge a player into another one: their matches, stats and achievements go to the target
    and the source player is removed. A copy of stats.db is made first."""
    if not _stats_db:
        return {"error": "stats not enabled"}
    if _a_game_is_running():
        return {"error": "finish the running game first"}
    result = _stats_db.merge_players(body.source, body.target)
    if "error" not in result:
        _players_changed()
        push()
    return result


@app.get("/api/players/hidden")
async def hidden_players():
    if not _stats_db:
        return []
    return _stats_db.listed_hidden_players()


# ── Startup ───────────────────────────────────────────────────────────────────

def start(port: int = 8080):
    global _loop, _web_port
    _web_port = port
    _loop = asyncio.new_event_loop()

    def run():
        asyncio.set_event_loop(_loop)
        config = uvicorn.Config(
            app, host="0.0.0.0", port=port, log_level="warning", loop="none"
        )
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None
        _loop.run_until_complete(server.serve())

    threading.Thread(target=run, daemon=True, name="web-server").start()
    log.info("Web UI at http://0.0.0.0:%s", port)
