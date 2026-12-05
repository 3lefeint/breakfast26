import logging
import os
import socket
import sys
import time

from breakfast import scene_sounds
from breakfast.state import GameState

log = logging.getLogger(__name__)
from breakfast.recorder import Recorder
from breakfast.output_console import print_state
from breakfast.mqtt_output import MqttPublisher, NullMqttPublisher
from breakfast.elimination import EliminationController
from breakfast.black_belt import BlackBeltController
from breakfast.warm_up import WarmUpController
from breakfast.field_training import FieldTrainingController
from breakfast.checkout_training import CheckoutTrainingController
from breakfast.target_battle import TargetBattleController
from breakfast.cricket import CricketController
from breakfast.killer import KillerController
from breakfast.x01_game import X01Controller
from breakfast.tournament import TournamentController
from breakfast.resume import ResumeOffers
from breakfast.dev_demo import DemoRunner

DEFAULT_DIAG_PORT = 8770


def _dart_value(throw):
    seg = throw.get("segment", {})
    multiplier = seg.get("multiplier")
    if not multiplier:  # 0 (miss) or None → 0 points
        return 0
    return (seg.get("number") or 0) * multiplier


def _handle_board_message(data, state, mqtt_pub, elim_ctrl, audio, prev_count, tb_ctrl=None,
                          killer_ctrl=None, ft_ctrl=None, bb_ctrl=None, co_ctrl=None, x01_ctrl=None, wu_ctrl=None,
                          tournament_ctrl=None, cricket_ctrl=None):
    """Process one state message of the dart detection. Returns the new prev_count."""
    new_status = data.get("status")
    if new_status:
        changed = new_status != state.board_status
        evt = state.update({"event": "Board Status", "data": {"status": new_status}})
        if evt:
            if mqtt_pub and changed:
                mqtt_pub.publish_board_status(evt)
            from breakfast.web import server as web
            web.push()

    count = data.get("numThrows", 0)
    throws = data.get("throws") or []

    # While a bot throws, or a player at another site of an online match, the board shows their darts and the real,
    # empty board must not wipe them.
    foreign = (any(getattr(getattr(ctrl, "bots", None), "playing", False) for ctrl in (x01_ctrl, elim_ctrl, killer_ctrl,
                                                                                    cricket_ctrl))
               or getattr(elim_ctrl, "remote_turn_active", lambda: False)()
               or getattr(x01_ctrl, "remote_turn_active", lambda: False)())
    if not foreign and state.board_darts.update(throws if count else []):
        from breakfast.web import server as web
        web.push()

    # An X01 match sets `match_started` too (the demo sets only that), so it is asked first.
    if x01_ctrl and x01_ctrl.active:
        x01_ctrl.on_board_state(count, throws)
        return count

    if state.match_started:
        return count

    try:
        if elim_ctrl and elim_ctrl.active:
            elim_ctrl.on_board_state(count, throws)
        elif tb_ctrl and tb_ctrl.active:
            tb_ctrl.on_board_state(count, throws)
        elif killer_ctrl and killer_ctrl.active:
            killer_ctrl.on_board_state(count, throws)
        elif cricket_ctrl and cricket_ctrl.active:
            cricket_ctrl.on_board_state(count, throws)
        elif ft_ctrl and ft_ctrl.active:
            ft_ctrl.on_board_state(count, throws)
        elif bb_ctrl and bb_ctrl.active:
            bb_ctrl.on_board_state(count, throws)
        elif wu_ctrl and wu_ctrl.active:
            wu_ctrl.on_board_state(count, throws)
        elif co_ctrl and co_ctrl.active:
            co_ctrl.on_board_state(count, throws)
        else:
            is_new_dart = count > prev_count
            if count != prev_count and mqtt_pub:
                mqtt_pub.publish_freeplay(count, throws)
            # The practice throws before a tournament match are freeplay without the calls.
            practice = tournament_ctrl is not None and tournament_ctrl.practicing
            if audio and not practice and is_new_dart and 1 <= count <= len(throws):
                # Same simple call style as elimination.py — freeplay has
                # no caller/ambient machinery, just a miss comment per
                # dart and the turn total once all 3 are down.
                if _dart_value(throws[count - 1]) == 0:
                    audio.play("miss", prob=0.35)
                if count == 3:
                    audio.play(str(sum(_dart_value(t) for t in throws)))
    except Exception:
        log.exception("Board message handler error")

    return count


_camera_source_running = None      # the CameraSource of the dart detection while it runs


def restart_detection(changes):
    """Start the worker of the dart detection again with changed `[cameras]` settings (ports, resolutions, detect_full). False
    when the detection does not run in this process."""
    if _camera_source_running is None:
        return False
    _camera_source_running.restart(changes)
    return True


def stop_detection():
    """End the worker of the dart detection now, before Breakfast ends with `os._exit` (Restart, an update): that skips the
    clean-up that would end it, and a worker left over holds the cameras and the port of its page (on Windows a second worker can
    then bind the same port, and Breakfast talks to the old one)."""
    if _camera_source_running is not None:
        _camera_source_running.stop()


def _camera_source(cameras_cfg, handle, set_connected, **kwargs):
    """The board source of the dart detection, or None when it cannot be loaded (numpy or OpenCV missing, or a processor
    numpy does not support, a RuntimeError): Breakfast then runs without darts from the board instead of ending."""
    try:
        from breakfast.detection.source import CameraSource
    except ImportError as e:
        log.error("The dart detection cannot be loaded (%s). No darts come from the board; "
                  "install the packages of requirements.txt.", e)
        return None
    except RuntimeError as e:
        log.error("The dart detection cannot be loaded (%s). No darts come from the board; the processor is too old for it, "
                  "or a virtual machine hides its features (set the CPU type of the machine to the one of the host).",
                  " ".join(str(e).split()))
        return None
    return CameraSource(cameras_cfg, handle, set_connected, **kwargs)


def _free_diag_port(cameras_cfg):
    """The port of the detection's own page: `[cameras] diag_port` when it is set (0 = none), else the usual one, or any free one
    when another Breakfast on this machine has that already."""
    if "diag_port" in cameras_cfg:
        return cameras_cfg["diag_port"] or 0
    for port in (DEFAULT_DIAG_PORT, 0):
        with socket.socket() as s:
            if sys.platform != "win32":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)     # a port of a worker that just ended is free
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return s.getsockname()[1]
    return DEFAULT_DIAG_PORT


def _start_detection(state, mqtt_pub, elim_ctrl=None, audio=None, tb_ctrl=None, killer_ctrl=None, ft_ctrl=None, bb_ctrl=None,
                     co_ctrl=None, x01_ctrl=None, wu_ctrl=None, tournament_ctrl=None, cameras_cfg=None,
                     cricket_ctrl=None):
    """Start the dart detection (`breakfast/detection`), the source of the darts for every game and for freeplay."""
    prev_count = 0

    def handle(data):
        nonlocal prev_count
        prev_count = _handle_board_message(
            data, state, mqtt_pub, elim_ctrl, audio, prev_count, tb_ctrl, killer_ctrl, ft_ctrl, bb_ctrl, co_ctrl,
            x01_ctrl, wu_ctrl=wu_ctrl, tournament_ctrl=tournament_ctrl, cricket_ctrl=cricket_ctrl)

    def set_connected(connected):
        if state.board_darts.set_connected(connected):
            from breakfast.web import server as web
            web.push()

    def on_status(status):
        detection = {"enabled": True, **status}
        if state.detection != detection:
            state.detection = detection
            from breakfast.web import server as web
            web.push()

    source = _camera_source(cameras_cfg or {}, handle, set_connected, on_status=on_status)
    if source is None:
        state.detection = {"enabled": True, "ok": False, "status": "unavailable", "count": 0, "cameras": []}
        return
    state.detection = {"enabled": True, "ok": False, "status": "starting", "count": 0, "cameras": []}
    global _camera_source_running
    _camera_source_running = source
    source.start()


def run_direct(record_file=None,
               mqtt_enabled=True, mqtt_host=None, mqtt_port=1883, mqtt_username=None,
               mqtt_password=None, mqtt_base_topic="breakfast",
               audio_dir=None, audio_profile=None, caller_cfg=None,
               web_port=None,
               stats_db=None, stats_timezone="UTC", log_events=False, config_path=None,
               cameras_cfg=None):

    from breakfast.web import server as web
    from breakfast.achievements import AchievementEngine
    from breakfast.scenes import SceneEngine, run_x01
    from breakfast.stats import StatsDB, StatsTracker

    cameras_cfg = dict(cameras_cfg or {})
    cameras_cfg["diag_port"] = _free_diag_port(cameras_cfg)
    state = GameState()
    recorder = Recorder(record_file) if record_file else None
    mqtt_pub = None
    stats_tracker = None
    stats_db_instance = None
    achievements = None

    if stats_db and stats_db.lower() != "none":
        stats_db_instance = StatsDB(stats_db, tz=stats_timezone)
        achievements = AchievementEngine(stats_db_instance).attach()
        stats_tracker = StatsTracker(stats_db_instance)

    audio = None
    caller = None
    if audio_dir:
        from breakfast import caller as caller_mod
        from breakfast import voicepack
        from breakfast.audio_engine import AudioEngine
        audio = AudioEngine(voicepack.search_dirs(audio_dir, audio_profile), broadcast=web.push_sound,
                            library_dirs=[os.path.join(audio_dir, voicepack.SCENES_SUBDIR)])
        scene_sounds.warm(audio)
        if stats_db_instance:
            audio.player_sounds = lambda name: stats_db_instance.player_sounds().get(name, [])
        caller = caller_mod.from_config(audio, caller_cfg)
    elif caller_cfg:
        log.warning("[caller] is configured but [audio] dir is not set — "
                    "voice caller disabled")

    scene_engine = SceneEngine(stats_db_instance, audio=audio, overlay=web.push_scene)
    if caller:
        scene_engine.ambient_volume = caller.ambient_volume

    if achievements:
        achievements.announce(web.push_achievement, audio, sounds=web.assigned_achievement_sounds, scenes=scene_engine)

    if mqtt_enabled and mqtt_host:
        mqtt_pub = MqttPublisher(
            host=mqtt_host,
            port=mqtt_port,
            username=mqtt_username,
            password=mqtt_password,
            base_topic=mqtt_base_topic,
        )

    # Elimination is built against the mqtt_pub-shaped interface regardless of
    # whether MQTT/HA/LED output is configured — a NullMqttPublisher makes it
    # a no-op sink so Elimination/scoreboard/caller work fully without any
    # MQTT setup, MQTT becoming purely an optional additional output.
    elim_ctrl = EliminationController(
        mqtt_pub or NullMqttPublisher(), mqtt_base_topic, stats_db=stats_db_instance,
        audio=audio, on_change=web.push,
    )
    elim_ctrl.scenes = scene_engine
    tb_ctrl = TargetBattleController(
        mqtt_pub or NullMqttPublisher(), mqtt_base_topic, stats_db=stats_db_instance,
        audio=audio, on_change=web.push,
    )
    killer_ctrl = KillerController(
        mqtt_pub or NullMqttPublisher(), mqtt_base_topic, stats_db=stats_db_instance,
        audio=audio, on_change=web.push,
    )
    cricket_ctrl = CricketController(
        mqtt_pub or NullMqttPublisher(), mqtt_base_topic, stats_db=stats_db_instance,
        audio=audio, on_change=web.push,
    )
    cricket_ctrl.scenes = scene_engine
    ft_ctrl = FieldTrainingController(
        mqtt_pub or NullMqttPublisher(), mqtt_base_topic, stats_db=stats_db_instance,
        audio=audio, on_change=web.push,
    )
    bb_ctrl = BlackBeltController(
        mqtt_pub or NullMqttPublisher(), mqtt_base_topic, stats_db=stats_db_instance,
        audio=audio, on_change=web.push,
    )
    wu_ctrl = WarmUpController(
        mqtt_pub or NullMqttPublisher(), mqtt_base_topic, stats_db=stats_db_instance,
        audio=audio, on_change=web.push,
    )
    co_ctrl = CheckoutTrainingController(
        mqtt_pub or NullMqttPublisher(), mqtt_base_topic, stats_db=stats_db_instance,
        audio=audio, on_change=web.push,
    )
    # The events of an X01 match go through the same function as those of the demo, see on_event() below.
    x01_ctrl = X01Controller(lambda data: process_event(data), stats_db=stats_db_instance, audio=audio,
                             on_change=web.push)
    def show_bot_darts(throws):
        if state.board_darts.update(throws, bot=True):
            web.push()
    for ctrl in (x01_ctrl, elim_ctrl, killer_ctrl, cricket_ctrl):
        if ctrl.bots:
            ctrl.bots.on_darts = show_bot_darts

    def show_remote_darts(throws):
        if state.board_darts.update(throws, remote=True):
            web.push()
    elim_ctrl.on_remote_darts = show_remote_darts
    x01_ctrl.on_remote_darts = show_remote_darts
    tournament_ctrl = TournamentController(x01_ctrl, stats_db=stats_db_instance, on_change=web.push,
                                           scenes=scene_engine, board_darts=state.board_darts)
    resume_offers = ResumeOffers(
        stats_db_instance, {"X01": x01_ctrl, "Elimination": elim_ctrl, "Killer": killer_ctrl,
                            "Cricket": cricket_ctrl}, tournament=tournament_ctrl,
        board_darts=state.board_darts, on_change=web.push) if stats_db_instance else None
    _start_detection(state, mqtt_pub, elim_ctrl, audio=audio, tb_ctrl=tb_ctrl, killer_ctrl=killer_ctrl, ft_ctrl=ft_ctrl,
                     bb_ctrl=bb_ctrl, co_ctrl=co_ctrl, x01_ctrl=x01_ctrl, wu_ctrl=wu_ctrl, tournament_ctrl=tournament_ctrl,
                     cameras_cfg=cameras_cfg, cricket_ctrl=cricket_ctrl)

    def process_event(data):
        if recorder:
            recorder.write(data)
        if log_events:
            ev = data.get("event", "?")
            pl = data.get("player") or ""
            if isinstance(pl, dict):
                pl = pl.get("name", "")
            log.info("Event: %s  player=%s", ev, pl)
        evt = state.update(data)
        if evt and not data.get("silent"):         # a corrected turn of a match played here makes no calls
            snapshot = state.snapshot()
            run_x01(scene_engine, caller, evt, snapshot)
        if stats_tracker:
            stats_tracker.process(data)
        if log_events:
            print_state(state)
        if mqtt_pub:
            try:
                if evt:
                    mqtt_pub.publish_event(evt)
                mqtt_pub.publish_state(state.snapshot())
            except Exception as e:
                log.error("MQTT publish error: %s", e)
        web.push()

    def on_event(data):
        """The events of the demo. They are ignored while a match is played: that one has priority."""
        if x01_ctrl.match_active:
            return
        process_event(data)

    # Wired unconditionally (harmless if never triggered) — server.py's
    # /api/dev/demo/* endpoints check the [dev] enabled config flag before
    # ever calling into this, so there's no need to thread that flag through
    # run_direct()'s own signature just to decide whether to build it.
    dev_demo = DemoRunner(on_x01_event=on_event, elim_ctrl=elim_ctrl, game_state=state)

    web.wire(state, elim_ctrl,
             stats_tracker=stats_tracker, mqtt_pub=mqtt_pub,
             config_path=config_path, audio_engine=audio,
             dev_demo=dev_demo, tb_ctrl=tb_ctrl, killer_ctrl=killer_ctrl, ft_ctrl=ft_ctrl, bb_ctrl=bb_ctrl, co_ctrl=co_ctrl,
             x01_ctrl=x01_ctrl, tournament_ctrl=tournament_ctrl, wu_ctrl=wu_ctrl, resume_offers=resume_offers,
             cricket_ctrl=cricket_ctrl,
             scene_engine=scene_engine,
             detection_port=cameras_cfg["diag_port"] or None, detection_dir=cameras_cfg.get("dir", "detection"))
    if web_port:
        web.start(web_port)
        web.start_update_check()
        web.start_circle_sync()
        web.start_voicepack_auto_generate()
        web.start_streamdeck()

    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        pass
