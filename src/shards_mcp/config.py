"""Credential sources for the gateway host and scoped clients."""
from __future__ import annotations

import os
from pathlib import Path
import stat


def admin_token_from_environment() -> str:
    direct = os.getenv("SHARDS_ADMIN_TOKEN", "")
    filename = os.getenv("SHARDS_ADMIN_TOKEN_FILE", "")
    if direct and filename:
        raise ValueError("Configure only one of SHARDS_ADMIN_TOKEN or SHARDS_ADMIN_TOKEN_FILE")
    if filename:
        path = Path(filename).expanduser()
        if path.is_symlink():
            raise ValueError("admin token file must not be a symbolic link")
        descriptor = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError("admin token must come from a regular file")
            if metadata.st_size > 4096:
                raise ValueError("admin token file exceeds maximum size")
            with os.fdopen(descriptor, "r", encoding="ascii") as stream:
                descriptor = -1
                token = stream.read(4097).strip()
        finally:
            if descriptor != -1:
                os.close(descriptor)
    else:
        token = direct
    if len(token) < 32 or len(set(token)) < 12:
        raise ValueError("bootstrap token must be >=32 characters with >=12 distinct characters")
    return token


class AgentTokenError(ValueError):
    """A safe-to-display error in the choice or contents of an agent credential."""


def agent_token_from_environment(filename: str | None = None) -> str:
    """Load one scoped credential, failing closed on ambiguous sources."""
    direct = os.getenv("SHARDS_AGENT_TOKEN", "")
    source = filename or os.getenv("SHARDS_AGENT_TOKEN_FILE", "")
    if direct and source:
        raise AgentTokenError("configure only one agent-token source")
    if source:
        path = Path(source).expanduser()
        if path.is_symlink():
            raise AgentTokenError("agent token file must not be a symlink")
        fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0))
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
                raise AgentTokenError("agent token must be a regular file of at most 4096 bytes")
            if os.name == "posix" and info.st_mode & 0o077:
                raise AgentTokenError("agent token file must not be group/world accessible")
            with os.fdopen(fd, "r", encoding="ascii", newline="") as stream:
                fd = -1
                token = stream.read(4097)
                # Token files written by the admin CLI may end in one newline.
                if token.endswith("\r\n"):
                    token = token[:-2]
                elif token.endswith("\n"):
                    token = token[:-1]
        finally:
            if fd != -1:
                os.close(fd)
    else:
        token = direct
    if len(token) > 4096 or any(not 33 <= ord(ch) <= 126 for ch in token):
        raise AgentTokenError("invalid agent token characters or size")
    if len(token) < 32:
        raise AgentTokenError("a scoped agent token of at least 32 characters is required")
    return token
