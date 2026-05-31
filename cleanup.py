#!/usr/bin/env python3
"""
Docker Cleanup Toolkit - Python Edition
Provides rich reporting and interactive cleanup of Docker resources.

Usage:
    python cleanup.py --all --dry-run
    python cleanup.py --images --older-than 30
    python cleanup.py --containers --force --quiet

Exit codes:
    0  Resources removed (or dry-run completed)
    1  Nothing to clean up
    2  Docker not available / connection error
    3  Permission / runtime error
"""

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

import click

try:
    import docker
    from docker.errors import APIError, DockerException, NotFound

    DOCKER_AVAILABLE = True
except ImportError:
    DOCKER_AVAILABLE = False


###############################################################################
# FORMATTING HELPERS
###############################################################################


def format_bytes(n: int) -> str:
    """Return a human-readable byte size string."""
    if n == 0:
        return "0 B"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024.0:
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} PB"


def _parse_docker_datetime(dt_str: str) -> Optional[datetime]:
    """Parse a Docker API datetime string into a timezone-aware datetime.

    Handles formats like:
      - 2024-01-15T10:30:00.123456789Z   (nanosecond precision)
      - 2024-01-15T10:30:00Z
      - 2024-01-15T10:30:00+00:00
      - 2024-01-15 10:30:00 +0000 UTC    (docker images --format)
    """
    if not dt_str:
        return None
    s = dt_str.strip()
    # Normalise "Z" → "+00:00"
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # Truncate sub-microsecond fractional seconds (Python max is 6 digits)
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        pass
    # Fallback: parse date-only prefix
    try:
        dt = datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=timezone.utc
        )
        return dt
    except ValueError:
        pass
    # docker images --format "{{.CreatedAt}}" → "2024-01-15 10:30:00 +0000 UTC"
    try:
        dt = datetime.strptime(s[:25], "%Y-%m-%d %H:%M:%S %z")
        return dt
    except ValueError:
        return None


def format_age(dt_input) -> str:
    """Return a human-readable relative time string (e.g. '3 days ago')."""
    if dt_input is None:
        return "unknown"
    if isinstance(dt_input, str):
        dt_input = _parse_docker_datetime(dt_input)
    if dt_input is None:
        return "unknown"
    now = datetime.now(timezone.utc)
    if dt_input.tzinfo is None:
        dt_input = dt_input.replace(tzinfo=timezone.utc)
    seconds = int((now - dt_input).total_seconds())
    if seconds < 0:
        return "just now"
    if seconds < 60:
        return f"{seconds}s ago"
    if seconds < 3600:
        m = seconds // 60
        return f"{m} min{'s' if m != 1 else ''} ago"
    if seconds < 86400:
        h = seconds // 3600
        return f"{h} hour{'s' if h != 1 else ''} ago"
    if seconds < 604800:
        d = seconds // 86400
        return f"{d} day{'s' if d != 1 else ''} ago"
    if seconds < 2_592_000:
        w = seconds // 604800
        return f"{w} week{'s' if w != 1 else ''} ago"
    if seconds < 31_536_000:
        mo = seconds // 2_592_000
        return f"{mo} month{'s' if mo != 1 else ''} ago"
    y = seconds // 31_536_000
    return f"{y} year{'s' if y != 1 else ''} ago"


###############################################################################
# TABLE RENDERING
###############################################################################


def print_table(headers: List[str], rows: List[List[str]]) -> None:
    """Print a Unicode box-drawing table to stdout."""
    if not rows:
        click.echo("  (none)")
        return

    col_widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            if i < len(col_widths):
                col_widths[i] = max(col_widths[i], len(str(cell)))

    def _sep(left: str, mid: str, right: str, fill: str = "─") -> str:
        return left + mid.join(fill * (w + 2) for w in col_widths) + right

    def _row(cells: List[str]) -> str:
        return (
            "│"
            + "│".join(f" {str(c):<{w}} " for c, w in zip(cells, col_widths))
            + "│"
        )

    click.echo(_sep("┌", "┬", "┐"))
    click.echo(_row(headers))
    click.echo(_sep("├", "┼", "┤"))
    for row in rows:
        click.echo(_row(row))
    click.echo(_sep("└", "┴", "┘"))


def display_resource_table(resource_type: str, items: List[dict]) -> None:
    """Print a summary table for a list of resource items."""
    click.echo(f"\n{'─' * 64}")
    noun = "item" if len(items) == 1 else "items"
    click.echo(f"  {resource_type.upper()}  ({len(items)} {noun})")
    click.echo(f"{'─' * 64}")
    if not items:
        click.echo("  (none)")
        return
    headers = ["Name / ID", "Size", "Age", "Status"]
    rows = [
        [
            item["name"][:30],
            item["size_fmt"],
            item["age"][:18],
            item["status"][:12],
        ]
        for item in items
    ]
    print_table(headers, rows)


###############################################################################
# INTERACTION
###############################################################################


def confirm_action(message: str, force: bool, quiet: bool) -> bool:
    """Ask the user for y/N confirmation.  Returns True if confirmed."""
    if force:
        return True
    if quiet:
        return False
    if not sys.stdin.isatty():
        click.echo(
            f"  [non-interactive] Use --force to skip confirmations. Skipping: {message}"
        )
        return False
    return click.confirm(message, default=False)


###############################################################################
# DOCKER CONNECTION
###############################################################################


def connect_docker() -> "docker.DockerClient":
    """Connect to the Docker daemon.  Exits with code 2 on failure."""
    try:
        client = docker.from_env()
        client.ping()
        return client
    except DockerException as exc:
        click.echo(f"ERROR: Cannot connect to Docker daemon: {exc}", err=True)
        sys.exit(2)


###############################################################################
# RESOURCE COLLECTORS
###############################################################################


def get_containers(client: "docker.DockerClient") -> List[dict]:
    """Return stopped/created containers with metadata."""
    items: List[dict] = []
    try:
        for status in ("exited", "created"):
            for c in client.containers.list(all=True, filters={"status": status}):
                if any(x["id"] == c.id for x in items):
                    continue
                created_str = c.attrs.get("Created", "")
                size_bytes = c.attrs.get("SizeRootFs") or 0
                items.append(
                    {
                        "id": c.id,
                        "short_id": c.short_id,
                        "name": c.name.lstrip("/"),
                        "status": c.status,
                        "created": created_str,
                        "size_bytes": size_bytes,
                        "age": format_age(created_str),
                        "size_fmt": format_bytes(size_bytes),
                    }
                )
    except DockerException as exc:
        click.echo(f"WARNING: Error listing containers: {exc}", err=True)
    return items


def get_images(client: "docker.DockerClient", older_than: int = 0) -> List[dict]:
    """Return dangling images (+ optionally old images) with metadata."""
    items: List[dict] = []
    seen: set = set()

    try:
        for image in client.images.list(filters={"dangling": True}):
            if image.id in seen:
                continue
            seen.add(image.id)
            created_str = image.attrs.get("Created", "")
            size_bytes = image.attrs.get("Size") or 0
            tags = image.tags or ["<none>:<none>"]
            items.append(
                {
                    "id": image.id,
                    "short_id": image.short_id,
                    "name": tags[0],
                    "status": "dangling",
                    "created": created_str,
                    "size_bytes": size_bytes,
                    "age": format_age(created_str),
                    "size_fmt": format_bytes(size_bytes),
                }
            )

        if older_than > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(days=older_than)
            for image in client.images.list(all=False):
                if image.id in seen:
                    continue
                created_str = image.attrs.get("Created", "")
                created_dt = _parse_docker_datetime(created_str)
                if created_dt and created_dt < cutoff:
                    seen.add(image.id)
                    size_bytes = image.attrs.get("Size") or 0
                    tags = image.tags or ["<none>:<none>"]
                    items.append(
                        {
                            "id": image.id,
                            "short_id": image.short_id,
                            "name": tags[0],
                            "status": f"old (>{older_than}d)",
                            "created": created_str,
                            "size_bytes": size_bytes,
                            "age": format_age(created_str),
                            "size_fmt": format_bytes(size_bytes),
                        }
                    )
    except DockerException as exc:
        click.echo(f"WARNING: Error listing images: {exc}", err=True)
    return items


def get_volumes(client: "docker.DockerClient") -> List[dict]:
    """Return unused (dangling) named volumes with metadata."""
    items: List[dict] = []
    try:
        for volume in client.volumes.list(filters={"dangling": True}):
            created_str = volume.attrs.get("CreatedAt", "")
            items.append(
                {
                    "id": volume.name,
                    "short_id": volume.name[:12],
                    "name": volume.name,
                    "status": "unused",
                    "created": created_str,
                    "size_bytes": 0,
                    "age": format_age(created_str),
                    "size_fmt": "N/A",
                }
            )
    except DockerException as exc:
        click.echo(f"WARNING: Error listing volumes: {exc}", err=True)
    return items


def get_networks(client: "docker.DockerClient") -> List[dict]:
    """Return unused custom networks (no connected containers) with metadata."""
    items: List[dict] = []
    try:
        for network in client.networks.list(filters={"type": "custom"}):
            container_count = len(network.attrs.get("Containers") or {})
            if container_count > 0:
                continue
            created_str = network.attrs.get("Created", "")
            items.append(
                {
                    "id": network.id,
                    "short_id": network.short_id,
                    "name": network.name,
                    "status": "unused",
                    "created": created_str,
                    "size_bytes": 0,
                    "age": format_age(created_str),
                    "size_fmt": "N/A",
                }
            )
    except DockerException as exc:
        click.echo(f"WARNING: Error listing networks: {exc}", err=True)
    return items


###############################################################################
# REMOVAL FUNCTIONS
###############################################################################


def remove_containers(
    client: "docker.DockerClient",
    containers: List[dict],
    dry_run: bool,
    force: bool,
    quiet: bool,
    report: dict,
) -> int:
    """Remove stopped containers.  Returns bytes freed."""
    if not containers:
        return 0
    if not quiet:
        display_resource_table("stopped containers", containers)
    if dry_run:
        if not quiet:
            click.echo(f"\n[DRY-RUN] Would remove {len(containers)} container(s)")
        for item in containers:
            report["removed"]["containers"].append(
                {"id": item["short_id"], "name": item["name"], "size_bytes": item["size_bytes"]}
            )
        return sum(c["size_bytes"] for c in containers)

    if not confirm_action(f"Remove {len(containers)} stopped container(s)?", force, quiet):
        return 0

    freed = 0
    for item in containers:
        try:
            c = client.containers.get(item["id"])
            c.remove(force=False)
            freed += item["size_bytes"]
            report["removed"]["containers"].append(
                {"id": item["short_id"], "name": item["name"], "size_bytes": item["size_bytes"]}
            )
            if not quiet:
                click.echo(f"  ✓ Removed container: {item['name']}")
        except NotFound:
            if not quiet:
                click.echo(f"  ⚠ Container not found (already removed?): {item['name']}")
        except DockerException as exc:
            msg = f"Failed to remove container {item['name']}: {exc}"
            report["errors"].append(msg)
            if not quiet:
                click.echo(f"  ✗ {msg}", err=True)
    return freed


def remove_images(
    client: "docker.DockerClient",
    images: List[dict],
    dry_run: bool,
    force: bool,
    quiet: bool,
    report: dict,
) -> int:
    """Remove images.  Returns bytes freed."""
    if not images:
        return 0
    if not quiet:
        display_resource_table("images", images)
    if dry_run:
        if not quiet:
            click.echo(f"\n[DRY-RUN] Would remove {len(images)} image(s)")
        for item in images:
            report["removed"]["images"].append(
                {"id": item["short_id"], "name": item["name"], "size_bytes": item["size_bytes"]}
            )
        return sum(i["size_bytes"] for i in images)

    if not confirm_action(f"Remove {len(images)} image(s)?", force, quiet):
        return 0

    freed = 0
    for item in images:
        try:
            client.images.remove(image=item["id"], force=False, noprune=False)
            freed += item["size_bytes"]
            report["removed"]["images"].append(
                {"id": item["short_id"], "name": item["name"], "size_bytes": item["size_bytes"]}
            )
            if not quiet:
                click.echo(f"  ✓ Removed image: {item['name']}")
        except NotFound:
            if not quiet:
                click.echo(f"  ⚠ Image not found (already removed?): {item['name']}")
        except DockerException as exc:
            msg = f"Failed to remove image {item['name']}: {exc}"
            report["errors"].append(msg)
            if not quiet:
                click.echo(f"  ✗ {msg}", err=True)
    return freed


def remove_volumes(
    client: "docker.DockerClient",
    volumes: List[dict],
    dry_run: bool,
    force: bool,
    quiet: bool,
    report: dict,
) -> int:
    """Remove unused volumes.  Returns 0 (size not available via API)."""
    if not volumes:
        return 0
    if not quiet:
        display_resource_table("unused volumes", volumes)
    if dry_run:
        if not quiet:
            click.echo(f"\n[DRY-RUN] Would remove {len(volumes)} volume(s)")
        for item in volumes:
            report["removed"]["volumes"].append(
                {"id": item["short_id"], "name": item["name"], "size_bytes": 0}
            )
        return 0

    if not confirm_action(
        f"Remove {len(volumes)} unused volume(s)? (DATA WILL BE PERMANENTLY LOST!)",
        force,
        quiet,
    ):
        return 0

    for item in volumes:
        try:
            v = client.volumes.get(item["id"])
            v.remove(force=False)
            report["removed"]["volumes"].append(
                {"id": item["short_id"], "name": item["name"], "size_bytes": 0}
            )
            if not quiet:
                click.echo(f"  ✓ Removed volume: {item['name']}")
        except NotFound:
            if not quiet:
                click.echo(f"  ⚠ Volume not found (already removed?): {item['name']}")
        except DockerException as exc:
            msg = f"Failed to remove volume {item['name']}: {exc}"
            report["errors"].append(msg)
            if not quiet:
                click.echo(f"  ✗ {msg}", err=True)
    return 0


def remove_networks(
    client: "docker.DockerClient",
    networks: List[dict],
    dry_run: bool,
    force: bool,
    quiet: bool,
    report: dict,
) -> int:
    """Remove unused networks.  Returns 0."""
    if not networks:
        return 0
    if not quiet:
        display_resource_table("unused networks", networks)
    if dry_run:
        if not quiet:
            click.echo(f"\n[DRY-RUN] Would remove {len(networks)} network(s)")
        for item in networks:
            report["removed"]["networks"].append(
                {"id": item["short_id"], "name": item["name"], "size_bytes": 0}
            )
        return 0

    if not confirm_action(f"Remove {len(networks)} unused network(s)?", force, quiet):
        return 0

    for item in networks:
        try:
            n = client.networks.get(item["id"])
            n.remove()
            report["removed"]["networks"].append(
                {"id": item["short_id"], "name": item["name"], "size_bytes": 0}
            )
            if not quiet:
                click.echo(f"  ✓ Removed network: {item['name']}")
        except NotFound:
            if not quiet:
                click.echo(f"  ⚠ Network not found (already removed?): {item['name']}")
        except DockerException as exc:
            msg = f"Failed to remove network {item['name']}: {exc}"
            report["errors"].append(msg)
            if not quiet:
                click.echo(f"  ✗ {msg}", err=True)
    return 0


###############################################################################
# REPORT
###############################################################################


def write_report(report: dict, output_file: str, quiet: bool) -> None:
    """Serialise the cleanup report to a JSON file."""
    try:
        output_path = Path(output_file)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, default=str)
        if not quiet:
            click.echo(f"\n📄 Report written to: {output_path.resolve()}")
    except OSError as exc:
        click.echo(f"WARNING: Could not write report to {output_file}: {exc}", err=True)


###############################################################################
# CLI ENTRY POINT
###############################################################################


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("--all", "all_resources", is_flag=True, help="Remove all unused resources")
@click.option("--containers", is_flag=True, help="Remove stopped/created containers")
@click.option("--images", is_flag=True, help="Remove dangling images")
@click.option("--volumes", is_flag=True, help="Remove unused named volumes")
@click.option("--networks", is_flag=True, help="Remove unused custom networks")
@click.option("--system", is_flag=True, help="Full system prune (aggressive, like docker system prune -af)")
@click.option("--dry-run", "dry_run", is_flag=True, help="Print what would be removed without removing")
@click.option("--force", is_flag=True, help="Skip y/N confirmation prompts")
@click.option("--quiet", is_flag=True, help="Suppress all output; use exit code only")
@click.option(
    "--older-than",
    "older_than",
    type=int,
    default=0,
    metavar="DAYS",
    help="With --images: also remove images older than DAYS days",
)
@click.option(
    "--output-file",
    "output_file",
    default="cleanup-report.json",
    metavar="PATH",
    show_default=True,
    help="JSON report output path",
)
def cli(
    all_resources: bool,
    containers: bool,
    images: bool,
    volumes: bool,
    networks: bool,
    system: bool,
    dry_run: bool,
    force: bool,
    quiet: bool,
    older_than: int,
    output_file: str,
) -> None:
    """Docker Cleanup Toolkit — remove unused Docker resources with rich reporting.

    \b
    Examples:
      python cleanup.py --all --dry-run
      python cleanup.py --images --older-than 30
      python cleanup.py --all --force --quiet
    """
    if not DOCKER_AVAILABLE:
        click.echo("ERROR: 'docker' package not installed. Run: pip install docker", err=True)
        sys.exit(2)

    report: Dict = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "removed": {"containers": [], "images": [], "volumes": [], "networks": []},
        "space_freed_bytes": 0,
        "errors": [],
    }

    client = connect_docker()

    if not quiet:
        click.echo("🐳 Docker Cleanup Toolkit")
        mode_label = "DRY-RUN (no changes will be made)" if dry_run else "LIVE"
        click.echo(f"   Mode    : {mode_label}")
        click.echo(f"   Report  : {output_file}")

    # ── Full system prune ────────────────────────────────────────────────────
    if system:
        if not quiet:
            click.echo("\n⚠️  Full system prune mode — all unused resources will be removed.")
        if dry_run:
            if not quiet:
                click.echo("[DRY-RUN] Would run: docker system prune -af --volumes")
                try:
                    result = subprocess.run(
                        ["docker", "system", "df"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    click.echo(result.stdout)
                except FileNotFoundError:
                    pass
        else:
            if not confirm_action(
                "Run full system prune? ALL unused Docker resources will be removed.",
                force,
                quiet,
            ):
                if not quiet:
                    click.echo("Cancelled.")
                sys.exit(1)
            try:
                subprocess.run(
                    ["docker", "system", "prune", "-af", "--volumes"],
                    check=True,
                )
            except subprocess.CalledProcessError as exc:
                click.echo(f"ERROR: System prune failed: {exc}", err=True)
                sys.exit(3)
            except FileNotFoundError:
                click.echo("ERROR: docker binary not found.", err=True)
                sys.exit(2)
        write_report(report, output_file, quiet)
        return

    # ── Validate at least one resource flag ─────────────────────────────────
    if not any([all_resources, containers, images, volumes, networks]):
        click.echo("No action specified. Use --all or a specific resource flag.", err=True)
        click.echo("Run with --help for usage.", err=True)
        sys.exit(1)

    total_freed = 0

    if all_resources or containers:
        container_list = get_containers(client)
        total_freed += remove_containers(client, container_list, dry_run, force, quiet, report)

    if all_resources or images:
        image_list = get_images(client, older_than)
        total_freed += remove_images(client, image_list, dry_run, force, quiet, report)

    if all_resources or volumes:
        volume_list = get_volumes(client)
        remove_volumes(client, volume_list, dry_run, force, quiet, report)

    if all_resources or networks:
        network_list = get_networks(client)
        remove_networks(client, network_list, dry_run, force, quiet, report)

    report["space_freed_bytes"] = total_freed

    # ── Summary ──────────────────────────────────────────────────────────────
    if not quiet:
        click.echo(f"\n{'═' * 64}")
        if dry_run:
            click.echo(f"[DRY-RUN] Would free approximately {format_bytes(total_freed)}")
        else:
            click.echo(f"✅ Cleanup complete.  Space freed: {format_bytes(total_freed)}")
        total_items = sum(len(v) for v in report["removed"].values())
        if total_items == 0:
            click.echo("   Nothing to clean up — Docker environment is already tidy.")
        else:
            click.echo(f"   Containers removed : {len(report['removed']['containers'])}")
            click.echo(f"   Images removed     : {len(report['removed']['images'])}")
            click.echo(f"   Volumes removed    : {len(report['removed']['volumes'])}")
            click.echo(f"   Networks removed   : {len(report['removed']['networks'])}")
        if report["errors"]:
            click.echo(f"\n⚠️  {len(report['errors'])} error(s) occurred:")
            for err in report["errors"]:
                click.echo(f"   - {err}")

    write_report(report, output_file, quiet)

    total_items = sum(len(v) for v in report["removed"].values())
    if total_items == 0 and not dry_run:
        sys.exit(1)


if __name__ == "__main__":
    cli()
