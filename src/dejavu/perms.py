import os
import stat


def check_path_perms(path, label, private=False, is_dir=False, require_root_owner=False):
    # checks one existing file or folder for unsafe permissions, ownership, or symlinks
    if not path:
        return []
    try:
        st = os.lstat(path)
    except OSError:
        return []

    warnings = []
    if stat.S_ISLNK(st.st_mode):
        warnings.append(label + " (" + path + ") is a symbolic link, which is unsafe")
        return warnings

    if require_root_owner and st.st_uid != 0:
        warnings.append(label + " (" + path + ") is not owned by root. Run: chown root:root " + path)

    mode = stat.S_IMODE(st.st_mode)
    if private:
        if mode & 0o077 != 0:
            warnings.append(
                label
                + " ("
                + path
                + ") is accessible by other users (mode "
                + format(mode, "03o")
                + "). Run: chmod 600 "
                + path
            )
    else:
        if mode & 0o022 != 0:
            fix = "chmod 700 " if is_dir else "chmod 600 "
            warnings.append(
                label
                + " ("
                + path
                + ") is writable by other users (mode "
                + format(mode, "03o")
                + "). Run: "
                + fix
                + path
            )

    return warnings


def check_parent_dir_perms(path, label, require_root_owner=False):
    # checks that the parent directory cannot be abused to swap files
    if not path:
        return []
    parent = os.path.dirname(os.path.abspath(path))
    if not parent:
        return []
    try:
        st = os.lstat(parent)
    except OSError:
        return []

    warnings = []
    mode = stat.S_IMODE(st.st_mode)
    is_sticky = bool(st.st_mode & stat.S_ISVTX)
    if (mode & 0o022 != 0) and not is_sticky:
        warnings.append(
            "parent directory of "
            + label
            + " ("
            + parent
            + ") is writable by other users (mode "
            + format(mode, "03o")
            + "). Run: chmod 700 "
            + parent
        )
    if require_root_owner and st.st_uid != 0 and not is_sticky:
        warnings.append(
            "parent directory of "
            + label
            + " ("
            + parent
            + ") is not owned by root. Run: chown root:root "
            + parent
        )
    return warnings


def check_all_permissions(config, require_root_owner=None):
    # checks every file and folder dejavu uses by default
    if require_root_owner is None:
        require_root_owner = os.geteuid() == 0

    warnings = []
    targets = [
        (config.get("config_file"), "config file", True, False),
        (config.get("db_path"), "database file", False, False),
        (config.get("backup_dir"), "backup directory", False, True),
        (config.get("lock_path"), "lock file", False, False),
        (config.get("log_file"), "log file", False, False),
    ]
    seen_parents = set()
    for path, label, private, is_dir in targets:
        warnings.extend(
            check_path_perms(
                path,
                label,
                private=private,
                is_dir=is_dir,
                require_root_owner=require_root_owner,
            )
        )
        if path:
            parent = os.path.dirname(os.path.abspath(path))
            if parent not in seen_parents:
                seen_parents.add(parent)
                warnings.extend(check_parent_dir_perms(path, label, require_root_owner=require_root_owner))
    return warnings


def check_critical_permissions(config, require_root_owner=None):
    # returns blocking security errors that must fail closed (e.g. writable root config or symlink)
    if require_root_owner is None:
        require_root_owner = os.geteuid() == 0

    errors = []
    cfg_path = config.get("config_file")
    if cfg_path and os.path.lexists(cfg_path):
        st = os.lstat(cfg_path)
        mode = stat.S_IMODE(st.st_mode)
        if stat.S_ISLNK(st.st_mode):
            errors.append("refusing to use config file " + cfg_path + ": symbolic link is unsafe")
        elif mode & 0o022 != 0:
            errors.append(
                "refusing to use writable config file "
                + cfg_path
                + " (mode "
                + format(mode, "03o")
                + "). Run: chmod 600 "
                + cfg_path
            )
        elif require_root_owner and st.st_uid != 0 and any(c.get("type") == "command" for c in config.get("checks", [])):
            errors.append(
                "refusing to execute command checks from non-root-owned config "
                + cfg_path
                + ". Run: chown root:root "
                + cfg_path
            )

    backup_dir = config.get("backup_dir")
    if backup_dir and os.path.lexists(backup_dir):
        st = os.lstat(backup_dir)
        mode = stat.S_IMODE(st.st_mode)
        if stat.S_ISLNK(st.st_mode):
            errors.append("refusing to use backup directory " + backup_dir + ": symbolic link is unsafe")
        elif mode & 0o022 != 0:
            errors.append(
                "refusing to use writable backup directory "
                + backup_dir
                + " (mode "
                + format(mode, "03o")
                + "). Run: chmod 700 "
                + backup_dir
            )

    db_path = config.get("db_path")
    if db_path and os.path.lexists(db_path):
        st = os.lstat(db_path)
        mode = stat.S_IMODE(st.st_mode)
        if stat.S_ISLNK(st.st_mode):
            errors.append("refusing to use database file " + db_path + ": symbolic link is unsafe")
        elif mode & 0o022 != 0:
            errors.append(
                "refusing to use writable database file "
                + db_path
                + " (mode "
                + format(mode, "03o")
                + "). Run: chmod 600 "
                + db_path
            )
    return errors
