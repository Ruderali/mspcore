"""A string wrapper that keeps credentials out of reprs, logs and tracebacks."""

from __future__ import annotations

import hmac
from typing import Optional, Union

__all__ = ["SecretString", "reveal"]

_MASK = "**********"


class SecretString:
    """Wrap a credential so printing, logging or ``repr()`` never shows it.

    The value is only available through :meth:`get_secret_value`. Equality uses a
    constant-time comparison. ``SecretString`` is deliberately *not* hashable: hashing
    would make the secret usable as a dict key and leak timing information.

    Example:
        >>> key = SecretString("abc123")
        >>> key
        SecretString('**********')
        >>> key.get_secret_value()
        'abc123'
    """

    __slots__ = ("_value",)

    def __init__(self, value: Union[str, SecretString]) -> None:
        if isinstance(value, SecretString):
            value = value.get_secret_value()
        if not isinstance(value, str):
            raise TypeError(f"SecretString expects str, got {type(value).__name__}")
        self._value = value

    def get_secret_value(self) -> str:
        """Return the wrapped value. Call this only at the point of use."""
        return self._value

    def __repr__(self) -> str:
        return f"SecretString('{_MASK}')"

    def __str__(self) -> str:
        return _MASK

    def __len__(self) -> int:
        return len(self._value)

    def __bool__(self) -> bool:
        return bool(self._value)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, SecretString):
            return hmac.compare_digest(self._value.encode(), other._value.encode())
        return NotImplemented

    __hash__ = None  # type: ignore[assignment]

    def __reduce__(self) -> tuple[type[SecretString], tuple[str]]:
        # Keep pickling working (multiprocessing), without exposing the value in repr.
        return (SecretString, (self._value,))


def reveal(value: Union[str, SecretString, None]) -> Optional[str]:
    """Return the plain value of ``value`` whether or not it is wrapped.

    Handy inside auth code that accepts ``str | SecretString``.
    """
    if value is None:
        return None
    if isinstance(value, SecretString):
        return value.get_secret_value()
    return value
