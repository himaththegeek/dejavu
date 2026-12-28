from dejavu.installer import download_command, parse_status_line, specs, upgrade_command

PKGS = [
    {"name": "curl", "new_version": "2.0"},
    {"name": "openssl", "new_version": "3.1"},
]


def test_specs():
    assert specs(PKGS) == ["curl=2.0", "openssl=3.1"]


def test_download_command():
    cmd = download_command(PKGS)
    assert "--download-only" in cmd
    assert "curl=2.0" in cmd


def test_upgrade_command_is_safe():
    cmd = upgrade_command(PKGS)
    assert "--no-remove" in cmd
    assert "Dpkg::Options::=--force-confold" in cmd
    assert "openssl=3.1" in cmd

def test_parse_status_line():
    line = "pmstatus:cpio:33.3333:Unpacking cpio (2.15+dfsg-1ubuntu2.1) over (2.15+dfsg-1ubuntu2) ..."
    result = parse_status_line(line)
    assert result["name"] == "cpio"
    assert result["percent"] == 33.3333
    assert result["text"].startswith("Unpacking cpio")


def test_parse_status_line_multiarch_name():
    result = parse_status_line("pmstatus:libssl3:amd64:50.0000:Configuring libssl3:amd64 (3.0.13)")
    assert result["name"] == "libssl3:amd64"
    assert result["percent"] == 50.0
    assert result["text"] == "Configuring libssl3:amd64 (3.0.13)"


def test_parse_status_line_ignores_other_lines():
    assert parse_status_line("hello world") is None
    assert parse_status_line("pmstatus:x:notanumber:text") is None
