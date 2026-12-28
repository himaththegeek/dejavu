import socket

from dejavu.checks import all_ok, check_command, check_tcp, run_all_checks, run_check


def test_command_ok():
    assert check_command("true") is True


def test_command_fails():
    assert check_command("false") is False


def test_command_timeout():
    assert check_command("sleep 5", timeout=1) is False


def test_tcp_open_then_closed():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))  # port 0 = let the OS pick a free port
    server.listen(1)
    port = server.getsockname()[1]

    assert check_tcp("127.0.0.1", port) is True
    server.close()
    assert check_tcp("127.0.0.1", port) is False


def test_run_check_uses_name():
    result = run_check({"name": "mine", "type": "command", "command": "true"})
    assert result == {"name": "mine", "ok": True}


def test_run_all_checks_and_all_ok():
    checks = [
        {"name": "a", "type": "command", "command": "true"},
        {"name": "b", "type": "command", "command": "false"},
    ]
    results = run_all_checks(checks, tries=2, wait=0)
    assert results[0]["ok"] is True
    assert results[1]["ok"] is False
    assert all_ok(results) is False
