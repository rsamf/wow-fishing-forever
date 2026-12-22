"""User configuration: one TOML file, defaults merged in, unknown keys warned about."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import MISSING, asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

import tomli_w
import tomlkit
import tomlkit.exceptions
from tomlkit.items import Comment, Key, Table, Whitespace

from wowfish import paths
from wowfish.assets import default_config_path
from wowfish.input.keys import is_supported_key, normalize_key

_LINE_RE = re.compile(r"\(at line (\d+), column \d+\)")


# Settings from older releases: still accepted in a config file, and ignored without a warning.
RETIRED_KEYS = {
    ("audio", "capture"),
    ("vision", "icon_size_px"),
    ("vision", "icon_native_size"),
    ("vision", "icon_threshold"),
    # the one lure became the [[game.keypress]] list; load_config converts a lure still set
    ("game", "lure_key"),
    ("game", "lure_minutes"),
    ("run", "lure_cast_s"),
}


class ConfigError(Exception):
    def __init__(self, path: Path, message: str, line: int | None = None) -> None:
        self.path = path
        self.message = message
        self.line = line
        super().__init__(str(self))

    def __str__(self) -> str:
        where = f"{self.path} line {self.line}" if self.line is not None else str(self.path)
        return f"Config error in {where}: {self.message}"


@dataclass(frozen=True)
class Keypress:
    """A key pressed between casts on a timer: a lure macro, +Fishing food, any buff."""

    key: str
    every_minutes: float = 10.0  # how long the buff lasts; the key is pressed again after
    cast_s: float = 6.0  # how long to wait after the press before casting (the cast or the meal)


@dataclass(frozen=True)
class GameConfig:
    cast_key: str = "1"
    interact_key: str = "f"
    session_minutes: int = 0
    quit_key: str = ""  # an action bar /quit macro, pressed when session_minutes runs out
    keypress: tuple[Keypress, ...] = ()  # pressed in this order, each when its time is up


@dataclass(frozen=True)
class VisionConfig:
    match_width: int = 1920


@dataclass(frozen=True)
class AudioConfig:
    device: str = ""  # macOS only: the input device that carries the game ("" = BlackHole)
    bite_threshold: float = 0.66
    refractory_s: float = 3.0


@dataclass(frozen=True)
class RunConfig:
    icon_timeout_s: float = 4.0
    cast_timeout_s: float = 30.0
    loot_timeout_s: float = 3.0
    pause_min_s: float = 0.5
    pause_max_s: float = 2.0
    key_hold_ms: int = 60
    background: bool = False  # fish while another window has focus, borrowing it per fish


@dataclass(frozen=True)
class BehaviorConfig:
    break_every_min_minutes: float = 0.0
    break_every_max_minutes: float = 0.0  # 0 = never take a break
    break_min_minutes: float = 0.0
    break_max_minutes: float = 0.0
    reaction_min_ms: int = 0
    reaction_max_ms: int = 0
    skip_bite_chance: float = 0.0
    key_hold_jitter_ms: int = 0
    jump_chance: float = 0.0
    jump_key: str = "space"


@dataclass(frozen=True)
class Config:
    game: GameConfig
    vision: VisionConfig
    audio: AudioConfig
    run: RunConfig = field(default_factory=RunConfig)
    behavior: BehaviorConfig = field(default_factory=BehaviorConfig)


_SECTIONS: dict[str, type] = {
    "game": GameConfig,
    "vision": VisionConfig,
    "audio": AudioConfig,
    "run": RunConfig,
    "behavior": BehaviorConfig,
}
# Settings that are a list of tables, and the class each table builds.
_LIST_FIELDS: dict[tuple[str, str], type] = {("game", "keypress"): Keypress}


def ensure_config_file(path: Path | None = None) -> bool:
    path = path or paths.config_file()
    if path.exists():
        return False
    path.write_text(default_config_path().read_text(encoding="utf-8"), encoding="utf-8")
    return True


def add_missing_settings(path: Path | None = None) -> list[str]:
    """Add the settings a newer release introduced to an existing config file, each with its
    comment from default_config, and return what was added ("game.quit_key", "[behavior]").

    Only adds: values, comments and unknown keys already in the file stay as they are. Does not
    create a missing file, and leaves alone a file that does not parse (load_config reports it).
    """
    path = path or paths.config_file()
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    if text and not text.endswith("\n"):
        text += "\n"  # or the first added comment would land on the last line
    try:
        doc = tomlkit.parse(text)
        before = tomllib.loads(text)
    except (tomlkit.exceptions.ParseError, tomllib.TOMLDecodeError):
        return []
    template = tomlkit.parse(default_config_path().read_text(encoding="utf-8"))

    added: list[str] = []
    for section, template_table in template.items():
        if section not in doc:
            doc.append(section, template_table)
            added.append(f"[{section}]")
            continue
        table = doc[section]
        if not isinstance(table, Table):  # e.g. an inline table; load_config judges it
            continue
        missing = [
            (key, comments)
            for key, comments in _keys_with_comments(template_table)
            if key.key not in table
        ]
        if not missing:
            continue
        body = table.value.body
        blank_line_after = bool(body) and isinstance(body[-1][1], Whitespace)
        for key, comments in missing:
            for comment in comments:
                table.append(None, comment)
            table.append(key, template_table[key.key])
            added.append(f"{section}.{key.key}")
        if blank_line_after:  # appending lands after the section's blank line; put one back
            table.append(None, tomlkit.ws("\n"))

    if not added:
        return []
    merged = tomlkit.dumps(doc)
    after = tomllib.loads(merged)
    for section, values in before.items():  # never change what was there
        kept = after.get(section)
        if isinstance(values, dict) and isinstance(kept, dict):
            kept = {k: v for k, v in kept.items() if k in values}
        if kept != values:
            return []
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(merged, encoding="utf-8")
    os.replace(tmp, path)
    return added


def _keys_with_comments(table: Table) -> list[tuple[Key, list[Comment]]]:
    """Each key of a default_config table with the comment lines directly above it."""
    found: list[tuple[Key, list[Comment]]] = []
    comments: list[Comment] = []
    for key, item in table.value.body:
        if isinstance(item, Comment):
            comments.append(item)
        elif key is not None:
            found.append((key, comments))
            comments = []
        else:
            comments = []
    return found


def load_config(path: Path | None = None) -> tuple[Config, list[str]]:
    path = path or paths.config_file()
    if not path.exists():
        return Config(game=GameConfig(), vision=VisionConfig(), audio=AudioConfig()), []
    try:
        raw = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        m = _LINE_RE.search(str(e))
        raise ConfigError(path, str(e), int(m.group(1)) if m else None) from e

    warnings: list[str] = []
    built: dict[str, Any] = {}
    for section in _SECTIONS:
        if not isinstance(raw.get(section, {}), dict):
            raise ConfigError(path, f"[{section}] must be a table")
    _convert_lure(path, raw, warnings)
    for section, cls in _SECTIONS.items():
        built[section] = _build_section(path, section, cls, raw.pop(section, {}), warnings)
    for leftover in raw:
        warnings.append(f"unknown section [{leftover}] ignored")
    cfg = Config(**built)
    _validate(path, cfg)
    return cfg, warnings


def save_config(cfg: Config, path: Path | None = None) -> None:
    path = path or paths.config_file()
    path.write_text(to_toml(cfg))


def _convert_lure(path: Path, raw: dict[str, Any], warnings: list[str]) -> None:
    """Turn an older file's lure_key / lure_minutes / lure_cast_s into the first [[game.keypress]]
    entry, in place, and say so. The keys stay in `raw`; RETIRED_KEYS keeps them quiet."""
    game, run = raw.get("game", {}), raw.get("run", {})
    key = game.get("lure_key", "")
    if not isinstance(key, str):
        raise ConfigError(path, f"game.lure_key must be str, got {type(key).__name__}")
    if not key:
        return
    entry: dict[str, Any] = {"key": key}
    for name, source, field_name in (
        ("lure_minutes", game, "every_minutes"),
        ("lure_cast_s", run, "cast_s"),
    ):
        if name in source:
            entry[field_name] = source[name]
    others = game.get("keypress", [])
    if not isinstance(others, list):
        raise ConfigError(path, "game.keypress must be a list of tables")
    game["keypress"] = [entry, *others]
    kp = _build_section(path, "game.keypress[1]", Keypress, entry, warnings)
    warnings.append(
        f'game.lure_key is now a [[game.keypress]] entry (key "{kp.key}", every '
        f"{kp.every_minutes:g} min, wait {kp.cast_s:g} s); saving on the Setup tab writes the "
        "new form"
    )


def _build_section(
    path: Path, section: str, cls: type, table: dict[str, Any], warnings: list[str]
) -> Any:
    known = {f.name: f for f in fields(cls)}
    kwargs: dict[str, Any] = {}
    for key, value in table.items():
        if (section, key) in RETIRED_KEYS:
            continue
        if key not in known:
            warnings.append(f"unknown key {section}.{key} ignored")
            continue
        if (section, key) in _LIST_FIELDS:
            item_cls = _LIST_FIELDS[section, key]
            kwargs[key] = _build_list(path, f"{section}.{key}", item_cls, value, warnings)
            continue
        expected = _expected_type(known[key].type)
        if expected is float and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
            raise ConfigError(
                path, f"{section}.{key} must be {expected.__name__}, got {type(value).__name__}"
            )
        kwargs[key] = value
    return cls(**kwargs)


def _build_list(
    path: Path, name: str, cls: type, value: Any, warnings: list[str]
) -> tuple[Any, ...]:
    """Build `cls` from each table of a [[name]] list; a field without a default is required."""
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ConfigError(path, f"{name} must be a list of tables")
    required = [f.name for f in fields(cls) if f.default is f.default_factory is MISSING]
    built = []
    for n, item in enumerate(value, 1):
        where = f"{name}[{n}]"
        for field_name in required:
            if field_name not in item:
                raise ConfigError(path, f"{where}.{field_name} is required")
        built.append(_build_section(path, where, cls, item, warnings))
    return tuple(built)


def _expected_type(annotation: Any) -> type:
    # Annotations are strings because of `from __future__ import annotations`.
    text = annotation if isinstance(annotation, str) else getattr(annotation, "__name__", "")
    base = text.replace(" | None", "").strip()
    return {"str": str, "int": int, "bool": bool, "float": float}[base]


def _validate(path: Path, cfg: Config) -> None:
    def check(ok: bool, key: str, rule: str) -> None:
        if not ok:
            raise ConfigError(path, f"{key} {rule}")

    check(cfg.game.session_minutes >= 0, "game.session_minutes", "must be 0 (forever) or positive")
    q = cfg.game.quit_key
    check(not q or is_supported_key(q), "game.quit_key", "must be empty or a supported key name")
    for n, problem in keypress_problems(cfg.game.keypress):
        raise ConfigError(path, f"game.keypress[{n}].{problem}")
    v, a = cfg.vision, cfg.audio
    check(v.match_width >= 320, "vision.match_width", "must be at least 320")
    check(0.0 < a.bite_threshold <= 1.0, "audio.bite_threshold", "must be in (0, 1]")
    check(a.refractory_s >= 0.0, "audio.refractory_s", "must be 0 or positive")
    r = cfg.run
    check(r.icon_timeout_s > 0, "run.icon_timeout_s", "must be positive")
    check(r.cast_timeout_s > 0, "run.cast_timeout_s", "must be positive")
    check(r.loot_timeout_s > 0, "run.loot_timeout_s", "must be positive")
    check(r.pause_min_s >= 0, "run.pause_min_s", "must be 0 or positive")
    check(r.pause_min_s <= r.pause_max_s, "run.pause_min_s", "must not exceed run.pause_max_s")
    check(10 <= r.key_hold_ms <= 500, "run.key_hold_ms", "must be between 10 and 500")
    b = cfg.behavior
    for lo, hi in (
        ("break_every_min_minutes", "break_every_max_minutes"),
        ("break_min_minutes", "break_max_minutes"),
        ("reaction_min_ms", "reaction_max_ms"),
    ):
        check(getattr(b, lo) >= 0, f"behavior.{lo}", "must be 0 or positive")
        check(getattr(b, lo) <= getattr(b, hi), f"behavior.{lo}", f"must not exceed behavior.{hi}")
    check(0.0 <= b.skip_bite_chance < 1.0, "behavior.skip_bite_chance", "must be in [0, 1)")
    check(0.0 <= b.jump_chance <= 1.0, "behavior.jump_chance", "must be in [0, 1]")
    check(
        b.key_hold_jitter_ms >= 0 and r.key_hold_ms - b.key_hold_jitter_ms >= 10,
        "behavior.key_hold_jitter_ms",
        "must be 0 or positive and leave run.key_hold_ms - jitter at 10 or more",
    )
    check(is_supported_key(b.jump_key), "behavior.jump_key", "must be a supported key name")


def keypress_problems(entries: tuple[Keypress, ...]) -> list[tuple[int, str]]:
    """What is wrong with each timed keypress, as (1-based entry number, "field rule") pairs, so
    the config file and the Setup tab judge them by the same rules. Empty = all fine."""
    problems: list[tuple[int, str]] = []
    seen: set[str] = set()
    for n, kp in enumerate(entries, 1):
        name = normalize_key(kp.key)
        if not is_supported_key(kp.key):
            problems.append((n, "key must be a supported key name"))
        elif name in seen:
            problems.append((n, "key is already used by an earlier entry"))
        seen.add(name)
        if not kp.every_minutes > 0:
            problems.append((n, "every_minutes must be positive"))
        if not kp.cast_s >= 0:
            problems.append((n, "cast_s must be 0 or positive"))
    return problems


def to_toml(cfg: Config) -> str:
    return tomli_w.dumps(asdict(cfg))
