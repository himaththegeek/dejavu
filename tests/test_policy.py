from dejavu.policy import decide, matches_any, split_backup

DAY = 86400
CONFIG = {"security_soak_days": 0, "other_soak_days": 3}


def test_security_installs_immediately():
    pkg = {"security": True}
    result = decide(pkg, 1000, 1000, CONFIG)  # seen just now
    assert result["action"] == "install"


def test_normal_waits_when_new():
    pkg = {"security": False}
    result = decide(pkg, 0, 1 * DAY, CONFIG)  # seen 1 day ago
    assert result["action"] == "wait"
    assert result["days_left"] == 2


def test_normal_installs_after_soak():
    pkg = {"security": False}
    result = decide(pkg, 0, 3 * DAY, CONFIG)  # seen exactly 3 days ago
    assert result["action"] == "install"


def test_normal_installs_when_old():
    pkg = {"security": False}
    result = decide(pkg, 0, 10 * DAY, CONFIG)
    assert result["action"] == "install"

def test_matches_any_uses_wildcards():
    assert matches_any("linux-image-6.8.0", ["linux-image-*"]) is True
    assert matches_any("nginx", ["linux-image-*"]) is False


def test_split_backup_no_list_means_all():
    pkgs = [{"name": "a"}, {"name": "b"}]
    parts = split_backup(pkgs, [])
    assert parts["backup"] == pkgs
    assert parts["skip"] == []


def test_split_backup_with_list():
    pkgs = [{"name": "nginx"}, {"name": "curl"}]
    parts = split_backup(pkgs, ["nginx"])
    assert parts["backup"] == [{"name": "nginx"}]
    assert parts["skip"] == [{"name": "curl"}]
