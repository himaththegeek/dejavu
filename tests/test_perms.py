import os

from dejavu.perms import check_all_permissions, check_path_perms


def test_private_config_warns_when_readable_by_others(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("backup = true\n")
    os.chmod(cfg, 0o644)

    warnings = check_path_perms(str(cfg), "config file", private=True)
    assert len(warnings) == 1
    assert "chmod 600" in warnings[0]


def test_private_config_clean_at_600(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("backup = true\n")
    os.chmod(cfg, 0o600)

    assert check_path_perms(str(cfg), "config file", private=True) == []


def test_writable_db_and_backup_dir_warn(tmp_path):
    db = tmp_path / "state.db"
    db.write_text("")
    os.chmod(db, 0o666)

    backup_dir = tmp_path / "debs"
    backup_dir.mkdir()
    os.chmod(backup_dir, 0o777)

    config = {
        "config_file": None,
        "db_path": str(db),
        "backup_dir": str(backup_dir),
        "lock_path": str(tmp_path / "missing.lock"),
        "log_file": "",
    }
    warnings = check_all_permissions(config, require_root_owner=False)
    assert len(warnings) == 2
    assert any("chmod 600" in w and "database file" in w for w in warnings)
    assert any("chmod 700" in w and "backup directory" in w for w in warnings)


def test_symlink_warns(tmp_path):
    target = tmp_path / "real.toml"
    target.write_text("")
    link = tmp_path / "link.toml"
    os.symlink(target, link)

    warnings = check_path_perms(str(link), "config file", private=True)
    assert len(warnings) == 1
    assert "symbolic link" in warnings[0]


def test_non_root_owner_warns_when_required(tmp_path):
    if os.geteuid() == 0:
        return  # test only meaningful when running as non-root
    cfg = tmp_path / "config.toml"
    cfg.write_text("")
    os.chmod(cfg, 0o600)

    warnings = check_path_perms(str(cfg), "config file", private=True, require_root_owner=True)
    assert len(warnings) == 1
    assert "chown root:root" in warnings[0]
