from dejavu.installer import list_backup_runs, prune_backups


def _make_run(backup_dir, run_id, size=100):
    folder = backup_dir / str(run_id) / "curl"
    folder.mkdir(parents=True)
    (folder / "curl_1.0_amd64.deb").write_bytes(b"x" * size)


def test_prune_after_two_runs_keeps_one_generation(tmp_path):
    _make_run(tmp_path, 1000, size=200)
    assert prune_backups(str(tmp_path), keep=1)["removed"] == []

    _make_run(tmp_path, 2000, size=300)
    result = prune_backups(str(tmp_path), keep=1)

    assert result["kept"] == [2000]
    assert result["removed"] == [1000]
    assert result["freed_bytes"] == 200
    assert not (tmp_path / "1000").exists()
    assert (tmp_path / "2000").exists()


def test_prune_dry_run_does_not_delete(tmp_path):
    _make_run(tmp_path, 1000, size=50)
    _make_run(tmp_path, 2000, size=50)

    result = prune_backups(str(tmp_path), keep=1, dry_run=True)
    assert result["removed"] == [1000]
    assert result["freed_bytes"] == 50
    assert (tmp_path / "1000").exists()


def test_prune_keep_zero_keeps_all(tmp_path):
    _make_run(tmp_path, 1000)
    _make_run(tmp_path, 2000)

    result = prune_backups(str(tmp_path), keep=0)
    assert result["removed"] == []
    assert result["kept"] == [2000, 1000]
    assert (tmp_path / "1000").exists()


def test_list_backup_runs_ignores_non_numeric(tmp_path):
    _make_run(tmp_path, 1000)
    (tmp_path / "notes").mkdir()
    (tmp_path / "README.txt").write_text("hi")

    assert list_backup_runs(str(tmp_path)) == [1000]
