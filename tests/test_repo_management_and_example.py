"""Tests for envseal add, remove, and example commands."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from envseal.cli import app
from envseal.config import Config, Repo

runner = CliRunner()


def test_add_and_remove_repo(tmp_path: Path, monkeypatch) -> None:
    config_file = tmp_path / "config.yaml"
    vault_dir = tmp_path / "vault"
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()

    Config(vault_path=vault_dir, repos=[Repo(name="repo-a", path=repo_a)]).save(config_file)
    monkeypatch.setattr(Config, "get_config_path", classmethod(lambda cls: config_file))

    # Add repo-b
    res = runner.invoke(app, ["add", str(repo_b)])
    assert res.exit_code == 0, res.output
    loaded = Config.load(config_file)
    assert [r.name for r in loaded.repos] == ["repo-a", "repo-b"]

    # Reject duplicate name or duplicate path
    dup_name = runner.invoke(app, ["add", str(tmp_path), "--name", "repo-b"])
    assert dup_name.exit_code == 1
    dup_path = runner.invoke(app, ["add", str(repo_b), "--name", "repo-b-alias"])
    assert dup_path.exit_code == 1

    # Remove repo-b
    rem = runner.invoke(app, ["remove", "repo-b"])
    assert rem.exit_code == 0, rem.output
    loaded_after = Config.load(config_file)
    assert [r.name for r in loaded_after.repos] == ["repo-a"]

    # Reject removing missing repo
    rem_missing = runner.invoke(app, ["remove", "does-not-exist"])
    assert rem_missing.exit_code == 1


def test_example_command_strips_all_secret_values(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    secret_val = "sk-live-super-secret-value-99999"
    env_file.write_text(f"Z_KEY={secret_val}\nAPI_TOKEN=tok_abc123\n")

    # --stdout mode
    res_stdout = runner.invoke(app, ["example", str(env_file), "--stdout"])
    assert res_stdout.exit_code == 0, res_stdout.output
    assert "API_TOKEN=" in res_stdout.stdout
    assert "Z_KEY=" in res_stdout.stdout
    assert secret_val not in res_stdout.stdout
    assert "tok_abc123" not in res_stdout.stdout

    # Default output file
    res_write = runner.invoke(app, ["example", str(env_file)])
    assert res_write.exit_code == 0, res_write.output
    dest = tmp_path / ".env.example"
    assert dest.exists()
    content = dest.read_text()
    assert "API_TOKEN=\nZ_KEY=\n" in content
    assert secret_val not in content

    # Refuse overwrite without --force
    res_refuse = runner.invoke(app, ["example", str(env_file)])
    assert res_refuse.exit_code == 1

    # Overwrite with --force
    res_force = runner.invoke(app, ["example", str(env_file), "--force"])
    assert res_force.exit_code == 0, res_force.output

    # Passing a directory fails cleanly with a helpful error
    res_dir = runner.invoke(app, ["example", str(tmp_path)])
    assert res_dir.exit_code == 1
    assert "Expected a .env file" in res_dir.output
