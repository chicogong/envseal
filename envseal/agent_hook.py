"""AI coding agent PreToolUse hook to block accidental secret reads."""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SAFE_ENV_FILENAMES = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.schema",
        ".env.dist",
    }
)

SENSITIVE_PATH_SUFFIXES = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
)

FILE_TOOLS = frozenset({"Read", "Edit", "Write", "MultiEdit", "NotebookEdit"})
SEARCH_TOOLS = frozenset({"Grep", "Glob"})
BASH_TOOLS = frozenset({"Bash", "Shell", "RunCommand"})

_ENV_DUMP_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:(?:/usr/bin/|/bin/|command\s+)?(?:env|printenv)(?:\s|$)|export\s+-p(?:\s|$))"
)
_DOTENV_TOKEN_RE = re.compile(r"(?:^|[/\\])(\.env(?:\.[^/\\\s\"']+)?)$")
_INLINE_DOTENV_RE = re.compile(
    r"""(?:^|[\s"'`(=<>:/\\])(\.env(?:\.[A-Za-z0-9._-]+)?)(?=$|[\s"'`),;:|&])"""
)


@dataclass(frozen=True)
class HookDecision:
    """Result of evaluating an AI agent tool call."""

    allow: bool
    reason: str = ""

    def to_claude_json(self) -> str:
        """Serialize a deny decision in Claude Code PreToolUse JSON format."""
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow" if self.allow else "deny",
                "permissionDecisionReason": self.reason,
            }
        }
        return json.dumps(payload, ensure_ascii=False)


def is_sensitive_env_path(raw_path: str) -> bool:
    """Return True when a path targets a secret .env or key file, never safe templates."""
    cleaned = raw_path.strip().strip("'\"")
    if not cleaned:
        return False

    name = Path(cleaned).name.lower()
    if name in SAFE_ENV_FILENAMES:
        return False

    if name == ".env" or name.startswith(".env."):
        # Allow safe template suffixes while blocking real .env files.
        return not any(
            name.endswith(ext) for ext in (".example", ".sample", ".template", ".schema")
        )

    if name.endswith(".env"):
        return not any(
            name.endswith(ext)
            for ext in (".example.env", ".sample.env", ".template.env", ".schema.env")
        )

    normalized = cleaned.replace("\\", "/").lower()
    if "sops/age/keys.txt" in normalized or normalized.endswith("/age/keys.txt"):
        return True

    return any(name.endswith(suffix) for suffix in SENSITIVE_PATH_SUFFIXES)


def _command_touches_secret(command: str) -> str | None:
    """Inspect a shell command for direct .env reads, inline script reads, or env dumps."""
    stripped = command.strip()
    if not stripped:
        return None

    if _ENV_DUMP_RE.search(stripped):
        return (
            "Blocked raw environment dump (env/printenv/export -p). "
            "Use `envseal run -s VAR=ref -- <cmd>` instead of printing secrets."
        )

    try:
        tokens = shlex.split(stripped)
    except ValueError:
        tokens = stripped.split()

    for token in tokens:
        # Strip shell redirection prefixes like <.env or --file=.env
        candidate = token.lstrip("<>")
        if "=" in candidate and not candidate.startswith("="):
            _, candidate = candidate.split("=", 1)
        if is_sensitive_env_path(candidate):
            return (
                f"Blocked shell command referencing secret file '{Path(candidate).name}'. "
                "Inspect `.env.example` or inject secrets via `envseal run`."
            )
        match = _DOTENV_TOKEN_RE.search(candidate)
        if match and is_sensitive_env_path(match.group(1)):
            return (
                f"Blocked shell command referencing secret file '{match.group(1)}'. "
                "Inspect `.env.example` or inject secrets via `envseal run`."
            )

    for inline_match in _INLINE_DOTENV_RE.finditer(stripped):
        ref = inline_match.group(1)
        if is_sensitive_env_path(ref):
            return (
                f"Blocked inline command referencing secret file '{ref}'. "
                "Inspect `.env.example` or inject secrets via `envseal run`."
            )

    return None


def evaluate_tool_use(payload: dict[str, Any]) -> HookDecision:
    """Evaluate a Claude Code / agent PreToolUse payload without logging values."""
    tool_name = str(payload.get("tool_name", "")).strip()
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return HookDecision(allow=True)

    if tool_name in FILE_TOOLS:
        for key in ("file_path", "path", "notebook_path"):
            raw = tool_input.get(key)
            if isinstance(raw, str) and is_sensitive_env_path(raw):
                return HookDecision(
                    allow=False,
                    reason=(
                        f"EnvSeal blocked {tool_name} on '{Path(raw).name}'. "
                        "Read `.env.example` for key names or run via `envseal run`."
                    ),
                )
        return HookDecision(allow=True)

    if tool_name in SEARCH_TOOLS:
        for key in ("path", "glob", "pattern"):
            raw = tool_input.get(key)
            if isinstance(raw, str) and is_sensitive_env_path(raw):
                return HookDecision(
                    allow=False,
                    reason=(
                        f"EnvSeal blocked {tool_name} targeting '{Path(raw).name}'. "
                        "Search `.env.example` instead of plaintext secret files."
                    ),
                )
        return HookDecision(allow=True)

    if tool_name in BASH_TOOLS:
        command = tool_input.get("command")
        if isinstance(command, str):
            reason = _command_touches_secret(command)
            if isinstance(reason, str):
                return HookDecision(allow=False, reason=reason)
        return HookDecision(allow=True)

    return HookDecision(allow=True)


def format_claude_hook_config() -> str:
    """Return a ready-to-paste Claude Code PreToolUse hook configuration snippet."""
    config = {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Read|Edit|Write|Grep|Glob|Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "envseal guard agent-hook",
                        }
                    ],
                }
            ]
        }
    }
    return json.dumps(config, indent=2)
