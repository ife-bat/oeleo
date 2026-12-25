"""TOML config file shared by scripts, the command line and the GUI.

oeleo is configured with environment variables (see docs/configuration.md).
This module lets the same settings live in a TOML file instead, so a GUI can
edit them and a script or scheduled task can read them. It uses only the
standard library (``tomllib`` to read, a small writer for flat tables).

File layout: one table per prefix, keys are the variable names without the
prefix, in lower case::

    [oeleo]                       # OELEO_* variables
    base_dir_from = 'C:\\data\\raw'
    base_dir_to = "/srv/data/raw"
    filter_extension = ".res"
    db_name = "oeleo.db"
    verify = true

    [app]                         # OA_* variables (app / scheduler)
    hours_sleep = 0.5
    starts_with = ["cell", "batch"]   # joined with ";"

Precedence, highest first: real environment variables, a ``.env`` file, the
config file. :func:`apply_config` never overwrites a variable that is already
set, so load ``.env`` first and then apply the config file.

Scripts are not affected unless they call :func:`apply_config` themselves.
"""

import json
import logging
import os
import sys
import tomllib
from collections.abc import Mapping
from pathlib import Path

log = logging.getLogger("oeleo")

CONFIG_ENV_VAR = "OELEO_CONFIG"
CONFIG_FILE_NAME = "oeleo.toml"
SECRETS_FILE_NAME = "secrets.env"  # next to the config file

# TOML table name -> environment variable prefix
SECTIONS = {"oeleo": "OELEO_", "app": "OA_"}

# Variables whose values are hidden by `oeleo config show` and left out of
# files written from the environment unless asked for.
SECRET_MARKERS = ("PASSWORD", "SECRET")

# Not settings: never copied into a config file.
_NOT_SETTINGS = {CONFIG_ENV_VAR}

PathLike = str | Path
Config = dict[str, dict[str, object]]


def is_secret(env_name: str) -> bool:
    return any(marker in env_name.upper() for marker in SECRET_MARKERS)


def user_config_path() -> Path:
    """Per-user config file: %APPDATA%\\oeleo\\oeleo.toml or ~/.config/oeleo/oeleo.toml."""
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"])
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "oeleo" / CONFIG_FILE_NAME


def find_config(path: PathLike | None = None) -> Path | None:
    """Return the config file to use, or None if there is none.

    Order: ``path`` if given, then ``$OELEO_CONFIG``, then ``./oeleo.toml``,
    then the per-user file. A path given explicitly (argument or variable)
    must exist.
    """
    explicit = path or os.environ.get(CONFIG_ENV_VAR)
    if explicit:
        explicit = Path(explicit).expanduser()
        if not explicit.is_file():
            raise FileNotFoundError(f"oeleo config file not found: {explicit}")
        return explicit
    for candidate in (Path.cwd() / CONFIG_FILE_NAME, user_config_path()):
        if candidate.is_file():
            return candidate
    return None


def read_config(path: PathLike) -> Config:
    """Read a config file and check its tables and value types."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
    config: Config = {}
    for section, table in data.items():
        if section not in SECTIONS:
            raise ValueError(
                f"{path}: unknown table [{section}]; expected one of "
                + ", ".join(f"[{s}]" for s in SECTIONS)
            )
        if not isinstance(table, dict):
            raise ValueError(f"{path}: '{section}' must be a table")
        for key, value in table.items():
            _check_value(f"{path}: [{section}] {key}", value)
        config[section] = dict(table)
    return config


def _check_value(where: str, value) -> None:
    if isinstance(value, (str, bool, int, float)):
        return
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return
    raise ValueError(
        f"{where}: values must be text, numbers, true/false or a list of text"
    )


def _to_env_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ";".join(value)
    return str(value)


def config_to_env(config: Config) -> dict[str, str]:
    """Turn a config into environment variable names and string values."""
    env = {}
    for section, table in config.items():
        prefix = SECTIONS[section]
        for key, value in table.items():
            env[prefix + key.upper()] = _to_env_value(value)
    return env


def env_to_config(
    env: Mapping[str, str] | None = None, include_secrets: bool = False
) -> Config:
    """Collect OELEO_* and OA_* variables into a config (values stay text)."""
    env = os.environ if env is None else env
    config: Config = {}
    for name in sorted(env):
        if name in _NOT_SETTINGS or (is_secret(name) and not include_secrets):
            continue
        for section, prefix in SECTIONS.items():
            if name.startswith(prefix) and len(name) > len(prefix):
                key = name[len(prefix) :].lower()
                config.setdefault(section, {})[key] = env[name]
                break
    return config


def load_env_file(
    env_file: PathLike | None = None, config: PathLike | None = None
) -> Path | None:
    """Load a ``.env`` file the safe way for the command line and the GUI.

    - ``env_file`` given: load exactly that file.
    - else, with an explicit ``config`` (as installed services use): load only
      ``secrets.env`` next to that config file.
    - else, with a ``.env`` in the current folder: load only that. Parent
      folders are not searched, because they may be writable by other users.
    - else: load ``secrets.env`` next to the config file that
      :func:`find_config` finds, for example through ``$OELEO_CONFIG``.

    ``secrets.env`` is for passwords and client secrets. It is skipped if it
    does not exist or this user may not read it: the installer makes it
    readable by SYSTEM and administrators only. It is never combined with a
    ``.env``, which could send those passwords to another server.

    Returns the file that was loaded, or None.

    Raises:
        FileNotFoundError: ``env_file``, or the file in ``$OELEO_CONFIG``, does
            not exist.
    """
    import dotenv

    if env_file:
        path = Path(env_file)
    elif config:
        path = Path(config).expanduser().with_name(SECRETS_FILE_NAME)
    else:
        path = Path.cwd() / ".env"
        if not path.is_file() and (found := find_config()):
            path = found.with_name(SECRETS_FILE_NAME)
    if not path.is_file():
        if env_file:
            raise FileNotFoundError(f".env file not found: {path}")
        return None
    try:
        dotenv.load_dotenv(path)
    except PermissionError:
        if env_file:
            raise
        log.debug(f"No permission to read {path}; secrets not loaded")
        return None
    return path


def apply_config(path: PathLike | None = None, override: bool = False) -> Path | None:
    """Load the config file into ``os.environ``.

    Variables that are already set are kept unless ``override`` is true.
    Returns the file that was used, or None when no config file was found.
    """
    found = find_config(path)
    if found is None:
        return None
    for name, value in config_to_env(read_config(found)).items():
        if override or name not in os.environ:
            os.environ[name] = value
    log.debug(f"Loaded config from {found}")
    return found


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    # JSON string escapes are valid TOML basic-string escapes.
    return json.dumps(str(value), ensure_ascii=False)


def dumps_config(config: Config) -> str:
    """Write a config as TOML text."""
    lines: list[str] = []
    for section in SECTIONS:
        table = config.get(section)
        if not table:
            continue
        if lines:
            lines.append("")
        lines.append(f"[{section}]")
        for key in sorted(table):
            _check_value(f"[{section}] {key}", table[key])
            lines.append(f"{key} = {_toml_value(table[key])}")
    return "\n".join(lines) + "\n"


def write_config(config: Config, path: PathLike) -> Path:
    """Write a config file, replacing it in one step (temporary file + rename)."""
    unknown = set(config) - set(SECTIONS)
    if unknown:
        raise ValueError(f"unknown config tables: {sorted(unknown)}")
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(dumps_config(config), encoding="utf-8")
    os.replace(tmp, path)
    return path


def current_settings(mask_secrets: bool = True) -> dict[str, str]:
    """The OELEO_* and OA_* variables in effect now (secrets masked)."""
    settings = {}
    for name in sorted(os.environ):
        if any(name.startswith(p) for p in SECTIONS.values()):
            value = os.environ[name]
            settings[name] = "********" if mask_secrets and is_secret(name) else value
    return settings
