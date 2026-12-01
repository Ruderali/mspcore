"""Read client settings from environment variables."""

from __future__ import annotations

import os
from collections.abc import Collection, Mapping
from typing import Callable, Optional

from .exceptions import ConfigurationError

__all__ = ["env_name", "read_env"]


def env_name(prefix: str, suffix: str) -> str:
    """Build ``PREFIX_SUFFIX`` (upper-cased; a trailing ``_`` on the prefix is optional)."""
    prefix = prefix.strip().rstrip("_").upper()
    return f"{prefix}_{suffix.upper()}" if prefix else suffix.upper()


def read_env(
    prefix: str,
    variables: Mapping[str, str],
    required: Collection[str] = (),
    *,
    converters: Optional[Mapping[str, Callable[[str], object]]] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> dict[str, object]:
    """Read ``{kwarg: PREFIX_SUFFIX}`` from the environment.

    Args:
        prefix: e.g. ``"WIDGETLY"``.
        variables: Maps a keyword argument name to its variable suffix,
            e.g. ``{"api_key": "API_KEY"}`` reads ``WIDGETLY_API_KEY``.
        required: Keyword names that must be present. Missing ones are reported together.
        converters: Optional per-keyword converters (e.g. ``{"timeout": float}``).
        environ: Mapping to read instead of ``os.environ`` (for tests).

    Returns:
        Keyword arguments for the variables that are set. Empty strings count as unset.

    Raises:
        ConfigurationError: If a required variable is missing or a converter fails.
    """
    env = os.environ if environ is None else environ
    converters = converters or {}
    values: dict[str, object] = {}
    missing: list[str] = []
    for kwarg, suffix in variables.items():
        name = env_name(prefix, suffix)
        raw = env.get(name)
        if raw is None or raw == "":
            if kwarg in required:
                missing.append(name)
            continue
        convert = converters.get(kwarg)
        if convert is None:
            values[kwarg] = raw
            continue
        try:
            values[kwarg] = convert(raw)
        except (TypeError, ValueError) as exc:
            raise ConfigurationError(f"Invalid value for {name}: {exc}") from exc
    if missing:
        raise ConfigurationError("Missing required environment variable(s): " + ", ".join(missing))
    return values
