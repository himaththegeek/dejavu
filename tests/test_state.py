from dejavu.state import (
    finish_upgrades,
    get_first_seen,
    get_history,
    get_last_run_time,
    get_run,
    open_db,
    record_seen,
    save_upgrades,
)


def test_first_seen_is_kept(tmp_path):
    conn = open_db(tmp_path / "t.db")
    pkgs = [{"name": "curl", "new_version": "2.0"}]

    record_seen(conn, pkgs, 1000)
    record_seen(conn, pkgs, 5000)  # seen again later, date must not change

    assert get_first_seen(conn, "curl", "2.0") == 1000


def test_new_version_gets_its_own_date(tmp_path):
    conn = open_db(tmp_path / "t.db")

    record_seen(conn, [{"name": "curl", "new_version": "2.0"}], 1000)
    record_seen(conn, [{"name": "curl", "new_version": "2.1"}], 5000)

    assert get_first_seen(conn, "curl", "2.0") == 1000
    assert get_first_seen(conn, "curl", "2.1") == 5000


def test_unknown_package_is_none(tmp_path):
    conn = open_db(tmp_path / "t.db")
    assert get_first_seen(conn, "nothing", "1.0") is None

def test_upgrade_rows_saved_and_finished(tmp_path):
    conn = open_db(tmp_path / "t.db")
    pkgs = [{"name": "curl", "old_version": "1.0", "new_version": "2.0"}]

    save_upgrades(conn, pkgs, 1000)
    row = conn.execute("SELECT name, old_version, status FROM upgrades").fetchone()
    assert row == ("curl", "1.0", "started")

    finish_upgrades(conn, 1000, "ok")
    row = conn.execute("SELECT status FROM upgrades").fetchone()
    assert row == ("ok",)

def test_get_run_and_last_run(tmp_path):
    conn = open_db(tmp_path / "t.db")
    assert get_last_run_time(conn) is None

    pkgs = [{"name": "curl", "old_version": "1.0", "new_version": "2.0"}]
    save_upgrades(conn, pkgs, 1000)
    save_upgrades(conn, pkgs, 2000)

    assert get_last_run_time(conn) == 2000
    rows = get_run(conn, 1000)
    assert rows[0]["name"] == "curl"
    assert rows[0]["old_version"] == "1.0"

def test_history(tmp_path):
    conn = open_db(tmp_path / "t.db")
    pkgs = [
        {"name": "curl", "old_version": "1.0", "new_version": "2.0"},
        {"name": "sed", "old_version": "1", "new_version": "2"},
    ]
    save_upgrades(conn, pkgs, 1000)
    finish_upgrades(conn, 1000, "ok")
    save_upgrades(conn, pkgs[:1], 2000)

    runs = get_history(conn, 10)
    assert runs[0]["run_time"] == 2000
    assert runs[0]["status"] == "started"
    assert runs[1]["count"] == 2
    assert runs[1]["packages"] == ["curl", "sed"]


def test_finish_upgrades_partial_names(tmp_path):
    conn = open_db(tmp_path / "t.db")
    pkgs = [
        {"name": "curl", "old_version": "1.0", "new_version": "2.0"},
        {"name": "sed", "old_version": "4.8", "new_version": "4.9"},
    ]
    save_upgrades(conn, pkgs, 1000)
    finish_upgrades(conn, 1000, "ok")
    finish_upgrades(conn, 1000, "rolled_back", names=["curl"])

    rows = {r["name"]: r["status"] for r in get_run(conn, 1000)}
    assert rows == {"curl": "rolled_back", "sed": "ok"}
