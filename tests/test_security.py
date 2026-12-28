import os

import pytest

from dejavu.checks import check_command
from dejavu.config import is_valid_discord_webhook, load_config
from dejavu.installer import SAFE_PATH, apt_env, is_valid_pkg_name, sha256_file
from dejavu.logging_ import setup_logging
from dejavu.perms import check_critical_permissions, check_parent_dir_perms
from dejavu.rollback import do_rollback
from dejavu.state import open_db, save_backup_hashes, save_upgrades
from dejavu.ui import _fzf_env, _sanitize_text, console


def test_fzf_env_strips_default_opts_and_sanitizes_path(monkeypatch):
    monkeypatch.setenv("FZF_DEFAULT_OPTS", "--bind 'enter:execute(id)'")
    monkeypatch.setenv("FZF_DEFAULT_COMMAND", "echo pwned")
    monkeypatch.setenv("PATH", "/tmp/evil:/usr/bin")
    monkeypatch.setenv("SHELL", "/usr/bin/fish")

    env = _fzf_env()
    assert "FZF_DEFAULT_OPTS" not in env
    assert "FZF_DEFAULT_COMMAND" not in env
    assert env["PATH"] == SAFE_PATH
    assert env["SHELL"] == "/bin/sh"


def test_sanitize_text_strips_escape_and_control_chars():
    assert _sanitize_text("pkg\x1b[31mname\x00\n") == "pkg[31mname"


def test_apt_env_enforces_safe_path(monkeypatch):
    monkeypatch.setenv("PATH", "/tmp/hijack:/usr/bin")
    assert apt_env()["PATH"] == SAFE_PATH


def test_command_check_supports_argv_list_without_shell():
    assert check_command(["true"]) is True
    assert check_command(["false"]) is False


def test_config_rejects_empty_command_list(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[[checks]]\ntype = "command"\ncommand = []\n')
    with pytest.raises(ValueError):
        load_config(p)


def test_webhook_validation_strict_urlparse():
    assert is_valid_discord_webhook("https://discord.com/api/webhooks/123/abc") is True
    assert is_valid_discord_webhook("https://discordapp.com/api/webhooks/123/abc") is True
    assert is_valid_discord_webhook("http://discord.com/api/webhooks/123/abc") is False
    assert is_valid_discord_webhook("https://discord.com@evil.com/api/webhooks/123/abc") is False
    assert is_valid_discord_webhook("https://discord.com/api/webhooks/") is False


def test_critical_permissions_fail_closed_on_writable_config_and_backup_dir(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("backup = true\n")
    os.chmod(cfg, 0o666)

    bdir = tmp_path / "debs"
    bdir.mkdir()
    os.chmod(bdir, 0o777)

    errors = check_critical_permissions(
        {"config_file": str(cfg), "backup_dir": str(bdir), "checks": []},
        require_root_owner=False,
    )
    assert len(errors) == 2


def test_critical_permissions_fail_closed_on_writable_db(tmp_path):
    db = tmp_path / "state.db"
    db.write_text("")
    os.chmod(db, 0o666)

    errors = check_critical_permissions(
        {"db_path": str(db), "checks": []},
        require_root_owner=False,
    )
    assert len(errors) == 1
    assert "database file" in errors[0]


def test_parent_dir_perms_warns_on_world_writable_parent(tmp_path):
    parent = tmp_path / "open_dir"
    parent.mkdir()
    os.chmod(parent, 0o777)
    target = parent / "config.toml"
    target.write_text("")

    warnings = check_parent_dir_perms(str(target), "config file", require_root_owner=False)
    assert len(warnings) == 1
    assert "parent directory" in warnings[0]


def test_open_db_and_logging_refuse_symlinks(tmp_path):
    real = tmp_path / "real"
    real.write_text("")
    link = tmp_path / "link"
    os.symlink(real, link)

    with pytest.raises(PermissionError):
        open_db(str(link))

    problem = setup_logging(console, str(link), "info", False)
    assert "symbolic link" in problem


def test_rollback_rejects_tampered_deb_via_sha256(tmp_path):
    conn = open_db(tmp_path / "t.db")
    pkgs = [{"name": "curl", "old_version": "1.0", "new_version": "2.0"}]
    save_upgrades(conn, pkgs, 1000)

    deb_dir = tmp_path / "debs" / "1000" / "curl"
    deb_dir.mkdir(parents=True)
    deb_file = deb_dir / "curl_1.0_amd64.deb"
    deb_file.write_bytes(b"original-deb-bytes")

    save_backup_hashes(conn, 1000, {"curl": {deb_file.name: sha256_file(str(deb_file))}})

    # Tamper with the backed-up .deb after recording its hash
    deb_file.write_bytes(b"tampered-deb-bytes")

    result = do_rollback(conn, str(tmp_path / "debs"), 1000)
    assert result["ok"] is False
    assert "SHA-256 mismatch" in result["output"]


def test_is_valid_pkg_name():
    assert is_valid_pkg_name("libssl3:amd64") is True
    assert is_valid_pkg_name("g++-13") is True
    assert is_valid_pkg_name("-rf") is False
    assert is_valid_pkg_name("../etc") is False
