import http.client
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request

SAFE_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_HTTP_OPENER = urllib.request.build_opener(_NoRedirect)


def _safe_env():
    return dict(os.environ, PATH=SAFE_PATH)


def check_systemd(unit):
    # "systemctl is-active" exits with 0 only if the service is running
    result = subprocess.run(
        ["systemctl", "is-active", "--quiet", "--", unit],
        env=_safe_env(),
        check=False,
    )
    return result.returncode == 0


def check_http(url, timeout=5):
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return False
    try:
        with _HTTP_OPENER.open(url, timeout=timeout) as response:
            return 200 <= response.status < 400
    except urllib.error.HTTPError as error:
        # 3xx redirects are not followed (SSRF protection), but still count as reachable
        return 300 <= error.code < 400
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
        # connection refused, timeout, invalid response... all count as "not healthy"
        return False


def check_tcp(host, port, timeout=5):
    try:
        conn = socket.create_connection((host, port), timeout=timeout)
        conn.close()
        return True
    except OSError:
        return False


def check_command(command, timeout=30):
    try:
        if isinstance(command, list):
            result = subprocess.run(command, shell=False, env=_safe_env(), timeout=timeout, check=False)
        else:
            result = subprocess.run(command, shell=True, env=_safe_env(), timeout=timeout, check=False)
        return result.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def run_check(check):
    # check is a dict from the config, like {"type": "tcp", "host": "...", "port": 22}
    kind = check["type"]
    if kind == "systemd":
        ok = check_systemd(check["unit"])
    elif kind == "http":
        ok = check_http(check["url"])
    elif kind == "tcp":
        ok = check_tcp(check["host"], check["port"])
    elif kind == "command":
        ok = check_command(check["command"])
    else:
        raise ValueError("unknown check type: " + kind)
    return {"name": check.get("name", kind), "ok": ok}


def run_all_checks(checks, tries=3, wait=5):
    results = []
    for check in checks:
        for attempt in range(tries):
            result = run_check(check)
            if result["ok"]:
                break
            if attempt < tries - 1:
                time.sleep(wait)  # give the service a moment, then try again
        results.append(result)
    return results


def all_ok(results):
    for result in results:
        if not result["ok"]:
            return False
    return True
