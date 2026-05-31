#!/usr/bin/env bash
# Docker Resource Cleanup Script
# Removes stopped containers, dangling images, unused volumes and networks
# Usage: cleanup.sh [OPTIONS]
#
# Exit codes:
#   0  Resources were removed successfully
#   1  Nothing to clean up
#   2  Docker is not installed or daemon is not running
#   3  Permission error

set -euo pipefail

###############################################################################
# CONSTANTS
###############################################################################

SCRIPT_NAME="$(basename "${BASH_SOURCE[0]}")"
readonly SCRIPT_NAME
SCRIPT_VERSION="1.2.0"
readonly SCRIPT_VERSION
LOG_FILE_SYSTEM="/var/log/docker-cleanup.log"
readonly LOG_FILE_SYSTEM
LOG_FILE_USER="${HOME}/docker-cleanup.log"
readonly LOG_FILE_USER

###############################################################################
# DEFAULT OPTIONS
###############################################################################

OPT_ALL=false
OPT_CONTAINERS=false
OPT_IMAGES=false
OPT_VOLUMES=false
OPT_NETWORKS=false
OPT_SYSTEM=false
OPT_DRY_RUN=false
OPT_FORCE=false
OPT_QUIET=false
OPT_OLDER_THAN=0

###############################################################################
# UTILITY FUNCTIONS
###############################################################################

usage() {
    cat <<EOF
Usage: ${SCRIPT_NAME} [OPTIONS]

Docker Resource Cleanup Script v${SCRIPT_VERSION}
Removes stopped containers, dangling images, unused volumes and networks.

OPTIONS
  --all              Remove stopped containers, dangling images, unused volumes
                     and networks (combines all resource-type flags)
  --containers       Remove only stopped/created containers
  --images           Remove dangling images
  --volumes          Remove unused named volumes
  --networks         Remove unused custom networks
  --system           Full system prune (docker system prune -af --volumes)
                     with disk-usage report before and after
  --dry-run          Print what would be removed without removing anything
  --force            Skip y/N confirmations (safe for cron/automation)
  --quiet            Suppress all output (only exit code is meaningful)
  --older-than N     Used with --images: also remove images older than N days
  --help, -h         Show this help and exit

EXIT CODES
  0  Resources were removed successfully
  1  Nothing to clean up
  2  Docker is not installed or the daemon is not running
  3  Permission error

EXAMPLES
  ${SCRIPT_NAME} --all --dry-run
      Preview what would be cleaned without making any changes.

  ${SCRIPT_NAME} --images --older-than 30
      Remove dangling images plus images not pulled/created in 30+ days.

  ${SCRIPT_NAME} --all --force --quiet
      Full cleanup with no prompts and no output (ideal for cron jobs).

  ${SCRIPT_NAME} --system
      Full system prune with disk usage report before and after.

  ${SCRIPT_NAME} --containers --dry-run
      Preview which stopped containers would be removed.

EOF
}

# log: Print a timestamped message unless --quiet is active.
# $1: level  (INFO | WARN | ERROR)
# $2: message
log() {
    local level="${1}"
    local message="${2}"
    [[ "${OPT_QUIET}" == "true" ]] && return 0
    printf "[%s] %s\n" "${level}" "${message}"
}

# get_log_file: Return the path to the appropriate log file.
get_log_file() {
    local log_dir
    log_dir="$(dirname "${LOG_FILE_SYSTEM}")"
    if [[ -w "${log_dir}" ]] || [[ -f "${LOG_FILE_SYSTEM}" && -w "${LOG_FILE_SYSTEM}" ]]; then
        printf "%s" "${LOG_FILE_SYSTEM}"
    else
        printf "%s" "${LOG_FILE_USER}"
    fi
}

# log_to_file: Append a structured log entry.
# Format: TIMESTAMP ACTION COUNT
log_to_file() {
    local action="${1}"
    local count="${2}"
    local log_file
    log_file="$(get_log_file)"
    local timestamp
    timestamp="$(date '+%Y-%m-%dT%H:%M:%S')"
    printf "%s %s %s\n" "${timestamp}" "${action}" "${count}" >>"${log_file}" 2>/dev/null || true
}

# confirm: Prompt the user for y/N confirmation.
# Returns 0 (yes) or 1 (no/skip).
confirm() {
    local message="${1}"
    [[ "${OPT_FORCE}" == "true" ]] && return 0
    # In non-interactive environments, default to no to avoid hanging.
    if [[ ! -t 0 ]]; then
        log "WARN" "Non-interactive mode: use --force to skip confirmations. Skipping: ${message}"
        return 1
    fi
    local response
    printf "%s [y/N] " "${message}"
    read -r response
    case "${response}" in
        [yY][eE][sS] | [yY]) return 0 ;;
        *) return 1 ;;
    esac
}

# check_docker: Verify Docker is installed and the daemon is running.
check_docker() {
    if ! command -v docker &>/dev/null; then
        log "ERROR" "Docker binary not found in PATH. Please install Docker."
        exit 2
    fi
    if ! docker info &>/dev/null; then
        log "ERROR" "Cannot connect to Docker daemon. Is it running?"
        log "ERROR" "Try: sudo systemctl start docker"
        exit 2
    fi
}

# show_disk_space: Print current disk usage for the Docker data directory.
show_disk_space() {
    local label="${1}"
    [[ "${OPT_QUIET}" == "true" ]] && return 0
    log "INFO" "Disk usage (${label}):"
    df -h /var/lib/docker 2>/dev/null || df -h /
    printf "\n"
}

###############################################################################
# CLEANUP FUNCTIONS
###############################################################################

# cleanup_containers: Remove stopped and created containers.
# Returns 0 if containers were (or would be) removed, 1 if nothing found.
cleanup_containers() {
    log "INFO" "Scanning for stopped/created containers..."

    local -a container_ids=()
    mapfile -t container_ids < <(
        docker ps -a --filter status=exited --filter status=created -q 2>/dev/null
    )

    # Filter out any empty strings that mapfile may produce.
    local -a filtered_ids=()
    local cid
    for cid in "${container_ids[@]}"; do
        [[ -n "${cid}" ]] && filtered_ids+=("${cid}")
    done

    local count="${#filtered_ids[@]}"
    if [[ "${count}" -eq 0 ]]; then
        log "INFO" "No stopped/created containers found."
        return 1
    fi

    if [[ "${OPT_DRY_RUN}" == "true" ]]; then
        log "INFO" "[DRY-RUN] Would remove ${count} stopped container(s):"
        for cid in "${filtered_ids[@]}"; do
            local cname ccreated cstatus
            cname="$(docker inspect --format '{{.Name}}' "${cid}" 2>/dev/null | sed 's|^/||' || printf "%s" "${cid}")"
            ccreated="$(docker inspect --format '{{.Created}}' "${cid}" 2>/dev/null || printf "unknown")"
            cstatus="$(docker inspect --format '{{.State.Status}}' "${cid}" 2>/dev/null || printf "unknown")"
            printf "  - %-30s  created: %.19s  status: %s\n" "${cname}" "${ccreated}" "${cstatus}"
        done
        return 0
    fi

    if ! confirm "Remove ${count} stopped container(s)?"; then
        log "INFO" "Skipping container cleanup."
        return 1
    fi

    local removed=0
    local errors=0
    for cid in "${filtered_ids[@]}"; do
        local cname
        cname="$(docker inspect --format '{{.Name}}' "${cid}" 2>/dev/null | sed 's|^/||' || printf "%s" "${cid}")"
        if docker rm "${cid}" &>/dev/null; then
            removed=$(( removed + 1 ))
            log "INFO" "  Removed container: ${cname} (${cid:0:12})"
        else
            errors=$(( errors + 1 ))
            log "WARN" "  Failed to remove container: ${cname} (${cid:0:12})"
        fi
    done

    log "INFO" "Containers: removed ${removed}, errors ${errors}."
    log_to_file "CONTAINERS_REMOVED" "${removed}"
    return 0
}

# cleanup_images: Remove dangling images and optionally images older than N days.
# Returns 0 if images were (or would be) removed, 1 if nothing found.
cleanup_images() {
    log "INFO" "Scanning for dangling images..."

    local -a dangling_ids=()
    mapfile -t dangling_ids < <(
        docker images --filter dangling=true -q 2>/dev/null
    )

    local -a old_ids=()
    if [[ "${OPT_OLDER_THAN}" -gt 0 ]]; then
        log "INFO" "Scanning for images older than ${OPT_OLDER_THAN} day(s)..."
        local cutoff_epoch
        cutoff_epoch="$(date -d "${OPT_OLDER_THAN} days ago" '+%s' 2>/dev/null || printf "")"
        if [[ -n "${cutoff_epoch}" ]]; then
            mapfile -t old_ids < <(
                docker images --format "{{.ID}}\t{{.CreatedAt}}" 2>/dev/null |
                    awk -F'\t' -v cutoff="${cutoff_epoch}" '{
                        cmd = "date -d \"" $2 "\" +%s 2>/dev/null"
                        cmd | getline img_epoch
                        close(cmd)
                        if (img_epoch != "" && img_epoch + 0 < cutoff + 0) print $1
                    }'
            )
        else
            log "WARN" "Could not determine cutoff date; skipping --older-than filter."
        fi
    fi

    # Merge and deduplicate using an associative array.
    local -A _img_seen=()
    local -a image_ids=()
    local img
    for img in "${dangling_ids[@]}" "${old_ids[@]}"; do
        [[ -z "${img}" ]] && continue
        if [[ -z "${_img_seen[${img}]+x}" ]]; then
            image_ids+=("${img}")
            _img_seen["${img}"]=1
        fi
    done

    local count="${#image_ids[@]}"
    if [[ "${count}" -eq 0 ]]; then
        log "INFO" "No images to remove."
        return 1
    fi

    if [[ "${OPT_DRY_RUN}" == "true" ]]; then
        log "INFO" "[DRY-RUN] Would remove ${count} image(s):"
        for img in "${image_ids[@]}"; do
            local repo_tag img_size
            repo_tag="$(docker inspect --format '{{index .RepoTags 0}}' "${img}" 2>/dev/null || printf "<none>")"
            img_size="$(docker inspect --format '{{.Size}}' "${img}" 2>/dev/null || printf "0")"
            printf "  - %-50s  size: %s bytes\n" "${repo_tag}" "${img_size}"
        done
        return 0
    fi

    if ! confirm "Remove ${count} image(s)?"; then
        log "INFO" "Skipping image cleanup."
        return 1
    fi

    local removed=0
    local errors=0
    for img in "${image_ids[@]}"; do
        if docker rmi "${img}" &>/dev/null; then
            removed=$(( removed + 1 ))
            log "INFO" "  Removed image: ${img:0:12}"
        else
            errors=$(( errors + 1 ))
            log "WARN" "  Failed to remove image: ${img:0:12} (may be in use)"
        fi
    done

    log "INFO" "Images: removed ${removed}, errors ${errors}."
    log_to_file "IMAGES_REMOVED" "${removed}"
    return 0
}

# cleanup_volumes: Remove dangling (unused) named volumes.
# Returns 0 if volumes were (or would be) removed, 1 if nothing found.
cleanup_volumes() {
    log "INFO" "Scanning for unused named volumes..."

    local -a volume_names=()
    mapfile -t volume_names < <(
        docker volume ls --filter dangling=true -q 2>/dev/null
    )

    local -a filtered_vols=()
    local vol
    for vol in "${volume_names[@]}"; do
        [[ -n "${vol}" ]] && filtered_vols+=("${vol}")
    done

    local count="${#filtered_vols[@]}"
    if [[ "${count}" -eq 0 ]]; then
        log "INFO" "No unused named volumes found."
        return 1
    fi

    if [[ "${OPT_DRY_RUN}" == "true" ]]; then
        log "INFO" "[DRY-RUN] Would remove ${count} unused volume(s):"
        for vol in "${filtered_vols[@]}"; do
            printf "  - %s\n" "${vol}"
        done
        return 0
    fi

    if ! confirm "Remove ${count} unused volume(s)? WARNING: data will be permanently deleted!"; then
        log "INFO" "Skipping volume cleanup."
        return 1
    fi

    local removed=0
    local errors=0
    for vol in "${filtered_vols[@]}"; do
        if docker volume rm "${vol}" &>/dev/null; then
            removed=$(( removed + 1 ))
            log "INFO" "  Removed volume: ${vol}"
        else
            errors=$(( errors + 1 ))
            log "WARN" "  Failed to remove volume: ${vol}"
        fi
    done

    log "INFO" "Volumes: removed ${removed}, errors ${errors}."
    log_to_file "VOLUMES_REMOVED" "${removed}"
    return 0
}

# cleanup_networks: Remove unused custom networks (no connected containers).
# Returns 0 if networks were (or would be) removed, 1 if nothing found.
cleanup_networks() {
    log "INFO" "Scanning for unused custom networks..."

    local -a all_net_ids=()
    mapfile -t all_net_ids < <(
        docker network ls --filter type=custom -q 2>/dev/null
    )

    # Only keep networks that have zero connected containers.
    local -a unused_nets=()
    local net_id
    for net_id in "${all_net_ids[@]}"; do
        [[ -z "${net_id}" ]] && continue
        local container_count
        container_count="$(docker network inspect "${net_id}" --format '{{len .Containers}}' 2>/dev/null || printf "1")"
        if [[ "${container_count}" == "0" ]]; then
            unused_nets+=("${net_id}")
        fi
    done

    local count="${#unused_nets[@]}"
    if [[ "${count}" -eq 0 ]]; then
        log "INFO" "No unused custom networks found."
        return 1
    fi

    if [[ "${OPT_DRY_RUN}" == "true" ]]; then
        log "INFO" "[DRY-RUN] Would remove ${count} unused network(s):"
        for net_id in "${unused_nets[@]}"; do
            local net_name
            net_name="$(docker network inspect "${net_id}" --format '{{.Name}}' 2>/dev/null || printf "%s" "${net_id}")"
            printf "  - %s (%s)\n" "${net_name}" "${net_id:0:12}"
        done
        return 0
    fi

    if ! confirm "Remove ${count} unused network(s)?"; then
        log "INFO" "Skipping network cleanup."
        return 1
    fi

    local removed=0
    local errors=0
    for net_id in "${unused_nets[@]}"; do
        local net_name
        net_name="$(docker network inspect "${net_id}" --format '{{.Name}}' 2>/dev/null || printf "%s" "${net_id}")"
        if docker network rm "${net_id}" &>/dev/null; then
            removed=$(( removed + 1 ))
            log "INFO" "  Removed network: ${net_name}"
        else
            errors=$(( errors + 1 ))
            log "WARN" "  Failed to remove network: ${net_name}"
        fi
    done

    log "INFO" "Networks: removed ${removed}, errors ${errors}."
    log_to_file "NETWORKS_REMOVED" "${removed}"
    return 0
}

# cleanup_system: Run a full docker system prune -af --volumes.
# Returns 0 on success, 1 if cancelled, exits 3 on failure.
cleanup_system() {
    log "INFO" "=== Full Docker System Prune ==="
    log "WARN" "This removes ALL stopped containers, ALL unused images,"
    log "WARN" "ALL unused volumes, and ALL unused networks."
    log "INFO" ""

    show_disk_space "BEFORE"

    if [[ "${OPT_DRY_RUN}" == "true" ]]; then
        log "INFO" "[DRY-RUN] Would run: docker system prune -af --volumes"
        log "INFO" "[DRY-RUN] Current Docker disk usage:"
        if [[ "${OPT_QUIET}" == "false" ]]; then
            docker system df 2>/dev/null || true
        fi
        return 0
    fi

    if ! confirm "Proceed with full system prune? ALL unused Docker resources will be removed."; then
        log "INFO" "System prune cancelled."
        return 1
    fi

    log "INFO" "Running docker system prune -af --volumes ..."
    if docker system prune -af --volumes; then
        show_disk_space "AFTER"
        log_to_file "SYSTEM_PRUNE" "1"
        log "INFO" "System prune complete."
    else
        log "ERROR" "System prune failed."
        exit 3
    fi
    return 0
}

###############################################################################
# ARGUMENT PARSING
###############################################################################

parse_args() {
    if [[ $# -eq 0 ]]; then
        usage
        exit 0
    fi

    while [[ $# -gt 0 ]]; do
        case "${1}" in
            --all)
                OPT_ALL=true
                ;;
            --containers)
                OPT_CONTAINERS=true
                ;;
            --images)
                OPT_IMAGES=true
                ;;
            --volumes)
                OPT_VOLUMES=true
                ;;
            --networks)
                OPT_NETWORKS=true
                ;;
            --system)
                OPT_SYSTEM=true
                ;;
            --dry-run)
                OPT_DRY_RUN=true
                ;;
            --force)
                OPT_FORCE=true
                ;;
            --quiet)
                OPT_QUIET=true
                ;;
            --older-than)
                if [[ -z "${2:-}" ]]; then
                    printf "ERROR: --older-than requires an integer argument\n" >&2
                    exit 1
                fi
                if ! [[ "${2}" =~ ^[0-9]+$ ]]; then
                    printf "ERROR: --older-than value must be a non-negative integer, got: %s\n" "${2}" >&2
                    exit 1
                fi
                OPT_OLDER_THAN="${2}"
                shift
                ;;
            --help | -h)
                usage
                exit 0
                ;;
            *)
                printf "ERROR: Unknown option: %s\n" "${1}" >&2
                printf "Run '%s --help' for usage.\n" "${SCRIPT_NAME}" >&2
                exit 1
                ;;
        esac
        shift
    done
}

###############################################################################
# MAIN
###############################################################################

main() {
    parse_args "$@"

    check_docker

    # --system is a standalone mode that bypasses individual resource flags.
    if [[ "${OPT_SYSTEM}" == "true" ]]; then
        if cleanup_system; then
            exit 0
        else
            exit 1
        fi
    fi

    # Require at least one resource-type flag.
    if [[ "${OPT_ALL}" == "false" && \
          "${OPT_CONTAINERS}" == "false" && \
          "${OPT_IMAGES}" == "false" && \
          "${OPT_VOLUMES}" == "false" && \
          "${OPT_NETWORKS}" == "false" ]]; then
        log "ERROR" "No resource type specified. Use --all or a specific flag."
        usage
        exit 1
    fi

    show_disk_space "BEFORE"

    local anything_done=false

    if [[ "${OPT_ALL}" == "true" ]] || [[ "${OPT_CONTAINERS}" == "true" ]]; then
        cleanup_containers && anything_done=true || true
    fi

    if [[ "${OPT_ALL}" == "true" ]] || [[ "${OPT_IMAGES}" == "true" ]]; then
        cleanup_images && anything_done=true || true
    fi

    if [[ "${OPT_ALL}" == "true" ]] || [[ "${OPT_VOLUMES}" == "true" ]]; then
        cleanup_volumes && anything_done=true || true
    fi

    if [[ "${OPT_ALL}" == "true" ]] || [[ "${OPT_NETWORKS}" == "true" ]]; then
        cleanup_networks && anything_done=true || true
    fi

    show_disk_space "AFTER"

    if [[ "${anything_done}" == "false" ]]; then
        log "INFO" "Nothing to clean up. Docker environment looks tidy!"
        exit 1
    fi

    log "INFO" "Cleanup complete."
    log_to_file "CLEANUP_COMPLETE" "1"
    exit 0
}

main "$@"
