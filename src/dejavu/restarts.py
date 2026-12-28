import os
import re

SERVICE_RE = re.compile(r"/([^/\s]+\.service)$")
IGNORED_SERVICES = {"dejavu.service", "dejavu-postboot.service"}


def reboot_needed(path="/var/run/reboot-required"):
    return os.path.exists(path)


def reboot_reasons(path="/var/run/reboot-required.pkgs"):
    # the packages that asked for the reboot, one per line, no duplicates
    if not os.path.exists(path):
        return []
    with open(path) as f:
        lines = f.read().splitlines()
    names = []
    for line in lines:
        line = line.strip()
        if line != "" and line not in names:
            names.append(line)
    return names


def _has_deleted_shared_lib(maps_path):
    try:
        with open(maps_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "(deleted)" not in line:
                    continue
                # match shared libraries like /usr/lib/.../libssl.so.3 (deleted)
                if ".so" not in line:
                    continue
                if "/memfd:" in line or "/tmp/" in line or "/dev/shm/" in line:
                    continue
                return True
    except OSError:
        return False
    return False


def _service_from_cgroup(cgroup_path):
    try:
        with open(cgroup_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.strip().split(":", 2)
                if len(parts) != 3:
                    continue
                cgroup = parts[2]
                if "user.slice" in cgroup:
                    continue
                match = SERVICE_RE.search(cgroup)
                if match:
                    return match.group(1)
    except OSError:
        return None
    return None


def services_needing_restart(proc_root="/proc"):
    # finds systemd services still mapping deleted shared libraries after upgrades
    if not os.path.isdir(proc_root):
        return []
    services = set()
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return []

    for entry in entries:
        if not entry.isdigit():
            continue
        pid_dir = os.path.join(proc_root, entry)
        if not _has_deleted_shared_lib(os.path.join(pid_dir, "maps")):
            continue
        service = _service_from_cgroup(os.path.join(pid_dir, "cgroup"))
        if service is not None and service not in IGNORED_SERVICES:
            services.add(service)
    return sorted(services)
