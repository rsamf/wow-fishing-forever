"""The fishing loop. One `step()` per iteration; every collaborator is injectable."""

from __future__ import annotations

import math
import queue
import random
import time
from collections.abc import Callable
from typing import Any

import numpy as np

from wowfish.audio import AudioChunk
from wowfish.audio._threaded import ThreadedSource
from wowfish.capture import (
    Box,
    WindowRef,
    get_capturer,
    linux_hyprland,
    linux_x11,
    macos,
    refresh_window,
)
from wowfish.config import Config
from wowfish.engine import events as ev
from wowfish.engine.behavior import Behavior
from wowfish.engine.state import State
from wowfish.vision.column import find_column as _real_find_column
from wowfish.vision.column import why_no_column
from wowfish.vision.matcher import ICON_THRESHOLD, IconMatch, shrunk
from wowfish.vision.region import FULL, Region
from wowfish.vision.search import IconSearch

PREVIEW_WIDTH = 1280  # the live picture's width; the GUI scales it to the room it has
AUDIO_BLOCK = 1024
AUDIO_MAX_S = 2.0  # never read more than this at once; the device buffer may drop older audio
STATS_EVERY_S = 10.0
LISTEN_EVERY_S = 2.0  # while waiting for the splash, say what is heard this often
SCORES_EVERY_S = 0.1  # ...and send each clip's peak score this often, for the GUI's graph
SLEEP_SLICE_S = 0.1
TICK_S = 0.02  # rest between passes of the loop, so it does not spin a CPU core
RESWEEP_AFTER_TIMEOUTS = 2  # icon timeouts in a row before the next cast measures the icon again
JUMP_LANDING_S = (1.0, 1.5)  # Fishing cannot be cast mid-air; wait this long after a jump
QUIT_WAIT_S = 30.0  # away from an inn, /quit counts down 20 s before the game closes
MEASURE_AFTER_S = 1.5  # the bobber needs this long to land; no icon is measured sooner
FOCUS_WAIT_S = 1.0  # how long a focus request gets before it counts as turned down
QUIT_TRIES = 3  # quit key presses before giving up on closing the game
BUSY = (State.CASTING, State.WAIT_BITE, State.INTERACT)  # a cast in hand


class FishingEngine:
    def __init__(
        self,
        cfg: Config,
        window: WindowRef,
        *,
        capturer: Any,
        input_device: Any,
        audio_source: Any,
        detector: Any,
        matcher: Any = None,
        matcher_factory: Callable[[int], Any] | None = None,
        calibrate: Callable[..., Any] | None = None,
        find_column: Callable[..., Any] | None = None,
        refresh_window: Callable[[WindowRef], WindowRef | None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
        session_s: float | None = None,
        box_interval_s: float = 0.25,
        lost_after: int = 3,
        preview_s: float = 0.0,
        zone: Region = FULL,
    ) -> None:
        self.cfg = cfg
        self.window = window
        self.capturer = capturer
        self.input = input_device
        self.audio = audio_source
        self.detector = detector
        self._matcher_factory = matcher_factory or (lambda size: matcher)
        self._calibrate = calibrate or _real_calibrate
        self._find_column = find_column or _real_find_column
        self._refresh_window = refresh_window
        # Measured on the first cast of every run: resolution and UI scale change the icon's size.
        self.threshold = ICON_THRESHOLD
        self.matcher = matcher
        self.search = IconSearch(self.matcher, self.threshold) if self.matcher else None
        self._sweeping = True
        self.zone = zone  # where a new gear is looked for; the GUI narrows it while running
        # The live picture: the newest one only, replaced every `preview_s` (0 = never). Whoever
        # shows it reads this; pictures are not events and never queue up.
        self.preview: ev.Preview | None = None
        self.preview_s = preview_s
        self._last_preview = -math.inf
        self._candidate: IconMatch | None = None  # while a gear is looked for: the best match yet
        self._scan_s = 0.0  # this cast's longest scan for the gear's size
        self._scan_in_time = False  # ...and whether one finished inside the icon timeout
        self._icon_timeouts = 0
        self._clock = clock
        self._sleep = sleep
        self._rng = rng or random.Random()
        self.behavior = Behavior(cfg.behavior, cfg.run.key_hold_ms, self._rng)
        self.session_s = cfg.game.session_minutes * 60.0 if session_s is None else session_s
        self.box_interval_s = box_interval_s
        self.lost_after = lost_after

        self.events: queue.Queue[ev.Event] = queue.Queue()
        self.state = State.IDLE
        self.stats = ev.Stats(0.0)
        self.started: float | None = None
        self._stop = False
        self._asked_focus = False
        self._before_cast: np.ndarray | None = None  # the game just before the cast key
        self._column_ref: np.ndarray | None = None  # ...kept for run.bobber_column's compare
        self._column_looks = 0  # screenshots searched for the beam since the cast
        self._column_frame: np.ndarray | None = None  # the last of them, to explain a miss
        self._recent_heard: tuple[str, float] = ("", -1.0)  # best clip since the last line
        self._resume_state = State.IDLE
        self._borrowed = False  # the bot took focus from another window and owes it back
        self._focus_token: object | None = None  # ...and this is what had it
        self._t_cast = 0.0
        self._t_interact = 0.0
        self._icon_xy: tuple[int, int] | None = None
        self._icon_size = 0
        self._misses = 0
        self._last_box_grab = -math.inf
        self._last_audio: float | None = None
        self._audio_frames = 0
        self._last_stats = 0.0
        self._last_listen = 0.0
        self._last_scores_sent = 0.0
        self._best_heard: tuple[str, float] = ("", -1.0)  # best clip score since the icon was found
        self._lure_at: float | None = None  # when the lure last finished applying

    # -- public ------------------------------------------------------------------------------

    def stop(self) -> None:
        self._stop = True

    def set_zone(self, zone: Region) -> None:
        """Look for the gear only inside `zone` from now on; safe to call from another thread."""
        self.zone = zone

    def run(self) -> None:
        self.capturer.open(self.window)
        try:
            with self.audio:
                while self.state is not State.STOPPED:
                    self.step()
        finally:
            self.capturer.close()
            close_input = getattr(self.input, "close", None)  # e.g. a Wayland virtual keyboard
            if close_input is not None:
                close_input()

    def step(self) -> None:
        if self.state is State.STOPPED:
            return
        now = self._clock()
        if self.started is None:
            self.started = now
            self._last_audio = now
            self.behavior.start(now)
            self._describe_settings()
        if self._stop:
            self._finish("user")
            return
        if self._time_up() and not (self.cfg.game.quit_key and self.state in BUSY):
            # with a quit key, the cast in hand finishes first (no new one starts): the quit
            # comes between casts, not mid-cast or while looting
            self._quit_game()
            self._finish("user" if self._stop else "session limit")
            return
        try:
            self._step(now)
        except Exception as e:  # a collaborator broke; say so and stop rather than spin
            self._emit(ev.Error(self._t(), f"{type(e).__name__}: {e}"))
            self._finish("error")

    # -- the loop body -----------------------------------------------------------------------

    def _step(self, now: float) -> None:
        if self.state is not State.CASTING:  # there the picture is the frame the cast looks at
            self._maybe_preview(now)
        background = self.cfg.run.background
        if not self._asked_focus:  # every run starts by bringing the game to the front
            self._asked_focus = True
            self._borrow_focus()
            if not background:
                self._borrowed = False  # nothing to give back: the bot stays in the game
        focused = self.input.is_game_focused(self.window)
        # In the background only the key presses need focus (taken when one is due); once a
        # request was turned down the bot waits, paused, for the user to click into the game.
        if focused is False and (not background or self.state is State.PAUSED):
            self._pause(self.state)
            self._drain_audio(now)
            self._sleep(SLEEP_SLICE_S)
            return
        if self.state is State.PAUSED:
            self.state = self._resume_state
            self._emit(ev.Resumed(self._t(), self.state))

        chunks = self._drain_audio(now)
        bites = []
        if self.state is State.WAIT_BITE:
            for chunk in chunks:
                bites.extend(self.detector.feed(chunk))
            self._note_scores()
            self._send_scores(now, flush=bool(bites))  # flush so the graph gets the bite's peak

        if self.state is State.IDLE:
            if not self._ready_to_press():
                self._pause(State.IDLE)
                return
            self._cast(now)
        elif self.state is State.CASTING:
            self._acquire(now)
        elif self.state is State.WAIT_BITE:
            self._wait_bite(now, bites)
        elif self.state is State.INTERACT:
            self._after_interact(now)
        self._maybe_stats(now)
        self._sleep(TICK_S)

    # -- focus --------------------------------------------------------------------------------

    def _game_in_front(self) -> bool:
        return self.input.is_game_focused(self.window) is not False

    def _ready_to_press(self) -> bool:
        """Whether a key may be pressed now: in the background that means taking focus first."""
        return self._borrow_focus() if self.cfg.run.background else self._game_in_front()

    def _pause(self, resume: State) -> None:
        """Wait for the user to click into the game; `resume` is the state to pick up in."""
        if self.state is State.PAUSED:
            return
        self._resume_state = resume
        self.state = State.PAUSED
        reason = f"{self.window.title} is not the focused window; click into the game"
        self._emit(ev.Paused(self._t(), reason))

    def _borrow_focus(self) -> bool:
        """Bring the game to the front for a key press, remembering which window had focus.
        False when the system turned the request down: nothing may be pressed then."""
        if self._game_in_front():
            return True
        token = self.input.current_focus()
        self.input.focus_window(self.window)
        deadline = self._clock() + FOCUS_WAIT_S
        while not self._game_in_front():
            if self._stop or self._clock() >= deadline:
                return False
            self._sleep(TICK_S)
        if not self._borrowed:
            self._borrowed, self._focus_token = True, token
        return True

    def _return_focus(self) -> None:
        """Hand focus back to the window it was borrowed from, unless the user has moved on."""
        if self._borrowed:
            self._borrowed = False
            if self.input.is_game_focused(self.window) is True:
                self.input.restore_focus(self._focus_token)

    def _follow_window(self) -> None:
        """Look at the picked window again: capture moves with it, and a new size means a new
        icon size. A lookup that finds nothing keeps the last known window."""
        if self._refresh_window is None:
            return
        found = self._refresh_window(self.window)
        if found is None:
            return
        old, self.window = self.window, found
        if (found.width, found.height) != (old.width, old.height):
            self._sweeping = True  # the window changed size: measure the icon again
        if found.box != old.box:
            self.capturer.close()
            self.capturer.open(found)

    def _cast(self, now: float) -> None:
        if self._lure_due(now):
            self._apply_lure()
            return  # still IDLE: the next step casts
        self._follow_window()
        if self.behavior.jump():
            self._press(self.cfg.behavior.jump_key, "jump")
            self._wait(self._rng.uniform(*JUMP_LANDING_S))
            if self._stop or self.input.is_game_focused(self.window) is False:
                return  # the next step stops or pauses before anything else is pressed
            now = self._clock()
        key = self.cfg.game.cast_key
        clear = getattr(self.audio, "clear", None)
        if clear is not None:  # a pause, break, or jump left audio queued; hear this cast live
            clear()
        # What is on screen now is not the bobber: a measurement that matches here too is a
        # gold button in the UI, not the gear.
        measuring = not self._no_gear and (self._sweeping or self.search is None)
        self._before_cast = self.capturer.grab() if measuring else None
        # run.bobber_column: the beam is whatever turned golden after this frame
        self._column_ref = self.capturer.grab() if self.cfg.run.bobber_column else None
        self._column_looks, self._column_frame = 0, None
        self._press(key, "cast")
        self._return_focus()  # the trip is over: the next key press is at the next splash
        self.stats = ev.Stats(
            self._t(), self.stats.casts + 1, self.stats.catches, self.stats.misses,
            self.stats.bites_heard, self._elapsed(),
        )  # fmt: skip
        self._t_cast = now
        self._candidate, self._scan_s, self._scan_in_time = None, 0.0, False
        if self.search is not None:
            self.search.reset()
        if self.cfg.run.bobber_column:
            nxt = (
                "Looking for the column of light over the bobber for up to "
                f"{self.cfg.run.icon_timeout_s:g} s"
            )
        elif self.cfg.run.sound_only:
            nxt = f"Listening for a splash once the bobber lands ({MEASURE_AFTER_S:g} s)"
        else:
            nxt = (
                "Looking for the gear icon over the bobber for up to "
                f"{self.cfg.run.icon_timeout_s:g} s"
            )
        self._change(State.CASTING, f"Pressed {key} to cast (cast {self.stats.casts})", nxt)

    @property
    def _no_gear(self) -> bool:
        """The gear icon is neither measured nor matched in this run."""
        return self.cfg.run.sound_only or self.cfg.run.bobber_column

    def _acquire(self, now: float) -> None:
        if self.cfg.run.bobber_column:
            self._look_for_column(now)
            return
        if self.cfg.run.sound_only:
            self._listen_without_icon(now)
            return
        frame = self.capturer.grab()
        self._maybe_preview(now, frame)
        zone = self.zone  # read once: the GUI may swap it mid-pass
        if self.search is not None:  # fast path: the last measured size
            _, m = self.search.step(frame, zone)
            if m.accepted(self.threshold):
                self._icon_timeouts = 0
                self._sweeping = False
                self._found(frame, m)
                return
            self._note_candidate(m)
        landed = now - self._t_cast >= MEASURE_AFTER_S
        if landed and (self._sweeping or self.search is None):
            began = self._clock()

            def progress(done: float, best: IconMatch | None) -> None:
                # the scan holds this thread for seconds: keep the live picture coming from here
                self._note_candidate(best)
                self._maybe_preview(self._clock(), frame, done)

            cal = self._calibrate(
                frame, match_width=self.cfg.vision.match_width, zone=zone, progress=progress
            )
            ended = self._clock()
            self._scan_s = max(self._scan_s, ended - began)
            self._scan_in_time |= ended - self._t_cast <= self.cfg.run.icon_timeout_s
            m = IconMatch(cal.score, cal.x, cal.y, cal.icon_size_px, cal.gold)
            if cal.valid and not self._was_there_before_cast(cal):
                self._use_calibration(cal)
                self._icon_timeouts = 0
                self._found(frame, m)
                return
            self._note_candidate(m)
        if now - self._t_cast > self.cfg.run.icon_timeout_s:
            # Not one scan finished in time: the zone is too large for this computer.
            detail = ""
            if self._scan_s > 0 and not self._scan_in_time:
                detail = (
                    f"a scan took {self._scan_s:.1f} s, longer than the "
                    f"{self.cfg.run.icon_timeout_s:g} s allowed; shrink the icon detection zone"
                )
            self._emit(ev.Timeout(self._t(), "icon", self.cfg.run.icon_timeout_s, detail))
            self._icon_timeouts += 1
            if self._icon_timeouts >= RESWEEP_AFTER_TIMEOUTS:
                self._sweeping = True
            self._miss(f"No gear icon: {detail}" if detail else "No gear icon over the bobber")

    def _note_candidate(self, m: IconMatch | None) -> None:
        if m is not None and m.score > 0:
            self._candidate = m

    def _look_for_column(self, now: float) -> None:
        """run.bobber_column: once the bobber has had time to land, look for its beam; listen
        once it shows. No beam within icon_timeout_s: the cast went somewhere unseen, recast."""
        if now - self._t_cast < MEASURE_AFTER_S:
            return
        frame = self.capturer.grab()
        self._column_looks += 1
        self._column_frame = frame
        col = self._find_column(frame, self._column_ref)
        if col is not None:
            self._note(
                f"found the column on look {self._column_looks}: {col.height} px tall x "
                f"{col.width} wide, bottom (the bobber) at ({col.x}, {col.bottom})"
            )
            self._column_frame = None
            self._icon_xy = None  # no gear to track; _track() follows the beam instead
            self._misses = 0
            self._last_box_grab = self._clock()  # this frame just confirmed it
            self.detector.reset()
            self._best_heard = ("", -1.0)
            self._last_listen = self._last_scores_sent = self._clock()
            self._change(
                State.WAIT_BITE,
                f"Column of light over the bobber at ({col.x}, {col.bottom})",
                f"Waiting for a splash; will press {self.cfg.game.interact_key} when I hear one",
            )
            return
        if now - self._t_cast > self.cfg.run.icon_timeout_s:
            self._note(
                f"no column in {self._column_looks} looks over "
                f"{self.cfg.run.icon_timeout_s:g} s: {self._why_no_column()}"
            )
            self._column_frame = None
            self._miss("No column of light over the bobber")

    def _track_column(self, now: float) -> bool | None:
        """Like _track, for the beam: True = still up, False = gone (misses counted)."""
        if now - self._last_box_grab < self.box_interval_s:
            return None
        self._last_box_grab = now
        frame = self.capturer.grab()
        if self._find_column(frame, self._column_ref) is not None:
            if self._misses and self.state is State.WAIT_BITE:
                self._note(
                    f"column back after {self._misses} missed look(s): a flicker, carrying on"
                )
            self._misses = 0
            return True
        self._misses += 1
        if self.state is State.WAIT_BITE:
            why = f": {why_no_column(frame, self._column_ref)}" if self._misses == 1 else ""
            self._note(f"column not seen ({self._misses} of {self.lost_after} in a row){why}")
        return False

    def _listen_without_icon(self, now: float) -> None:
        """run.sound_only: no gear icon to find. Once the bobber has had time to land (its own
        splash is over by then), start listening for a bite. The cast timeout still applies."""
        if now - self._t_cast < MEASURE_AFTER_S:
            return
        self._icon_xy = None  # nothing to track: _track() answers None while waiting and looting
        self.detector.reset()
        self._best_heard = ("", -1.0)
        self._last_listen = self._last_scores_sent = self._clock()
        self._change(
            State.WAIT_BITE,
            "Sound-only mode: not looking for the gear icon",
            f"Waiting for a splash; will press {self.cfg.game.interact_key} when I hear one",
        )

    def _was_there_before_cast(self, cal: Any) -> bool:
        """Whether the measured icon already showed, same size and place, before the cast."""
        before = self._before_cast
        if before is None:
            return False
        h, w = before.shape[:2]
        region = Region.around(cal.x, cal.y, w, h, 0.10)
        m = self._matcher_factory(cal.icon_size_px).match(before, region)
        near = max(abs(m.x - cal.x), abs(m.y - cal.y)) <= cal.icon_size_px
        return bool(near and m.accepted(cal.suggested_threshold()))

    def _use_calibration(self, cal: Any) -> None:
        self.matcher = self._matcher_factory(cal.icon_size_px)
        self.threshold = cal.suggested_threshold()
        self.search = IconSearch(self.matcher, self.threshold)
        self._sweeping = False
        self._before_cast = None  # a whole frame: not kept once the measurement is settled
        self._emit(ev.Calibrated(self._t(), int(cal.icon_size_px), float(cal.score)))

    def _found(self, frame: np.ndarray, m: Any) -> None:
        self._icon_xy = (m.x, m.y)
        self._icon_size = m.size
        self._misses = 0
        self._last_box_grab = self._clock()  # the full frame just confirmed it; look again later
        self._emit(ev.IconFound(self._t(), float(m.score), int(m.size), (m.x, m.y)))
        self._last_preview = -math.inf  # show the box around it at once
        self._maybe_preview(self._clock(), frame)
        self.detector.reset()
        self._best_heard = ("", -1.0)
        self._last_listen = self._last_scores_sent = self._clock()
        self._change(
            State.WAIT_BITE,
            f"Gear icon detected at ({m.x}, {m.y})",
            f"Waiting for a splash; will press {self.cfg.game.interact_key} when I hear one",
        )

    def _wait_bite(self, now: float, bites: list[Any]) -> None:
        if bites:
            bite = bites[0]
            column = ", column up" if self.cfg.run.bobber_column else ""
            self._note(f"splash {bite.score:.2f} ({bite.clip}) cleared the threshold{column}")
            self.stats = ev.Stats(
                self._t(), self.stats.casts, self.stats.catches, self.stats.misses,
                self.stats.bites_heard + 1, self._elapsed(),
            )  # fmt: skip
            self._emit(ev.BiteHeard(self._t(), bite.clip, float(bite.score)))
            if self.behavior.skip_bite():
                self._miss("Let this bite go on purpose")
                return
            self._wait(self.behavior.reaction_s())
            self._interact(f"Heard the splash ({bite.score:.2f})")
            return
        seen = self._track(now)
        if seen is False and self._misses >= self.lost_after:
            if self.cfg.run.bobber_column:
                # Seen live: the beam drops out as a fish bites, often while the splash scores
                # just under the threshold. Interact right away: on a bite that lands the fish;
                # with the bobber gone it does nothing (or, with one key for both, casts).
                clip, score = self._best_heard
                heard = f"{score:.2f} ({clip})" if clip else "nothing"
                self._note(
                    f"column gone for {self._misses} looks in a row; loudest splash so far was "
                    f"{heard}, under the {self._bite_threshold():.2f} threshold"
                )
                self._interact("The column of light went away (a bite?)")
                return
            self._emit(ev.IconLost(self._t()))
            self._miss("Lost sight of the gear icon")
            return
        if now - self._t_cast > self.cfg.run.cast_timeout_s:
            clip, score = self._best_heard
            detail = f"best match {score:.2f} ({clip})" if clip else "nothing matched"
            if self.cfg.run.bobber_column:
                self._note("the column stayed up the whole time; no splash reached the threshold")
            self._emit(ev.Timeout(self._t(), "bite", self.cfg.run.cast_timeout_s, detail))
            self._miss("No splash heard")

    def _interact(self, why: str) -> None:
        """Press interact_key on the bobber, then watch it go away."""
        if self._stop:
            return
        if not self._ready_to_press():
            self._pause(State.WAIT_BITE)
            return
        key = self.cfg.game.interact_key
        self._press(key, "bite")
        self._t_interact = self._clock()
        self._last_box_grab = -math.inf
        self._misses = 0
        self._change(
            State.INTERACT,
            f"{why}, pressed {key}",
            "Waiting for the bobber to go away so Auto Loot can finish",
        )

    def _after_interact(self, now: float) -> None:
        if self.cfg.run.bobber_column:
            # Gone twice in a row (not one flicker): the line came in. That happens with or
            # without a fish on it, so this is "Interact worked", counted as a catch.
            if self._track(now) is False and self._misses >= 2:
                self._note(
                    f"column gone {now - self._t_interact:.1f} s after pressing "
                    f"{self.cfg.game.interact_key}"
                )
                self.stats = ev.Stats(
                    self._t(), self.stats.casts, self.stats.catches + 1, self.stats.misses,
                    self.stats.bites_heard, self._elapsed(),
                )  # fmt: skip
                self._emit(ev.Caught(self._t()))
                self._pause_then_idle("The column of light went away: the line came in")
            elif now - self._t_interact > self.cfg.run.loot_timeout_s:
                self._note(
                    f"column still up {self.cfg.run.loot_timeout_s:g} s after pressing "
                    f"{self.cfg.game.interact_key}; is the key bound to Interact in the game?"
                )
                self._emit(ev.Timeout(self._t(), "loot", self.cfg.run.loot_timeout_s))
                self._miss("The column of light is still there; Interact did not reach the game")
            return
        if self.cfg.run.sound_only:
            # Nothing to watch: give Auto Loot loot_timeout_s, then count it as a catch.
            if now - self._t_interact >= self.cfg.run.loot_timeout_s:
                self.stats = ev.Stats(
                    self._t(), self.stats.casts, self.stats.catches + 1, self.stats.misses,
                    self.stats.bites_heard, self._elapsed(),
                )  # fmt: skip
                self._emit(ev.Caught(self._t()))
                self._pause_then_idle("Pressed Interact on the splash; assuming Auto Loot got it")
            return
        seen = self._track(now)
        if seen is False:
            self.stats = ev.Stats(
                self._t(), self.stats.casts, self.stats.catches + 1, self.stats.misses,
                self.stats.bites_heard, self._elapsed(),
            )  # fmt: skip
            self._emit(ev.Caught(self._t()))
            self._pause_then_idle("Caught something; the bobber is gone")
            return
        if now - self._t_interact > self.cfg.run.loot_timeout_s:
            self._emit(ev.Timeout(self._t(), "loot", self.cfg.run.loot_timeout_s))
            self._miss("The bobber did not go away after Interact")

    # -- lure --------------------------------------------------------------------------------

    def _lure_due(self, now: float) -> bool:
        if not self.cfg.game.lure_key:
            return False
        return self._lure_at is None or now - self._lure_at >= self.cfg.game.lure_minutes * 60.0

    def _apply_lure(self) -> None:
        """Press the lure macro and wait out its cast. The bot cannot see the bags or the buff,
        so the macro does nothing when the lure is missing and this just refreshes on a timer."""
        key, wait = self.cfg.game.lure_key, self.cfg.run.lure_cast_s
        self._press(key, "lure")
        self._change(
            State.IDLE,
            f"Pressed {key} to put the lure on the pole",
            f"Casting in {wait:g} s; the lure is renewed every {self.cfg.game.lure_minutes:g} min",
        )
        self._wait(wait)
        self._lure_at = self._clock()

    # -- helpers -----------------------------------------------------------------------------

    def _track(self, now: float) -> bool | None:
        """Grab the box around the icon (at most every box_interval_s) and look for it there.

        True = seen, False = not seen (misses counted), None = not time to look yet.
        """
        if self.cfg.run.bobber_column:
            return self._track_column(now)
        if now - self._last_box_grab < self.box_interval_s or self._icon_xy is None:
            return None
        self._last_box_grab = now
        x, y = self._icon_xy
        w, h = self.window.width, self.window.height
        x0, y0, x1, y1 = Region.around(x, y, w, h, 0.10).to_box(w, h)
        box: Box = (x0, y0, x1 - x0, y1 - y0)
        crop = self.capturer.grab(box)
        m = self.matcher.match(crop, full_width=w)
        if m.accepted(self.threshold):
            self._icon_xy = (x0 + m.x, y0 + m.y)
            self._misses = 0
            return True
        self._misses += 1
        return False

    def _time_up(self) -> bool:
        return self.session_s != 0 and self._elapsed() >= self.session_s

    def _quit_game(self) -> None:
        """Press the key of the player's /quit macro, if one is set, and wait for the game
        window to close; press it again while the window stays, QUIT_TRIES times in all."""
        key = self.cfg.game.quit_key
        if not key:
            return
        try:
            for _ in range(QUIT_TRIES):
                if not self._ready_to_press():
                    self._emit(
                        ev.Error(
                            self._t(), "time is up, but the game is not focused; left it running"
                        )
                    )
                    return
                self._press(key, "quit")
                if self._refresh_window is None:
                    return  # nothing to watch the window with
                self._change(
                    State.IDLE,
                    f"Time is up; pressed {key} to quit the game",
                    f"Waiting up to {QUIT_WAIT_S:g} s for the game to close",
                )
                if self._wait_for_game_to_close():
                    self._borrowed = False  # no game left to switch away from
                    self._change(State.IDLE, "The game closed", "Stopping")
                    return
                if self._stop:
                    return
            self._emit(
                ev.Error(
                    self._t(),
                    f"pressed {key} {QUIT_TRIES} times, but the game is still open; "
                    "is the /quit macro on that key?",
                )
            )
        except Exception as e:
            self._emit(ev.Error(self._t(), f"could not quit the game: {type(e).__name__}: {e}"))

    def _wait_for_game_to_close(self) -> bool:
        """Look for the game window every second for up to QUIT_WAIT_S; True once it is gone."""
        assert self._refresh_window is not None
        deadline = self._clock() + QUIT_WAIT_S
        while not self._stop:
            if self._refresh_window(self.window) is None:
                return True
            if self._clock() >= deadline:
                return False
            self._wait(1.0)
        return False

    def _press(self, key: str, why: str) -> None:
        self.input.press_key(key, self.behavior.hold_s())
        self._emit(ev.KeyPressed(self._t(), key, why))

    def _miss(self, did: str) -> None:
        self.stats = ev.Stats(
            self._t(), self.stats.casts, self.stats.catches, self.stats.misses + 1,
            self.stats.bites_heard, self._elapsed(),
        )  # fmt: skip
        self._pause_then_idle(did)

    def _pause_then_idle(self, did: str) -> None:
        pause = self._rng.uniform(self.cfg.run.pause_min_s, self.cfg.run.pause_max_s)
        rest = self.behavior.break_s(self._clock())
        if rest > 0 and self.session_s != 0:  # a break never outlasts the session
            rest = min(rest, max(0.0, self.session_s - self._elapsed()))
        if self._time_up():
            nxt = "Time is up; quitting the game" if self.cfg.game.quit_key else "Time is up"
        elif rest > 0:
            nxt = f"Taking a {rest / 60:.1f} min break, then casting again"
        else:
            nxt = f"Casting again in {pause:.1f} s"
        self._change(State.IDLE, did, nxt)
        self._icon_xy = self._candidate = None
        if rest > 0:
            self._return_focus()  # not held through a break; the next cast takes it again
        self._wait(rest + pause)

    def _wait(self, seconds: float) -> None:
        """Sleep in short slices so Stop still ends the run promptly."""
        remaining = seconds
        while remaining > 0 and not self._stop:
            step = min(SLEEP_SLICE_S, remaining)
            self._sleep(step)
            remaining -= step
            self._maybe_preview(self._clock())

    def _maybe_preview(
        self, now: float, frame: np.ndarray | None = None, scan: float | None = None
    ) -> None:
        """Replace the live picture when one is due: `frame` when the caller has just grabbed one,
        else a grab of its own. `scan` is how far a scan of `frame` is. A grab that fails only
        skips a beat here: the loop's own grabs report what is wrong."""
        if not self.preview_s or now - self._last_preview < self.preview_s:
            return
        self._last_preview = now
        if frame is None:
            try:
                frame = self.capturer.grab()
            except Exception:
                return
        scale = min(1.0, PREVIEW_WIDTH / frame.shape[1])
        frame = shrunk(frame, scale)
        box = score = None
        if self._icon_xy is not None:
            x, y, side = *self._icon_xy, self._icon_size
        elif self._candidate is not None:
            c = self._candidate
            x, y, side, score = c.x, c.y, c.size, float(c.score)
        else:
            side = 0
        if side:
            side = max(2, round(side * scale))
            box = (
                max(0, round(x * scale - side / 2)),
                max(0, round(y * scale - side / 2)),
                side,
                side,
            )
        self.preview = ev.Preview(self._t(), frame, box, score, scan)

    def _drain_audio(self, now: float) -> list[AudioChunk]:
        rate = self.audio.sample_rate
        last = self._last_audio if self._last_audio is not None else now
        n = int((now - last) * rate)
        n = max(AUDIO_BLOCK, min(n, int(AUDIO_MAX_S * rate)))
        self._last_audio = now
        samples = self.audio.read(n)
        self._audio_frames += len(samples)
        return [AudioChunk(samples, rate, self._audio_frames / rate)]

    def _change(self, state: State, did: str, nxt: str) -> None:
        self.state = state
        self._emit(ev.StateChanged(self._t(), state, did, nxt))
        self._emit_stats()

    def _note_scores(self) -> None:
        best = getattr(self.detector, "best_heard", None)
        if best is not None and best.score > self._best_heard[1]:
            self._best_heard = (best.name, float(best.score))

    def _bite_threshold(self) -> float:
        return float(getattr(self.detector, "threshold", self.cfg.audio.bite_threshold))

    def _send_scores(self, now: float, *, flush: bool) -> None:
        take = getattr(self.detector, "take_peaks", None)
        if take is None or not (flush or now - self._last_scores_sent >= SCORES_EVERY_S):
            return
        self._last_scores_sent = now
        peaks = take()
        for clip, score in peaks.items():
            if score > self._recent_heard[1]:
                self._recent_heard = (clip, float(score))
        self._emit(ev.Scores(self._t(), peaks, self._bite_threshold()))

    def _maybe_stats(self, now: float) -> None:
        if self.state is not State.WAIT_BITE:
            return
        if now - self._last_listen >= LISTEN_EVERY_S:
            self._last_listen = now
            clip, score = self._best_heard
            recent_clip, recent_score = self._recent_heard
            self._recent_heard = ("", -1.0)
            level = getattr(self.detector, "level_dbfs", None)
            self._emit(
                ev.Listening(
                    self._t(), clip, score, self._bite_threshold(),
                    recent_clip, recent_score, float(level) if level is not None else None,
                )
            )  # fmt: skip
        if now - self._last_stats >= STATS_EVERY_S:
            self._emit_stats()

    def _emit_stats(self) -> None:
        self._last_stats = self._clock()
        self.stats = ev.Stats(
            self._t(), self.stats.casts, self.stats.catches, self.stats.misses,
            self.stats.bites_heard, self._elapsed(),
        )  # fmt: skip
        self._emit(self.stats)

    def _finish(self, reason: str) -> None:
        if self.state is State.STOPPED:
            return
        self._return_focus()
        self._emit_stats()
        self.state = State.STOPPED
        self._emit(ev.Stopped(self._t(), reason))

    def _emit(self, event: ev.Event) -> None:
        self.events.put(event)

    def _note(self, text: str) -> None:
        """A diagnostic line, tagged with the cast it belongs to and the time since it."""
        since = self._clock() - self._t_cast
        self._emit(ev.Detail(self._t(), f"cast {self.stats.casts}, +{since:.1f} s: {text}"))

    def _why_no_column(self) -> str:
        if self._column_frame is None:
            return "no screenshot was taken"
        return why_no_column(self._column_frame, self._column_ref)

    def _describe_settings(self) -> None:
        r, g = self.cfg.run, self.cfg.game
        if r.bobber_column:
            mode = "column of light (no gear icon)"
        elif r.sound_only:
            mode = "sound only (no gear icon)"
        else:
            mode = "gear icon"
        audio = getattr(self.audio, "name", type(self.audio).__name__)
        self._emit(
            ev.Detail(
                self._t(),
                f"settings: watching for {mode}; cast key {g.cast_key}, interact key "
                f"{g.interact_key}; bite threshold {self._bite_threshold():.2f}; give up "
                f"finding the bobber after {r.icon_timeout_s:g} s, waiting for a bite after "
                f"{r.cast_timeout_s:g} s, the bobber leaving after {r.loot_timeout_s:g} s; "
                f"window {self.window.width}x{self.window.height}; audio from {audio}",
            )
        )

    def _elapsed(self) -> float:
        return 0.0 if self.started is None else self._clock() - self.started

    def _t(self) -> float:
        return self._elapsed()


def unsupported_platform() -> str:
    """Why the bot cannot run here, or "" when it can (Linux X11/Xwayland/Hyprland, Windows,
    macOS)."""
    import os
    import sys

    if sys.platform == "win32" or macos() or linux_x11() or linux_hyprland():
        return ""
    if sys.platform == "linux" and not os.environ.get("DISPLAY"):
        return (
            "DISPLAY is not set; the bot needs X11, Xwayland, or Hyprland "
            "(log into a session with one)"
        )
    return (
        "the bot is not supported yet on this platform "
        "(Linux X11/Xwayland/Hyprland, Windows, and macOS only)"
    )


def missing_permissions(request: bool = False) -> list[str]:
    """The macOS privacy permissions the bot still lacks, in plain words; empty elsewhere.

    `request` also asks macOS for them, which shows its prompt the first time.
    """
    if not macos():
        return []
    from wowfish.capture._quartz import screen_capture_available
    from wowfish.errors import NotSupported
    from wowfish.input._quartz import accessibility_available

    missing: list[str] = []
    for check in (screen_capture_available, accessibility_available):
        try:
            ok, detail = check(request)
        except NotSupported as e:
            ok, detail = False, str(e)
        if not ok:
            missing.append(detail)
    return missing


def preflight_problems(request: bool = False) -> list[str]:
    """What rules out even looking at windows: the platform, else missing macOS permissions
    (`request` also asks macOS for those, which shows its prompt)."""
    problem = unsupported_platform()
    return [problem] if problem else missing_permissions(request)


def build_engine(
    cfg: Config,
    window: WindowRef,
    *,
    session_s: float | None = None,
    preview_s: float = 0.0,
    zone: Region = FULL,
) -> FishingEngine:
    """Wire the real capturer, input device, audio source, detector, and matcher for `cfg`.

    Raises RuntimeError with a one-line hint when a prerequisite is missing.
    """
    from wowfish.audio.detector import detector_for
    from wowfish.audio.devices import open_game_audio
    from wowfish.input import get_input_device
    from wowfish.vision.matcher import IconMatcher
    from wowfish.vision.template import load_icon_templates, template_for_size

    problems = preflight_problems(request=True)
    if problems:
        raise RuntimeError("; ".join(problems))
    current = refresh_window(window)
    if current is None:
        raise RuntimeError(f"{window.title!r} is no longer open; pick it again")
    window = current
    templates = load_icon_templates()

    def matcher_factory(size: int) -> IconMatcher:
        return IconMatcher(template_for_size(templates, size), cfg.vision.match_width)

    detector = detector_for(cfg.audio)
    return FishingEngine(
        cfg,
        window,
        capturer=get_capturer(window, own_pixels=cfg.run.background),
        input_device=get_input_device(window),
        audio_source=ThreadedSource(open_game_audio(window, cfg.audio.device)),
        detector=detector,
        matcher_factory=matcher_factory,
        refresh_window=refresh_window,
        session_s=session_s,
        preview_s=preview_s,
        zone=zone,
    )


def _real_calibrate(
    frame: np.ndarray, *, match_width: int = 1920, zone: Region = FULL, progress: Any = None
) -> Any:
    from wowfish.vision.calibrate import calibrate_icon_scale
    from wowfish.vision.template import load_icon_templates

    return calibrate_icon_scale(
        frame, load_icon_templates(), match_width=match_width, zone=zone, progress=progress
    )
