"""Tests for the AI coding agent PreToolUse secret-read guard."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from envseal.agent_hook import (
    evaluate_tool_use,
    format_claude_hook_config,
    is_sensitive_env_path,
)
from envseal.cli import app

runner = CliRunner()


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "apps/web/.env",
        ".env.local",
        ".env.prod",
        ".env.production",
        ".env.staging",
        "/Users/dev/.config/sops/age/keys.txt",
        "certs/server.pem",
        "certs/private.key",
    ],
)
def test_is_sensitive_env_path_blocks_secrets(path: str) -> None:
    assert is_sensitive_env_path(path) is True


@pytest.mark.parametrize(
    "path",
    [
        ".env.example",
        "apps/web/.env.sample",
        ".env.template",
        ".env.schema",
        ".env.dist",
        "README.md",
        "src/config.py",
        "",
    ],
)
def test_is_sensitive_env_path_allows_safe_files(path: str) -> None:
    assert is_sensitive_env_path(path) is False


def test_evaluate_tool_use_blocks_read_and_edit_of_dotenv() -> None:
    decision = evaluate_tool_use(
        {"tool_name": "Read", "tool_input": {"file_path": "/repo/.env.local"}}
    )
    assert decision.allow is False
    assert ".env.local" in decision.reason
    parsed = json.loads(decision.to_claude_json())
    assert parsed["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_evaluate_tool_use_allows_read_of_env_example() -> None:
    decision = evaluate_tool_use(
        {"tool_name": "Read", "tool_input": {"file_path": "/repo/.env.example"}}
    )
    assert decision.allow is True


def test_evaluate_tool_use_blocks_grep_targeting_dotenv() -> None:
    decision = evaluate_tool_use(
        {"tool_name": "Grep", "tool_input": {"pattern": "API_KEY", "path": ".env.prod"}}
    )
    assert decision.allow is False


def test_evaluate_tool_use_blocks_bash_cat_dotenv_and_env_dump() -> None:
    for cmd in (
        "cat .env",
        "head -n 20 apps/api/.env.prod",
        "printenv",
        "echo hi && env",
        "/usr/bin/env",
        "export -p",
        "python3 -c \"print(open('.env').read())\"",
        "cat secrets/prod.env",
    ):
        decision = evaluate_tool_use({"tool_name": "Bash", "tool_input": {"command": cmd}})
        assert decision.allow is False, f"expected deny for: {cmd}"


def test_evaluate_tool_use_allows_safe_bash_commands() -> None:
    for cmd in (
        "cat .env.example",
        "pytest -q",
        "envseal run -s API_KEY=app/prod/api -- pytest",
        "python3 -c \"print(open('.env.example').read())\"",
        "cat prod.example.env",
    ):
        decision = evaluate_tool_use({"tool_name": "Bash", "tool_input": {"command": cmd}})
        assert decision.allow is True, f"expected allow for: {cmd}"


def test_cli_agent_hook_stdin_deny_and_allow() -> None:
    deny_payload = json.dumps({"tool_name": "Read", "tool_input": {"file_path": ".env"}})
    res_deny = runner.invoke(app, ["guard", "agent-hook"], input=deny_payload)
    assert res_deny.exit_code == 0
    out = json.loads(res_deny.stdout)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"

    allow_payload = json.dumps({"tool_name": "Read", "tool_input": {"file_path": ".env.example"}})
    res_allow = runner.invoke(app, ["guard", "agent-hook"], input=allow_payload)
    assert res_allow.exit_code == 0
    assert res_allow.stdout.strip() == ""

    res_bad = runner.invoke(app, ["guard", "agent-hook"], input="not-json")
    assert res_bad.exit_code == 0
    assert res_bad.stdout.strip() == ""


def test_cli_agent_hook_print_config() -> None:
    res = runner.invoke(app, ["guard", "agent-hook", "--print-config"])
    assert res.exit_code == 0
    parsed = json.loads(res.stdout)
    assert "PreToolUse" in parsed["hooks"]
    assert "envseal guard agent-hook" in format_claude_hook_config()
