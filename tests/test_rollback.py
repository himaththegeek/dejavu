from dejavu.installer import clear_debs
from dejavu.rollback import do_rollback, find_debs, rollback_command
from dejavu.state import open_db, save_upgrades


def test_find_debs(tmp_path):
    folder = tmp_path / "1000" / "curl"
    folder.mkdir(parents=True)
    (folder / "curl_1.0_amd64.deb").write_text("fake")
    (folder / "notes.txt").write_text("ignore me")

    found = find_debs(tmp_path, 1000, "curl")
    assert found == [str(folder / "curl_1.0_amd64.deb")]


def test_find_debs_missing_folder(tmp_path):
    assert find_debs(tmp_path, 1000, "curl") == []


def test_rollback_command_allows_downgrade():
    cmd = rollback_command(["/x/a.deb"])
    assert "--allow-downgrades" in cmd
    assert "/x/a.deb" in cmd


def test_rollback_without_saved_files_does_nothing(tmp_path):
    conn = open_db(tmp_path / "t.db")
    pkgs = [{"name": "curl", "old_version": "1.0", "new_version": "2.0"}]
    save_upgrades(conn, pkgs, 1000)

    result = do_rollback(conn, tmp_path / "debs", 1000)
    assert result == {"ok": False, "missing": ["curl"], "output": ""}


def test_clear_debs_only_removes_debs(tmp_path):
    (tmp_path / "a.deb").write_text("x")
    (tmp_path / "keep.txt").write_text("x")

    clear_debs(str(tmp_path))

    assert not (tmp_path / "a.deb").exists()
    assert (tmp_path / "keep.txt").exists()


def test_find_debs_rejects_path_traversal(tmp_path):
    assert find_debs(tmp_path, 1000, "../etc") == []
    assert find_debs(tmp_path, 1000, "a/b") == []


def test_rollback_only_filters_packages(tmp_path):
    conn = open_db(tmp_path / "t.db")
    pkgs = [
        {"name": "curl", "old_version": "1.0", "new_version": "2.0"},
        {"name": "sed", "old_version": "4.8", "new_version": "4.9"},
    ]
    save_upgrades(conn, pkgs, 1000)

    result = do_rollback(conn, tmp_path / "debs", 1000, only=["curl"])
    assert result == {"ok": False, "missing": ["curl"], "output": ""}
