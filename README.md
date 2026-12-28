# dejavu

Soak-aware APT upgrades for Debian and Ubuntu, with health checks, verified `.deb` rollbacks, and automatic quarantine.

`dejavu` is a replacement for `unattended-upgrades`. Instead of installing newly released packages right away and hoping nothing breaks, `dejavu`:

1. Tracks when each new package version was first seen.
2. Waits for a configurable **soak period** before installing non-security updates (security updates can install immediately or soak separately).
3. Snapshots currently installed packages into local `.deb` backups with SHA-256 checksums before upgrading.
4. Runs your health checks before upgrading, right after upgrading, and again after a reboot.
5. Automatically rolls back to the saved `.deb`s and **quarantines** the bad version if a health check fails, so the next run will not repeat the same broken upgrade.

## Requirements

- Debian or Ubuntu with `systemd`
- Python 3.11+
- System packages (installed automatically by `scripts/install.sh`): `python3-venv`, `python3-apt`, `dpkg-repack`, `update-notifier-common`, and optional `fzf` (for `dejavu search`)

## Installation

```bash
git clone https://github.com/himaththegeek/dejavu.git
cd dejavu
sudo ./scripts/install.sh
```

The installer:

- Creates a virtualenv in `/opt/dejavu/venv` and symlinks `/usr/local/bin/dejavu`
- Creates `/etc/dejavu/config.toml` (`chmod 600`), `/var/lib/dejavu`, and `/var/log/dejavu`
- Disables APT's built-in `unattended-upgrades` via `/etc/apt/apt.conf.d/99dejavu`
- Installs and enables `dejavu.timer` and `dejavu-postboot.service`

The hourly timer is enabled but **not started** until you review your config.

![dejavu installer output](docs/images/install.png)

## First-Time Setup

1. Edit the config file (validated before saving, like `visudo`):

   ```bash
   sudo dejavu edit
   ```

2. Run the preflight check:

   ```bash
   sudo dejavu doctor
   ```

3. If you configured a Discord webhook, test it:

   ```bash
   sudo dejavu notify-test
   ```

4. Preview what would be upgraded without changing anything:

   ```bash
   sudo dejavu plan
   sudo dejavu run --dry-run
   ```

5. Optionally test a single package first:

   ```bash
   sudo dejavu --verbose run --force --only <package-name>
   ```

6. Start the hourly timer and verify status:

   ```bash
   sudo systemctl start dejavu.timer
   dejavu next-run
   sudo dejavu status
   ```

## How an Upgrade Run Works

When `dejavu run` executes (manually or from `dejavu.timer`):

1. Loads `/etc/dejavu/config.toml`, verifies file permissions, and acquires `/run/dejavu.lock`.
2. Checks whether the current time is inside your maintenance window (skipped with `--force` or `--dry-run`).
3. Runs `apt-get update` and records newly seen package versions in `/var/lib/dejavu/state.db`.
4. Filters upgradable packages using `exclude`, `quarantine`, soak days, and `--only`.
5. Checks minimum free disk space (`min_free_disk_mb`) and runs pre-upgrade health checks. If anything is already unhealthy, the run stops before touching packages.
6. Backs up currently installed versions using `dpkg-repack` (falling back to `apt-get download`) and records SHA-256 hashes in SQLite. Any package that cannot be backed up is skipped.
7. Downloads all selected packages (`--download-only`), then installs them with `--no-remove` and `--force-confold`.
8. Runs post-upgrade health checks. If any check fails:
   - Quarantines the upgraded package versions.
   - Verifies backup `.deb` SHA-256 hashes and rolls back (if `auto_rollback = true`).
   - Exits with code `2`.
9. On success, prunes older backup generations (`backup_keep`), checks if a reboot or systemd service restarts are needed, sends a Discord summary (if configured), and schedules a reboot if `auto_reboot = true`.
10. After a reboot, `dejavu-postboot.service` runs `dejavu postboot`. If health checks fail for a run from the last 24 hours, it quarantines and rolls back automatically.

## Screenshots

### Plan (`dejavu plan`)

![dejavu plan showing upgradable packages, soak age, and install decisions](docs/images/plan.png)

### Live Upgrade and Restart Detection (`dejavu run`)

![dejavu run saving backups and streaming APT progress](docs/images/run.png)

![dejavu run completion with reboot and outdated library detection](docs/images/run1.png)

### System Status and Preflight (`dejavu status`, `dejavu doctor`)

![dejavu status overview](docs/images/status.png)

![dejavu doctor preflight check](docs/images/doctor.png)

### Interactive Search (`dejavu search`)

![dejavu search interactive fzf picker](docs/images/search.png)

## Commands

Add `-v` / `--verbose` before any subcommand to print log lines to the terminal. Most commands accept `-c <path>` to use an alternate config file and `--json` for machine-readable output.

### Daily Use

| Command           | Root | What it does                                                                                                |
| ----------------- | ---- | ----------------------------------------------------------------------------------------------------------- |
| `dejavu plan`     | Yes  | Updates APT lists and shows upgradable packages, soak age, tags, and decisions (`-n 0` for all).            |
| `dejavu search`   | Yes  | Interactive fuzzy search over upgradable packages with `fzf`.                                               |
| `dejavu run`      | Yes  | Runs the upgrade pipeline. Flags: `--dry-run`, `--only pkg1,pkg2`, `--no-backup`, `--force`, `--no-notify`. |
| `dejavu next-run` | No   | Shows `dejavu.timer` status, next trigger time, and maintenance window (use `sudo` to read `0600` config).  |
| `dejavu edit`     | Yes  | Edits `config.toml` in a temporary `0600` file and validates TOML before replacing the live file.           |

### Operations and Recovery

| Command              | Root | What it does                                                                                             |
| -------------------- | ---- | -------------------------------------------------------------------------------------------------------- |
| `dejavu doctor`      | Yes  | Checks config, file permissions, dependencies, systemd units, free disk space, and quarantine state.     |
| `dejavu status`      | Yes  | Shows timer, window, last run, reboot/restart status, quarantine count, backups, and notification state. |
| `dejavu check`       | Yes  | Runs configured health checks immediately.                                                               |
| `dejavu rollback`    | Yes  | Rolls back the latest run (or `--run-id <id>`, optionally `--only pkg1,pkg2`).                           |
| `dejavu backups`     | Yes  | Lists saved `.deb` backup generations and disk usage.                                                    |
| `dejavu prune`       | Yes  | Removes older backup generations (`-k <keep>`, `--dry-run`, `-l` to list).                               |
| `dejavu quarantine`  | Yes  | Lists quarantined versions, or clears them with `--clear <pkg>` or `--clear-all`.                        |
| `dejavu postboot`    | Yes  | Runs post-reboot verification and rolls back recent failed runs.                                         |
| `dejavu history`     | Yes  | Shows recent upgrade runs (`-n <limit>`).                                                                |
| `dejavu restarts`    | No   | Checks `/var/run/reboot-required` and systemd services still mapping deleted `.so` libraries.            |
| `dejavu notify-test` | Yes  | Sends a test message to Discord.                                                                         |
| `dejavu paths`       | Yes  | Prints resolved paths for config, database, backups, lock file, and log file.                            |

## Configuration

Configuration lives in `/etc/dejavu/config.toml` (see [config.example.toml](config.example.toml)). Unknown keys are rejected at startup so typos fail early.

In TOML, place all top-level settings above `[tags]` and `[[checks]]`.

```toml
security_soak_days = 0
other_soak_days = 3
min_free_disk_mb = 500
# exclude = ["docker-*", "postgresql-*"]

# Maintenance window (omit all three to allow upgrades at any time)
window_days = ["sat", "sun"]
window_start = "02:00"
window_end = "05:00"

# Backups and rollback
backup = true
# backup_only = ["linux-image-*", "nginx", "openssh-server"]
backup_keep = 1
auto_rollback = true
auto_reboot = false

# Notifications (keep config.toml at chmod 600)
# discord_webhook = "https://discord.com/api/webhooks/<ID>/<TOKEN>"
notify_on_scan = true

log_file = "/var/log/dejavu/dejavu.log"
log_level = "info"

[tags]
"libc6" = "CORE"
"systemd" = "CORE"
"dbus" = "CORE"
"openssh-server" = "SSH"

[[checks]]
name = "ssh service"
type = "systemd"
unit = "ssh"

[[checks]]
name = "ssh port"
type = "tcp"
host = "127.0.0.1"
port = 22
```

### Key Settings

- `security_soak_days` (default `0`): Days a security update must be seen before installing.
- `other_soak_days` (default `3`): Days a regular update must be seen before installing.
- `exclude` (default `[]`): Glob patterns skipped during automated runs.
- `min_free_disk_mb` (default `500`): Minimum free space required on `/`, `/var/cache/apt/archives`, and `backup_dir` (`0` disables).
- `window_days`, `window_start`, `window_end`: Allowed weekdays (`mon`–`sun`) and 24-hour time range. Overnight windows like `"22:00"` to `"04:00"` are supported.
- `backup` (default `true`), `backup_only` (default `[]`), `backup_keep` (default `1`, `0` keeps all): Controls `.deb` snapshots and pruning.
- `auto_rollback` (default `true`): Automatically downgrade on post-upgrade or post-boot check failure.
- `auto_reboot` (default `false`): Runs `shutdown -r +1` when a reboot is required after a successful upgrade.
- `discord_webhook` (default `""`), `notify_on_scan` (default `true`): Optional Discord embeds for scans, upgrades, and failures.
- `log_file` (default `"/var/log/dejavu/dejavu.log"`), `log_level` (`debug`, `info`, `warning`, `error`): Rotating log file (1 MB x 5 backups; `""` disables).
- `lock_path`, `db_path`, `backup_dir`: Override default paths under `/run` and `/var/lib/dejavu`.

### Health Check Types

- `systemd`: `unit = "ssh"` — passes if `systemctl is-active` returns 0.
- `http`: `url = "http://127.0.0.1:8080/health"` — passes on `2xx`/`3xx` (does not follow redirects).
- `tcp`: `host = "127.0.0.1"`, `port = 22` — passes if a TCP connection succeeds.
- `command`: `command = ["test", "-f", "/run/ok"]` — passes on exit code 0 (30s timeout). Prefer a list of arguments over a shell string so no shell is invoked.

## Security Notes

- Keep `/etc/dejavu/config.toml` owned by `root:root` with mode `0600` (especially if it holds a Discord webhook).
- `dejavu` fails closed if the config file, backup directory, or state database is a symlink or group/world-writable, and refuses to run `command` checks from a non-root-owned config.
- Backup `.deb` files are SHA-256 hashed at backup time and verified before any rollback runs.
- Subprocesses run with a fixed `PATH` (`/usr/sbin:/usr/bin:/sbin:/bin`), and webhook URLs are never printed in logs or error messages.

## Systemd Units and Exit Codes

- `dejavu.timer`: Fires hourly (`RandomizedDelaySec=10min`, `Persistent=true`). `dejavu` itself decides whether the maintenance window is open.
- `dejavu.service`: Runs `/usr/local/bin/dejavu --verbose run` with `UMask=0077` and `ProtectHome=yes`.
- `dejavu-postboot.service`: Runs `/usr/local/bin/dejavu --verbose postboot` on boot.

Check logs with:

```bash
sudo journalctl -u dejavu.service -u dejavu-postboot.service -n 100
```

Exit codes:

- `0`: Success (upgraded cleanly, nothing ready, outside maintenance window, or healthy).
- `1`: Config, permission, lock, disk space, APT, or pre-upgrade check error.
- `2`: Post-upgrade or post-boot health checks failed.

## Updating

Pull the latest changes and re-run the installer from your cloned repo:

```bash
cd dejavu
git pull
sudo ./scripts/install.sh
sudo dejavu doctor
```

`install.sh` keeps your existing `/etc/dejavu/config.toml`, SQLite state, and `.deb` backups intact while updating the Python package and systemd units.

For a quick Python-only update when systemd units have not changed:

```bash
cd dejavu
git pull
sudo /opt/dejavu/venv/bin/pip install --no-cache-dir --upgrade --force-reinstall .
```

## Uninstallation

```bash
sudo ./scripts/uninstall.sh        # prompts for confirmation
sudo ./scripts/uninstall.sh --yes  # non-interactive
```

This removes `/opt/dejavu`, `/usr/local/bin/dejavu`, the systemd units, `/etc/apt/apt.conf.d/99dejavu`, `/etc/dejavu`, `/var/lib/dejavu`, `/var/log/dejavu`, and `/run/dejavu.lock`, and re-enables APT's `unattended-upgrades`.

## Development

```bash
PYTHONPATH=src .venv/bin/python -m pytest -v
.venv/bin/ruff check src tests
```

## License

MIT (see [LICENSE](LICENSE)).
