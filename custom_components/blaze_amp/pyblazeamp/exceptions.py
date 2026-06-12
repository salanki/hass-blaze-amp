"""Exceptions for the Blaze/Origin amplifier client."""

from __future__ import annotations


class BlazeAmpError(Exception):
    """Base error for all amplifier client failures."""


class BlazeAmpConnectionError(BlazeAmpError):
    """Raised when the TCP connection cannot be established or is lost."""


class BlazeAmpCommandError(BlazeAmpError):
    """Raised when the amplifier rejects a command.

    The amplifier replies with ``#<command>|Exx: message`` on failure; ``code``
    holds the ``Exx`` token when one is present.
    """

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code
