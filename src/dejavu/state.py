import os
import sqlite3


def open_db(path):
    # refuse symlinks so a root run cannot be tricked into writing elsewhere
    if os.path.islink(path):
        raise PermissionError("refusing to open " + str(path) + ": symbolic link is unsafe")

    # make the folder if it doesn't exist yet
    folder = os.path.dirname(path)
    if folder != "":
        os.makedirs(folder, mode=0o700, exist_ok=True)

    # an existing file we can read but not write fails later, so say it now
    existed = os.path.exists(path)
    if existed and not os.access(path, os.W_OK):
        raise PermissionError("cannot write to " + str(path) + " (use sudo, or set db_path in your config)")

    # pre-create with 0600 and O_NOFOLLOW to avoid a creation-to-chmod race window
    if not existed:
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(path, flags, 0o600)
        os.close(fd)

    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS seen ("
        "name TEXT, version TEXT, first_seen INTEGER, "
        "PRIMARY KEY (name, version))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS upgrades ("
        "run_time INTEGER, name TEXT, old_version TEXT, "
        "new_version TEXT, status TEXT)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS quarantine ("
        "name TEXT, version TEXT, quarantined_at INTEGER, reason TEXT, "
        "PRIMARY KEY (name, version))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS backup_hashes ("
        "run_time INTEGER, name TEXT, filename TEXT, sha256 TEXT, "
        "PRIMARY KEY (run_time, name, filename))"
    )
    conn.commit()
    return conn


def record_seen(conn, packages, now):
    for pkg in packages:
        # INSERT OR IGNORE: if this name+version is already saved, do nothing
        conn.execute(
            "INSERT OR IGNORE INTO seen (name, version, first_seen) VALUES (?, ?, ?)",
            (pkg["name"], pkg["new_version"], now),
        )
    conn.commit()


def get_first_seen(conn, name, version):
    row = conn.execute(
        "SELECT first_seen FROM seen WHERE name = ? AND version = ?",
        (name, version),
    ).fetchone()
    if row is None:
        return None
    return row[0]


def save_upgrades(conn, packages, now):
    # write down what we are about to replace, BEFORE touching anything
    for pkg in packages:
        conn.execute(
            "INSERT INTO upgrades (run_time, name, old_version, new_version, status) "
            "VALUES (?, ?, ?, ?, ?)",
            (now, pkg["name"], pkg["old_version"], pkg["new_version"], "started"),
        )
    conn.commit()


def finish_upgrades(conn, now, status, names=None):
    # mark every row of this run (or only the given package names) with the new status
    if names is None:
        conn.execute("UPDATE upgrades SET status = ? WHERE run_time = ?", (status, now))
    else:
        for name in names:
            conn.execute(
                "UPDATE upgrades SET status = ? WHERE run_time = ? AND name = ?",
                (status, now, name),
            )
    conn.commit()

def get_run(conn, run_time):
    # all rows of one run, as a list of dicts
    rows = conn.execute(
        "SELECT name, old_version, new_version, status FROM upgrades WHERE run_time = ?",
        (run_time,),
    ).fetchall()
    result = []
    for row in rows:
        result.append(
            {
                "name": row[0],
                "old_version": row[1],
                "new_version": row[2],
                "status": row[3],
            }
        )
    return result


def get_last_run_time(conn):
    row = conn.execute("SELECT MAX(run_time) FROM upgrades").fetchone()
    return row[0]  # None if there are no runs yet

def get_history(conn, limit):
    # the latest runs, newest first
    rows = conn.execute(
        "SELECT run_time, COUNT(*), MIN(status) FROM upgrades "
        "GROUP BY run_time ORDER BY run_time DESC LIMIT ?",
        (limit,),
    ).fetchall()

    runs = []
    for row in rows:
        names = []
        for package in get_run(conn, row[0]):
            names.append(package["name"])
        names.sort()
        runs.append(
            {
                "run_time": row[0],
                "count": row[1],
                "status": row[2],
                "packages": names,
            }
        )
    return runs


def quarantine_packages(conn, packages, now, reason):
    # records (name, new_version) pairs that caused a rollback or unhealthy state
    for pkg in packages:
        conn.execute(
            "INSERT OR REPLACE INTO quarantine (name, version, quarantined_at, reason) "
            "VALUES (?, ?, ?, ?)",
            (pkg["name"], pkg["new_version"], now, reason),
        )
    conn.commit()


def is_quarantined(conn, name, version):
    row = conn.execute(
        "SELECT 1 FROM quarantine WHERE name = ? AND version = ?",
        (name, version),
    ).fetchone()
    return row is not None


def get_quarantined(conn):
    rows = conn.execute(
        "SELECT name, version, quarantined_at, reason FROM quarantine "
        "ORDER BY quarantined_at DESC, name ASC"
    ).fetchall()
    result = []
    for row in rows:
        result.append(
            {
                "name": row[0],
                "version": row[1],
                "quarantined_at": row[2],
                "reason": row[3],
            }
        )
    return result


def clear_quarantine(conn, name=None):
    # removes one package (all versions) or all quarantined entries; returns count removed
    if name is None:
        cursor = conn.execute("DELETE FROM quarantine")
    else:
        cursor = conn.execute("DELETE FROM quarantine WHERE name = ?", (name,))
    conn.commit()
    return cursor.rowcount


def save_backup_hashes(conn, run_time, hashes):
    # hashes: dict of {pkg_name: {filename: sha256_hex}}
    for pkg_name, files in hashes.items():
        for filename, digest in files.items():
            conn.execute(
                "INSERT OR REPLACE INTO backup_hashes (run_time, name, filename, sha256) "
                "VALUES (?, ?, ?, ?)",
                (run_time, pkg_name, filename, digest),
            )
    conn.commit()


def get_backup_hashes(conn, run_time, name):
    rows = conn.execute(
        "SELECT filename, sha256 FROM backup_hashes WHERE run_time = ? AND name = ?",
        (run_time, name),
    ).fetchall()
    return {row[0]: row[1] for row in rows}
