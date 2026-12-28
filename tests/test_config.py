import pytest

from dejavu.config import find_config_file, load_config


def test_defaults():
    # no file given, so we should get the default
    config = load_config()
    assert config["other_soak_days"] == 3
    assert config["security_soak_days"] == 0


def test_override(tmp_path):
    # write a small config file and check it wins over the default
    p = tmp_path / "c.toml"
    p.write_text("other_soak_days = 7\n")
    config = load_config(p)
    assert config["other_soak_days"] == 7
    assert config["security_soak_days"] == 0  # untouched, still the default


def test_typo(tmp_path):
    # a misspelled setting should raise an error instead of being ignored
    p = tmp_path / "c.toml"
    p.write_text("secuirty_soak_days = 1\n")
    with pytest.raises(ValueError):
        load_config(p)


def test_default_tags():
    config = load_config()
    assert config["tags"]["libc6"] == "CORE"

def test_rollback_defaults():
    config = load_config()
    assert config["auto_rollback"] is True
    assert config["backup_dir"] == "/var/lib/dejavu/debs"


def test_find_config_file(tmp_path):
    present = tmp_path / "c.toml"
    present.write_text("")
    assert find_config_file(str(present)) == str(present)
    assert find_config_file(str(tmp_path / "nope.toml")) is None

def test_custom_tags(tmp_path):
    # a [tags] table in the file replaces the default list
    p = tmp_path / "c.toml"
    p.write_text('[tags]\n"nginx" = "WEB"\n')
    config = load_config(p)
    assert config["tags"] == {"nginx": "WEB"}


def test_default_checks_empty():
    assert load_config()["checks"] == []


def test_checks_loaded(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[[checks]]\nname = "web"\ntype = "tcp"\nhost = "127.0.0.1"\nport = 80\n')
    config = load_config(p)
    assert config["checks"][0]["port"] == 80


def test_check_missing_key(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[[checks]]\ntype = "tcp"\nhost = "127.0.0.1"\n')  # no port
    with pytest.raises(ValueError):
        load_config(p)


def test_check_unknown_type(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[[checks]]\ntype = "magic"\n')
    with pytest.raises(ValueError):
        load_config(p)




def test_auto_rollback_must_be_real_bool(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('auto_rollback = "false"\n')
    with pytest.raises(ValueError):
        load_config(p)

def test_reboot_defaults():
    assert load_config()["auto_reboot"] is False


def test_auto_reboot_must_be_real_bool(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('auto_reboot = "true"\n')
    with pytest.raises(ValueError):
        load_config(p)


def test_new_defaults():
    config = load_config()
    assert config["backup_only"] == []
    assert config["discord_webhook"] == ""
    assert config["window_days"] == []
    assert config["log_file"] == "/var/log/dejavu/dejavu.log"
    assert config["log_level"] == "info"


def test_webhook_must_look_like_discord(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('discord_webhook = "https://example.com/hook"\n')
    with pytest.raises(ValueError):
        load_config(p)


def test_webhook_accepted(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('discord_webhook = "https://discord.com/api/webhooks/1/abc"\n')
    assert load_config(p)["discord_webhook"] == "https://discord.com/api/webhooks/1/abc"


def test_bad_window_day(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('window_days = ["funday"]\n')
    with pytest.raises(ValueError):
        load_config(p)


def test_window_needs_both_times(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('window_start = "02:00"\n')
    with pytest.raises(ValueError):
        load_config(p)


def test_bad_log_level(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('log_level = "loud"\n')
    with pytest.raises(ValueError):
        load_config(p)


def test_backup_only_must_be_a_list(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('backup_only = "nginx"\n')
    with pytest.raises(ValueError):
        load_config(p)


def test_backup_keep_and_notify_on_scan_defaults():
    config = load_config()
    assert config["backup_keep"] == 1
    assert config["notify_on_scan"] is True


def test_backup_keep_rejects_negative_and_bool(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("backup_keep = -1\n")
    with pytest.raises(ValueError):
        load_config(p)

    p.write_text("backup_keep = true\n")
    with pytest.raises(ValueError):
        load_config(p)


def test_http_check_rejects_non_http_scheme(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[[checks]]\ntype = "http"\nurl = "file:///etc/passwd"\n')
    with pytest.raises(ValueError):
        load_config(p)


def test_tcp_check_rejects_invalid_port(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[[checks]]\ntype = "tcp"\nhost = "127.0.0.1"\nport = 70000\n')
    with pytest.raises(ValueError):
        load_config(p)


def test_webhook_rejects_whitespace(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('discord_webhook = "https://discord.com/api/webhooks/1/abc def"\n')
    with pytest.raises(ValueError):
        load_config(p)
