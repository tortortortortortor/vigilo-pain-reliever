"""Exception taxonomy.

This module is the anti-silent-failure mechanism. The whole point of this tool
is that it stays quiet when there is nothing to say -- which means "quiet" must
never be reachable by accident. Every failure mode gets a distinct type and a
distinct exit code, so "auth is broken" can never be rendered as "nothing new".

Rule enforced by review: no blanket `except Exception` in auth.py or client.py.
An empty result set may only ever come from a 200 response with an empty array.
"""

from __future__ import annotations


class VigiloError(Exception):
    """Base for everything this tool raises deliberately."""

    exit_code = 30


class AlreadyRunning(VigiloError):
    """Another run holds the lock. Not an error; the other run will do the work."""

    exit_code = 11


class TransientNetworkError(VigiloError):
    """Timeout, 429, or 5xx. Worth retrying later; not worth waking anyone."""

    exit_code = 20


class ConfigDriftError(VigiloError):
    """The portal changed under us.

    client_id / scope / redirect_uri were read out of a content-hashed bundle,
    so they will eventually move. Distinguishing drift from "no session" matters:
    /connect/authorize answers a valid silent request with a 302, and an invalid
    one with a 200 HTML error page. A 200 here means drift, never logged-out.
    """

    exit_code = 30


class AuthError(VigiloError):
    exit_code = 10


class SilentAuthFailed(AuthError):
    """prompt=none came back with login_required / interaction_required.

    Expected and routine -- it just means the SSO cookie has expired. Callers
    decide whether that escalates to a human.
    """

    def __init__(self, oidc_error: str, description: str | None = None) -> None:
        self.oidc_error = oidc_error
        self.description = description
        super().__init__(f"silent auth failed: {oidc_error}" + (f" ({description})" if description else ""))


class HumanInterventionRequired(AuthError):
    """BankID is needed. The only condition that should ever nag the human."""

    exit_code = 10


class TokenRejected(AuthError):
    """The BFF returned 401 for a token we believed was valid.

    Distinct from SilentAuthFailed: it means our expiry accounting is wrong, or
    the token's audience does not match the endpoint. Worth shouting about,
    because it will otherwise look like an empty inbox.
    """

    exit_code = 10
