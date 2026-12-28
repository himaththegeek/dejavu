from dejavu.config import load_config
from dejavu.installer import check_disk_space, describe_backup_runs
from dejavu.policy import decide
from dejavu.restarts import services_needing_restart
from dejavu.state import (
    clear_quarantine,
    get_quarantined,
    is_quarantined,
    open_db,
    quarantine_packages,
)


def test_quarantine_roundtrip(tmp_path):
    conn = open_db(tmp_path / "t.db")
    pkgs = [{"name": "nginx", "old_version": "1.0", "new_version": "1.1"}]
    quarantine_packages(conn, pkgs, 1000, "health checks failed (http)")

    assert is_quarantined(conn, "nginx", "1.1") is True
    assert is_quarantined(conn, "nginx", "1.2") is False

    entries = get_quarantined(conn)
    assert len(entries) == 1
    assert entries[0]["name"] == "nginx"
    assert entries[0]["version"] == "1.1"
    assert "http" in entries[0]["reason"]

    assert clear_quarantine(conn, "nginx") == 1
    assert is_quarantined(conn, "nginx", "1.1") is False


def test_quarantine_clear_all(tmp_path):
    conn = open_db(tmp_path / "t.db")
    quarantine_packages(
        conn,
        [
            {"name": "a", "new_version": "1"},
            {"name": "b", "new_version": "2"},
        ],
        1000,
        "failed",
    )
    assert clear_quarantine(conn) == 2
    assert get_quarantined(conn) == []


def test_policy_exclude_and_quarantine():
    cfg = load_config()
    cfg["exclude"] = ["docker-*", "postgresql-*"]

    docker_pkg = {"name": "docker-ce", "security": True}
    assert decide(docker_pkg, 0, 0, cfg) == {"action": "excluded", "days_left": 0}

    curl_pkg = {"name": "curl", "security": True}
    assert decide(curl_pkg, 0, 0, cfg, quarantined=True) == {"action": "quarantined", "days_left": 0}
    assert decide(curl_pkg, 0, 0, cfg, quarantined=False) == {"action": "install", "days_left": 0}


def test_config_exclude_and_min_free_disk_mb(tmp_path):
    cfg = load_config()
    assert cfg["exclude"] == []
    assert cfg["min_free_disk_mb"] == 500

    p = tmp_path / "c.toml"
    p.write_text('exclude = ["nvidia-*"]\nmin_free_disk_mb = 250\n')
    custom = load_config(p)
    assert custom["exclude"] == ["nvidia-*"]
    assert custom["min_free_disk_mb"] == 250


def test_check_disk_space(tmp_path):
    missing_dir = tmp_path / "nested" / "debs"
    results = check_disk_space([str(missing_dir)], min_free_mb=1)
    assert len(results) == 1
    assert results[0]["ok"] is True
    assert results[0]["free_mb"] >= 1

    too_high = check_disk_space([str(tmp_path)], min_free_mb=999_999_999)
    assert too_high[0]["ok"] is False


def test_describe_backup_runs(tmp_path):
    run1 = tmp_path / "1000" / "curl"
    run1.mkdir(parents=True)
    (run1 / "curl_1.0.deb").write_bytes(b"a" * 120)

    run2 = tmp_path / "2000" / "sed"
    run2.mkdir(parents=True)
    (run2 / "sed_4.8.deb").write_bytes(b"b" * 250)

    runs = describe_backup_runs(str(tmp_path))
    assert [r["run_id"] for r in runs] == [2000, 1000]
    assert runs[0]["packages"] == ["sed"]
    assert runs[0]["size_bytes"] == 250
    assert runs[1]["packages"] == ["curl"]
    assert runs[1]["size_bytes"] == 120


def test_services_needing_restart(tmp_path):
    # PID 100: ssh.service mapping a deleted libssl.so.3 -> should be detected
    pid100 = tmp_path / "100"
    pid100.mkdir()
    (pid100 / "maps").write_text(
        "7f0000-7f1000 r-xp 00000000 08:01 123 /usr/lib/x86_64-linux-gnu/libssl.so.3 (deleted)\n"
    )
    (pid100 / "cgroup").write_text("0::/system.slice/ssh.service\n")

    # PID 101: user.slice process -> ignored
    pid101 = tmp_path / "101"
    pid101.mkdir()
    (pid101 / "maps").write_text(
        "7f0000-7f1000 r-xp 00000000 08:01 124 /usr/lib/libfoo.so.1 (deleted)\n"
    )
    (pid101 / "cgroup").write_text("0::/user.slice/user-1000.slice/session-1.scope\n")

    # PID 102: nginx.service with no deleted .so -> not detected
    pid102 = tmp_path / "102"
    pid102.mkdir()
    (pid102 / "maps").write_text(
        "7f0000-7f1000 r-xp 00000000 08:01 125 /usr/lib/x86_64-linux-gnu/libssl.so.3\n"
    )
    (pid102 / "cgroup").write_text("0::/system.slice/nginx.service\n")

    assert services_needing_restart(str(tmp_path)) == ["ssh.service"]


def test_pick_editor_override_and_fallback(monkeypatch):
    from dejavu.cli import pick_editor

    assert pick_editor("sh -c") == ["sh", "-c"]
    monkeypatch.setenv("VISUAL", "nonexistent-editor-xyz")
    monkeypatch.setenv("EDITOR", "sh")
    assert pick_editor() == ["sh"]
