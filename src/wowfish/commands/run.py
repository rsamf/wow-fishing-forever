"""`wowfish run`: fish until Ctrl-C or the session limit, printing every event."""

from __future__ import annotations

import queue
import time
from dataclasses import replace

import typer
from loguru import logger

from wowfish.audio import AudioUnavailable
from wowfish.commands._common import (
    fail,
    load_config_or_fail,
    pick_window_or_fail,
    preflight_or_fail,
)
from wowfish.config import Config
from wowfish.engine import events as ev
from wowfish.engine.engine import build_engine
from wowfish.engine.thread import EngineThread
from wowfish.errors import NotSupported
from wowfish.gui.presenter import describe


def _line(event: ev.Event) -> str:
    text = describe(event)
    logger.debug(text)  # the log file keeps the session; the terminal shows it below
    return f"{time.strftime('%H:%M:%S')}  {text}"


def with_modes(cfg: Config, *, sound_only: bool, column: bool) -> Config:
    """`cfg` with a bobber mode switched on for this run only; the config file is untouched.

    A flag only ever turns a mode on, so a mode set in the file stays on without it.
    """
    run = cfg.run
    if sound_only:
        run = replace(run, sound_only=True)
    if column:
        run = replace(run, bobber_column=True)
    return cfg if run is cfg.run else replace(cfg, run=run)


def run(
    minutes: float | None = typer.Option(
        None, "--minutes", min=0.0, help="Stop after this long (default: game.session_minutes)."
    ),
    sound_only: bool = typer.Option(
        False,
        "--sound-only",
        help="Skip the gear icon: act on the splash alone (run.sound_only for this run).",
    ),
    column: bool = typer.Option(
        False,
        "--column",
        help="Find the bobber by its column of light, not the gear icon (run.bobber_column).",
    ),
) -> None:
    """Cast, find the bobber, hear the splash, press Interact, loot, repeat. Ctrl-C stops.

    A flag turns a bobber mode on for this run only; the config file decides otherwise.
    """
    cfg = with_modes(load_config_or_fail(), sound_only=sound_only, column=column)
    preflight_or_fail()
    window = pick_window_or_fail()
    try:
        engine = build_engine(
            cfg,
            window,
            session_s=None if minutes is None else minutes * 60,
        )
    except (RuntimeError, NotSupported, AudioUnavailable) as e:
        fail(str(e))
    thread = EngineThread(engine)
    thread.start()
    w = engine.window
    typer.echo(f"fishing in {w.title!r} ({w.width}x{w.height}); Ctrl-C stops", err=True)
    audio_name = getattr(engine.audio, "name", type(engine.audio).__name__)
    logger.debug(f"run: window {w.width}x{w.height}, audio {audio_name}")
    try:
        while True:
            try:
                event = engine.events.get(timeout=0.2)
            except queue.Empty:
                if not thread.is_alive():
                    break
                continue
            if not isinstance(event, ev.Scores):  # the GUI's graph feed, 10 a second
                typer.echo(_line(event))
            if isinstance(event, ev.Stopped):
                break
    except KeyboardInterrupt:
        typer.echo("stopping", err=True)
        thread.stop()
        while not engine.events.empty():
            event = engine.events.get_nowait()
            if not isinstance(event, ev.Scores):
                typer.echo(_line(event))
    # The engine thread is a daemon: let it close the audio before exiting.
    thread.stop(timeout=10.0)
    typer.echo(engine.stats.as_line())


def register(app: typer.Typer) -> None:
    app.command("run")(run)
