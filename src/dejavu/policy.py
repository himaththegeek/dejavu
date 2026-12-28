import fnmatch


def decide(pkg, first_seen, now, config, quarantined=False):
    # excluded packages are never upgraded automatically
    if matches_any(pkg.get("name", ""), config.get("exclude", [])):
        return {"action": "excluded", "days_left": 0}

    # versions that previously triggered a rollback or unhealthy state are skipped
    if quarantined:
        return {"action": "quarantined", "days_left": 0}

    # pick the waiting time for this kind of package
    if pkg["security"]:
        soak_days = config["security_soak_days"]
    else:
        soak_days = config["other_soak_days"]

    # how many full days since we first saw this version
    age_days = (now - first_seen) // 86400

    if age_days >= soak_days:
        return {"action": "install", "days_left": 0}
    return {"action": "wait", "days_left": soak_days - age_days}


def matches_any(name, patterns):
    # patterns can use wildcards, like "linux-image-*"
    for pattern in patterns:
        if fnmatch.fnmatch(name, pattern):
            return True
    return False


def split_backup(packages, backup_only):
    # no list means every package gets a backup
    if len(backup_only) == 0:
        return {"backup": list(packages), "skip": []}

    backup = []
    skip = []
    for pkg in packages:
        if matches_any(pkg["name"], backup_only):
            backup.append(pkg)
        else:
            skip.append(pkg)
    return {"backup": backup, "skip": skip}
