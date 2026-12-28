import hashlib
import os
import re
import select
import shutil
import subprocess
import tempfile

SAFE_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
VALID_PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-:]*$")


def apt_env():
    # never ask questions, always English output, sanitized PATH
    return dict(os.environ, DEBIAN_FRONTEND="noninteractive", LC_ALL="C", PATH=SAFE_PATH)


def is_valid_pkg_name(name):
    return isinstance(name, str) and VALID_PKG_RE.match(name) is not None


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def specs(packages):
    # turns packages into ["curl=2.0", "openssl=3.1"]
    result = []
    for pkg in packages:
        result.append(pkg["name"] + "=" + pkg["new_version"])
    return result


def download_command(packages):
    return ["apt-get", "install", "--download-only", "-y", "--no-remove", "--"] + specs(packages)


def upgrade_command(packages):
    return [
        "apt-get",
        "install",
        "-y",
        "--no-remove",
        "-o",
        "Dpkg::Options::=--force-confold",  # keep the user's edited config files
        "--",
    ] + specs(packages)


def run_command(command):
    # streams the output to the screen. returns 0 on success
    result = subprocess.run(command, env=apt_env(), stdin=subprocess.DEVNULL, check=False)
    return result.returncode

def run_quiet(command):
    # runs a command, keeps its output, returns the exit code and the text
    result = subprocess.run(
        command,
        env=apt_env(),
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=False
    )
    return {"code": result.returncode, "output": result.stdout + result.stderr}


# ---- saving the old versions, for rollback ----

def get_deb_version(deb_path):
    # asks dpkg what version is inside a .deb file
    result = subprocess.run(
        ["dpkg-deb", "-f", "--", deb_path, "Version"],
        env=apt_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def folder_has_version(folder, version):
    # True if a .deb in this folder has exactly this version
    for filename in os.listdir(folder):
        if filename.endswith(".deb") and get_deb_version(os.path.join(folder, filename)) == version:
            return True
    return False


def clear_debs(folder):
    # remove half-good files so rollback never sees two versions
    for filename in os.listdir(folder):
        if filename.endswith(".deb"):
            os.remove(os.path.join(folder, filename))


def save_one_deb(pkg, folder):
    # try 1: rebuild a .deb from what is installed right now
    try:
        result = subprocess.run(
            ["dpkg-repack", pkg["name"]],
            cwd=folder,
            env=apt_env(),
            capture_output=True,
            check=False
        )
        if result.returncode == 0 and folder_has_version(folder, pkg["old_version"]):
            return True
    except FileNotFoundError:
        pass  # dpkg-repack is not installed, fall through to try 2

    clear_debs(folder)

    # try 2: the original file from the mirror (only works if it still has it)
    command = ["apt-get", "download", "--", pkg["name"] + "=" + pkg["old_version"]]
    result = subprocess.run(command, cwd=folder, env=apt_env(), capture_output=True, check=False)
    return result.returncode == 0 and folder_has_version(folder, pkg["old_version"])


def hash_folder_debs(folder):
    hashes = {}
    if not os.path.isdir(folder):
        return hashes
    for filename in sorted(os.listdir(folder)):
        if filename.endswith(".deb"):
            full = os.path.join(folder, filename)
            if not os.path.islink(full) and os.path.isfile(full):
                hashes[filename] = sha256_file(full)
    return hashes


def save_old_debs(packages, backup_dir, run_time):
    # one folder per package: backup_dir/<run_time>/<name>/
    # returns the names we could NOT save
    os.makedirs(backup_dir, mode=0o700, exist_ok=True)
    failed = []
    for pkg in packages:
        if not is_valid_pkg_name(pkg["name"]):
            failed.append(pkg["name"])
            continue
        folder = os.path.join(backup_dir, str(run_time), pkg["name"])
        os.makedirs(folder, mode=0o700, exist_ok=True)
        if not save_one_deb(pkg, folder):
            failed.append(pkg["name"])
    return failed


def collect_backup_hashes(packages, backup_dir, run_time):
    result = {}
    for pkg in packages:
        if not is_valid_pkg_name(pkg["name"]):
            continue
        folder = os.path.join(backup_dir, str(run_time), pkg["name"])
        hashes = hash_folder_debs(folder)
        if len(hashes) > 0:
            result[pkg["name"]] = hashes
    return result


def list_backup_runs(backup_dir):
    # returns backup run IDs (newest first), ignoring non-numeric entries
    if not os.path.isdir(backup_dir):
        return []
    runs = []
    for entry in os.listdir(backup_dir):
        if entry.isdigit() and os.path.isdir(os.path.join(backup_dir, entry)):
            runs.append(int(entry))
    runs.sort(reverse=True)
    return runs


def folder_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for filename in files:
            try:
                total += os.path.getsize(os.path.join(root, filename))
            except OSError:
                pass
    return total


def prune_backups(backup_dir, keep=1, dry_run=False):
    # keeps the newest `keep` backup generations and removes older .deb folders
    runs = list_backup_runs(backup_dir)
    if keep <= 0:
        return {"kept": runs, "removed": [], "freed_bytes": 0}

    kept = runs[:keep]
    to_remove = runs[keep:]
    freed = 0
    for run_id in to_remove:
        folder = os.path.join(backup_dir, str(run_id))
        freed += folder_size(folder)
        if not dry_run:
            shutil.rmtree(folder)

    return {"kept": kept, "removed": to_remove, "freed_bytes": freed}


def describe_backup_runs(backup_dir):
    # returns details for each saved backup generation, newest first
    runs = list_backup_runs(backup_dir)
    details = []
    for run_id in runs:
        run_folder = os.path.join(backup_dir, str(run_id))
        packages = []
        deb_count = 0
        for entry in sorted(os.listdir(run_folder)):
            pkg_folder = os.path.join(run_folder, entry)
            if not os.path.isdir(pkg_folder):
                continue
            debs = [f for f in os.listdir(pkg_folder) if f.endswith(".deb")]
            if len(debs) > 0:
                packages.append(entry)
                deb_count += len(debs)
        details.append(
            {
                "run_id": run_id,
                "packages": packages,
                "deb_count": deb_count,
                "size_bytes": folder_size(run_folder),
            }
        )
    return details


def _nearest_existing_path(path):
    current = os.path.abspath(path)
    while not os.path.exists(current):
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return current


def check_disk_space(paths, min_free_mb):
    # checks available free space on each path (resolving missing dirs to nearest parent)
    results = []
    seen_targets = set()
    for path in paths:
        target = _nearest_existing_path(path)
        if target in seen_targets:
            continue
        seen_targets.add(target)
        try:
            usage = shutil.disk_usage(target)
            free_mb = usage.free // (1024 * 1024)
            ok = min_free_mb <= 0 or free_mb >= min_free_mb
            results.append({"path": path, "checked_path": target, "free_mb": free_mb, "ok": ok})
        except OSError:
            results.append({"path": path, "checked_path": target, "free_mb": 0, "ok": False})
    return results


# ---- live progress while apt works ----

def parse_status_line(line):
    # "pmstatus:cpio:33.3:Unpacking cpio (2.1) over (2.0) ..."
    # "dlstatus:1:0.0:Retrieving file 1 of 3"
    pieces = line.strip().split(":")
    if pieces[0] not in ("pmstatus", "dlstatus"):
        return None

    # the package name can contain ":" (like libssl3:amd64), so look for the number
    position = None
    for i in range(2, len(pieces)):
        try:
            float(pieces[i])
            position = i
            break
        except ValueError:
            pass
    if position is None:
        return None

    return {
        "kind": pieces[0],
        "name": ":".join(pieces[1:position]),
        "percent": float(pieces[position]),
        "text": ":".join(pieces[position + 1 :]),
    }


def run_with_progress(command, on_progress):
    # apt writes progress lines to an extra pipe, everything else goes to a temp file
    # that we only show if something fails
    with tempfile.TemporaryFile(mode="w+") as log:
        read_fd, write_fd = os.pipe()

        full = [command[0], "-o", "APT::Status-Fd=" + str(write_fd)] + command[1:]
        process = subprocess.Popen(
            full,
            env=apt_env(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            pass_fds=(write_fd,),
        )
        os.close(write_fd)  # only apt holds the writing end now

        buffer = ""
        while True:
            ready = select.select([read_fd], [], [], 0.2)[0]
            if ready:
                data = os.read(read_fd, 4096)
                if data == b"":
                    break  # apt closed its end, so it is finished
                buffer = buffer + data.decode("utf-8", errors="replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    progress = parse_status_line(line)
                    if progress is not None:
                        on_progress(progress)
            elif process.poll() is not None:
                break  # apt is gone, even if something else kept the pipe open

        os.close(read_fd)
        code = process.wait()
        log.seek(0)
        output = log.read()
    return {"code": code, "output": output}
