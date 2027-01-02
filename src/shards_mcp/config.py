"""Credential sources for the gateway host and scoped clients."""
from __future__ import annotations

import os
from pathlib import Path
import stat


# Credential files are only supported where the runtime can refuse symlinks
# atomically and enforce ownership/permission checks. Everywhere else the
# loader fails closed and the operator must use an environment variable.
_NO_FOLLOW = getattr(os, "O_NOFOLLOW", 0)
_CREDENTIAL_FILE_PLATFORMS = frozenset({"posix"})


def _open_credential_file(path: Path, error: type[ValueError]) -> int:
    if not _NO_FOLLOW:
        raise error("credential files require O_NOFOLLOW support on this platform")
    if os.name not in _CREDENTIAL_FILE_PLATFORMS:
        raise error("credential files are not supported on this platform; use the environment variable")
    if path.is_symlink():
        raise error("credential file must not be a symbolic link")
    descriptor = os.open(str(path), os.O_RDONLY | _NO_FOLLOW | getattr(os, "O_NONBLOCK", 0))
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise error("credential must come from a regular file")
        if info.st_size > 4096:
            raise error("credential file exceeds maximum size")
        if info.st_mode & 0o077:
            raise error("credential file must not be group/world accessible")
        if info.st_uid != os.geteuid():
            raise error("credential file must be owned by the current user")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _read_credential_file(path: Path, error: type[ValueError]) -> str:
    descriptor = _open_credential_file(path, error)
    with os.fdopen(descriptor, "r", encoding="ascii", newline="") as stream:
        return stream.read(4097)


def admin_token_from_environment() -> str:
    direct = os.getenv("SHARDS_ADMIN_TOKEN", "")
    filename = os.getenv("SHARDS_ADMIN_TOKEN_FILE", "")
    if direct and filename:
        raise ValueError("Configure only one of SHARDS_ADMIN_TOKEN or SHARDS_ADMIN_TOKEN_FILE")
    if filename:
        token = _read_credential_file(Path(filename).expanduser(), ValueError).strip()
    else:
        token = direct
    if len(token) < 32 or len(set(token)) < 12:
        raise ValueError("bootstrap token must be >=32 characters with >=12 distinct characters")
    return token


class AgentTokenError(ValueError):
    """A safe-to-display error in the choice or contents of an agent credential."""


def admin_token_candidates() -> list[str]:
    """Bootstrap secrets from the current environment that clients must never use.

    This is a client-side, best-effort control: it recognises only the
    administrator secrets this process can read. It cannot identify an
    arbitrary bootstrap credential that is not configured in the environment,
    which is why the gateway must keep enforcing authority server-side.
    """
    candidates = []
    direct = os.getenv("SHARDS_ADMIN_TOKEN", "")
    if direct:
        candidates.append(direct)
    if os.getenv("SHARDS_ADMIN_TOKEN_FILE", ""):
        try:
            candidates.append(admin_token_from_environment())
        except (ValueError, OSError):
            # An unusable bootstrap file cannot authenticate anything.
            pass
    return candidates


def _reject_bootstrap_reuse(token: str) -> None:
    if token and any(token == candidate for candidate in admin_token_candidates()):
        raise AgentTokenError("an administrator token cannot be used by the agent client")


def agent_token_from_environment(filename: str | None = None) -> str:
    """Load one scoped credential, failing closed on ambiguous sources."""
    direct = os.getenv("SHARDS_AGENT_TOKEN", "")
    configured = os.getenv("SHARDS_AGENT_TOKEN_FILE", "")
    if direct and (filename or configured):
        raise AgentTokenError("configure only one agent-token source")
    if filename and configured:
        # An explicit selector must never silently override the inherited one.
        raise AgentTokenError("configure only one agent-token source")
    source = filename or configured
    if source:
        path = Path(source).expanduser()
        admin_source = os.getenv("SHARDS_ADMIN_TOKEN_FILE", "")
        if admin_source and os.path.realpath(str(path)) == os.path.realpath(
                str(Path(admin_source).expanduser())):
            raise AgentTokenError("agent token file must not be the administrator token file")
        token = _read_credential_file(path, AgentTokenError)
        # Token files written by the admin CLI may end in one newline.
        if token.endswith("\r\n"):
            token = token[:-2]
        elif token.endswith("\n"):
            token = token[:-1]
    else:
        token = direct
    if len(token) > 4096 or any(not 33 <= ord(ch) <= 126 for ch in token):
        raise AgentTokenError("invalid agent token characters or size")
    if len(token) < 32:
        raise AgentTokenError("a scoped agent token of at least 32 characters is required")
    _reject_bootstrap_reuse(token)
    return token
