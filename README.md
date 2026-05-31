# 🧹 docker-cleanup-script

![Bash](https://img.shields.io/badge/Bash-5.x-4EAA25?logo=gnubash&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?logo=python&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-required-2496ED?logo=docker&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow.svg)
![shellcheck](https://img.shields.io/badge/shellcheck-passing-brightgreen)

Comprehensive Docker resource cleanup toolkit. Keep your Docker host clean with
automated removal of stopped containers, dangling images, unused volumes, and
networks — from a single command or on a schedule.

---

## Before / After

```
BEFORE cleanup                     AFTER cleanup
──────────────────────────────     ──────────────────────────────
Filesystem       Size  Used Avail  Filesystem       Size  Used Avail
/dev/sda1         50G   38G   9G   /dev/sda1         50G   21G  26G
                                                          ↑
                                              17 GB freed 🎉
Stopped containers:  12            Stopped containers:   0
Dangling images:      8            Dangling images:      0
Unused volumes:       5            Unused volumes:       0
Unused networks:      3            Unused networks:      0
```

---

## Features

- **Two interfaces** — battle-tested Bash script (`cleanup.sh`) and a feature-rich
  Python CLI (`cleanup.py`) with JSON reporting.
- **Dry-run mode** — preview exactly what would be removed before touching anything.
- **Selective cleanup** — target only containers, only images (with optional age
  filter), only volumes, or only networks.
- **Full system prune** — equivalent to `docker system prune -af --volumes` with
  disk-usage report before *and* after.
- **Structured logging** — every run is appended to `/var/log/docker-cleanup.log`
  (or `~/docker-cleanup.log` as a fallback).
- **JSON report** — the Python tool writes a machine-readable report after each run.
- **Automation-ready** — `--force --quiet` flags are designed for cron / systemd.
- **Systemd timer** — ships with `.service` + `.timer` units for reliable scheduling.
- **shellcheck clean** — the Bash script passes `shellcheck` with zero warnings.

---

## Quick Start

```bash
# Clone the repository
git clone https://github.com/yourusername/docker-cleanup-script.git
cd docker-cleanup-script

# Make the script executable
chmod +x cleanup.sh

# Preview what would be removed (safe — no changes made)
./cleanup.sh --all --dry-run

# Remove everything unused, no prompts
./cleanup.sh --all --force
```

Python variant:

```bash
pip install -r requirements.txt

# Dry-run with JSON report
python cleanup.py --all --dry-run

# Remove dangling images older than 30 days
python cleanup.py --images --older-than 30
```

---

## Usage — cleanup.sh

```
Usage: cleanup.sh [OPTIONS]

OPTIONS
  --all              Remove stopped containers, dangling images, unused volumes
                     and networks (combines all resource-type flags)
  --containers       Remove only stopped/created containers
  --images           Remove dangling images
  --volumes          Remove unused named volumes
  --networks         Remove unused custom networks
  --system           Full system prune with disk-usage report before/after
  --dry-run          Print what would be removed without removing anything
  --force            Skip y/N confirmations (safe for cron/automation)
  --quiet            Suppress all output (only exit code is meaningful)
  --older-than N     Used with --images: also remove images older than N days
  --help, -h         Show this help and exit
```

### Realistic terminal output

```
$ ./cleanup.sh --all --dry-run

[INFO] Disk usage (BEFORE):
Filesystem      Size  Used Avail Use% Mounted on
/dev/sda1        50G   38G  9.2G  81% /

[INFO] Scanning for stopped/created containers...
[INFO] [DRY-RUN] Would remove 3 stopped container(s):
  - loving_ptolemy                created: 2024-01-12T08:23:14  status: exited
  - sad_newton                    created: 2024-01-05T14:10:01  status: exited
  - boring_gates                  created: 2023-12-28T22:55:40  status: exited

[INFO] Scanning for dangling images...
[INFO] [DRY-RUN] Would remove 5 image(s):
  - <none>:<none>                                    size: 256901120 bytes
  - <none>:<none>                                    size: 1288490188 bytes
  - myapp:build-cache                                size: 512000000 bytes
  - redis:6-alpine                                   size: 28311552 bytes
  - node:18-slim                                     size: 195264512 bytes

[INFO] Scanning for unused named volumes...
[INFO] [DRY-RUN] Would remove 2 unused volume(s):
  - postgres_data
  - redis_sessions

[INFO] Scanning for unused custom networks...
[INFO] [DRY-RUN] Would remove 2 unused network(s):
  - myapp_backend (a1b2c3d4e5f6)
  - staging_default (b2c3d4e5f6a1)

[INFO] Disk usage (AFTER):
(no changes were made in dry-run mode)
```

---

## Usage — cleanup.py

```
Usage: python cleanup.py [OPTIONS]

Options:
  --all                Remove all unused resources
  --containers         Remove stopped/created containers
  --images             Remove dangling images
  --volumes            Remove unused named volumes
  --networks           Remove unused custom networks
  --system             Full system prune
  --dry-run            Print what would be removed without removing
  --force              Skip y/N confirmation prompts
  --quiet              Suppress all output; use exit code only
  --older-than DAYS    With --images: also remove images older than DAYS days
  --output-file PATH   JSON report output path  [default: cleanup-report.json]
  -h, --help           Show this message and exit.
```

### Rich table output

```
$ python cleanup.py --all --dry-run

🐳 Docker Cleanup Toolkit
   Mode    : DRY-RUN (no changes will be made)
   Report  : cleanup-report.json

────────────────────────────────────────────────────────────────
  STOPPED CONTAINERS  (3 items)
────────────────────────────────────────────────────────────────
┌────────────────────────────────┬──────────┬──────────────────────┬──────────────┐
│ Name / ID                      │ Size     │ Age                  │ Status       │
├────────────────────────────────┼──────────┼──────────────────────┼──────────────┤
│ loving_ptolemy                 │ 45.2 MB  │ 3 days ago           │ exited       │
│ sad_newton                     │ 128.0 MB │ 1 week ago           │ exited       │
│ boring_gates                   │ 0.0 B    │ 2 weeks ago          │ created      │
└────────────────────────────────┴──────────┴──────────────────────┴──────────────┘

[DRY-RUN] Would remove 3 container(s)

────────────────────────────────────────────────────────────────
  IMAGES  (5 items)
────────────────────────────────────────────────────────────────
┌────────────────────────────────┬──────────┬──────────────────────┬──────────────┐
│ Name / ID                      │ Size     │ Age                  │ Status       │
├────────────────────────────────┼──────────┼──────────────────────┼──────────────┤
│ <none>:<none>                  │ 245.0 MB │ 5 days ago           │ dangling     │
│ <none>:<none>                  │ 1.2 GB   │ 10 days ago          │ dangling     │
│ myapp:build-cache              │ 488.3 MB │ 1 month ago          │ dangling     │
│ redis:6-alpine                 │ 27.0 MB  │ 2 months ago         │ old (>30d)   │
│ node:18-slim                   │ 186.2 MB │ 3 months ago         │ old (>30d)   │
└────────────────────────────────┴──────────┴──────────────────────┴──────────────┘

[DRY-RUN] Would remove 5 image(s)

════════════════════════════════════════════════════════════════
[DRY-RUN] Would free approximately 2.1 GB
   Containers removed : 3
   Images removed     : 5
   Volumes removed    : 0
   Networks removed   : 0

📄 Report written to: /home/user/project/cleanup-report.json
```

### JSON report format

```json
{
  "timestamp": "2024-01-15T10:30:00.000000+00:00",
  "dry_run": false,
  "removed": {
    "containers": [
      {"id": "a1b2c3d4e5f6", "name": "loving_ptolemy", "size_bytes": 47374182}
    ],
    "images": [
      {"id": "sha256:abc123", "name": "<none>:<none>", "size_bytes": 256901120}
    ],
    "volumes": [
      {"id": "postgres_data", "name": "postgres_data", "size_bytes": 0}
    ],
    "networks": [
      {"id": "a1b2c3d4e5f6", "name": "myapp_backend", "size_bytes": 0}
    ]
  },
  "space_freed_bytes": 304275302,
  "errors": []
}
```

---

## Automated Setup

### Cron (simple)

```bash
# Install for the current user
crontab cron/docker-cleanup.cron

# Or install system-wide
sudo cp cron/docker-cleanup.cron /etc/cron.d/docker-cleanup
sudo chmod 644 /etc/cron.d/docker-cleanup
```

Edit the cron file first to replace `/path/to/docker-cleanup-script` with the
actual path.

### systemd timer (recommended)

```bash
# Copy and enable the units
INSTALL_DIR=/opt/docker-cleanup-script

sudo cp cleanup.sh "${INSTALL_DIR}/"
sudo cp systemd/docker-cleanup.service /etc/systemd/system/
sudo cp systemd/docker-cleanup.timer   /etc/systemd/system/

# Edit the ExecStart path in the service file
sudo sed -i "s|/path/to/docker-cleanup-script|${INSTALL_DIR}|g" \
    /etc/systemd/system/docker-cleanup.service

sudo systemctl daemon-reload
sudo systemctl enable --now docker-cleanup.timer

# Verify
sudo systemctl list-timers docker-cleanup.timer
```

---

## Flag Reference

### cleanup.sh

| Flag | Description |
|---|---|
| `--all` | Remove stopped containers + dangling images + unused volumes + networks |
| `--containers` | Only stopped/created containers |
| `--images` | Only dangling images |
| `--volumes` | Only unused named volumes |
| `--networks` | Only unused custom networks |
| `--system` | `docker system prune -af --volumes` with disk report |
| `--dry-run` | Preview only, no changes |
| `--force` | Skip all y/N prompts |
| `--quiet` | Suppress all stdout/stderr output |
| `--older-than N` | Combined with `--images`: also remove images older than N days |
| `--help` | Show usage |

### cleanup.py

| Flag | Description |
|---|---|
| `--all` | Remove all unused resources |
| `--containers` | Stopped/created containers |
| `--images` | Dangling images |
| `--volumes` | Unused named volumes |
| `--networks` | Unused custom networks |
| `--system` | Full system prune |
| `--dry-run` | Preview only, no changes |
| `--force` | Skip all confirmations |
| `--quiet` | No output, exit code only |
| `--older-than DAYS` | With `--images`: remove images older than DAYS |
| `--output-file PATH` | JSON report path (default: `cleanup-report.json`) |

### Exit codes (both tools)

| Code | Meaning |
|---|---|
| `0` | Resources were successfully removed |
| `1` | Nothing to clean up |
| `2` | Docker not installed / daemon not running |
| `3` | Permission or runtime error |

---

## Troubleshooting

**`Cannot connect to Docker daemon`**
```bash
sudo systemctl start docker
# Or add your user to the docker group:
sudo usermod -aG docker $USER && newgrp docker
```

**`Permission denied` writing to `/var/log/docker-cleanup.log`**

The script falls back to `~/docker-cleanup.log` automatically.  To use the
system log path:
```bash
sudo touch /var/log/docker-cleanup.log
sudo chown $USER /var/log/docker-cleanup.log
```

**`date -d` not available (macOS)**

The `--older-than` filter uses GNU `date -d`.  On macOS, install GNU coreutils:
```bash
brew install coreutils
```

**`docker` Python package not installed**
```bash
pip install -r requirements.txt
```

**Running in CI without a Docker daemon**

Both tools check for a running daemon before doing anything and exit with code 2
if unavailable. The `--help` flag works without a daemon.

---

## License

MIT License — see [LICENSE](LICENSE) for details.
