import os

from dejavu.installer import get_deb_version, is_valid_pkg_name, run_quiet, sha256_file
from dejavu.state import get_backup_hashes, get_run


def find_debs(backup_dir, run_time, name):
    if not is_valid_pkg_name(name):
        return []
    folder = os.path.join(backup_dir, str(run_time), name)
    if os.path.islink(folder) or not os.path.isdir(folder):
        return []
    found = []
    for filename in sorted(os.listdir(folder)):
        if filename.endswith(".deb"):
            full = os.path.join(folder, filename)
            if not os.path.islink(full) and os.path.isfile(full):
                found.append(full)
    return found


def rollback_command(debs):
    return [
        "apt-get",
        "install",
        "-y",
        "--allow-downgrades",  # without this apt refuses to go to an older version
        "--no-remove",
        "-o",
        "Dpkg::Options::=--force-confold",
        "--",
    ] + debs


def verify_debs(conn, run_time, row, found):
    # verifies SHA-256 hashes if recorded in SQLite; rejects tampered or unexpected .debs
    expected = get_backup_hashes(conn, run_time, row["name"])
    if len(expected) > 0:
        actual_names = {os.path.basename(p) for p in found}
        if actual_names != set(expected.keys()):
            return "backup file list mismatch for " + row["name"]
        for deb_path in found:
            fname = os.path.basename(deb_path)
            if sha256_file(deb_path) != expected[fname]:
                return "SHA-256 mismatch for " + fname + " (possible tampering)"
        return None

    # fallback for older runs created before hash recording: verify embedded deb version
    for deb_path in found:
        if get_deb_version(deb_path) != row["old_version"]:
            return "version mismatch in " + os.path.basename(deb_path)
    return None


def do_rollback(conn, backup_dir, run_time, only=None):
    debs = []
    missing = []
    for row in get_run(conn, run_time):
        if only is not None and row["name"] not in only:
            continue
        found = find_debs(backup_dir, run_time, row["name"])
        if len(found) == 0:
            missing.append(row["name"])
        else:
            err = verify_debs(conn, run_time, row, found)
            if err is not None:
                return {"ok": False, "missing": missing, "output": "integrity check failed: " + err}
            debs = debs + found

    if len(debs) == 0:
        return {"ok": False, "missing": missing, "output": ""}

    result = run_quiet(rollback_command(debs))
    return {"ok": result["code"] == 0, "missing": missing, "output": result["output"]}
