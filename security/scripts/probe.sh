#!/usr/bin/env bash
# Read-only host probes for the cve-audit skill. The remote-env runner pipes this file to `bash -s -- <probe> [arg]`,
# on the host or on this machine. Every probe is a fixed command: the argument is only ever a package, module, sysctl
# key or service name, which the runner validates and this script quotes. Nothing here writes.
set -u
probe="${1:-}"
arg="${2:-}"

# shellcheck disable=SC1091
[ -r /etc/os-release ] && . /etc/os-release
id_like="${ID:-unknown} ${ID_LIKE:-}"
family=unknown
case " $id_like " in
  *" debian "* | *" ubuntu "*) family=debian ;;
  *" arch "*) family=arch ;;
esac

# Root-only views (ufw, nft, process names, docker) go through passwordless sudo when it exists, else run unprivileged.
if [ "$(id -u)" -eq 0 ] || ! sudo -n true 2>/dev/null; then sudo_cmd=""; else sudo_cmd="sudo -n"; fi

case "$probe" in
  os)
    echo "id=${ID:-unknown}"
    echo "version_id=${VERSION_ID:-unknown}"
    echo "codename=${VERSION_CODENAME:-unknown}"
    echo "family=$family"
    ;;
  kernel)
    echo "release=$(uname -r)"
    echo "machine=$(uname -m)"
    ;;
  package)
    case "$family" in
      debian)
        dpkg-query -W -f='installed=${Version} status=${Status}\n' "$arg" 2>/dev/null || echo "installed=none"
        apt-cache policy "$arg" 2>/dev/null | sed -n '1,12p'
        ;;
      arch)
        pacman -Q "$arg" 2>/dev/null || echo "installed=none"
        pacman -Si "$arg" 2>/dev/null | grep -E '^(Name|Version|Repository) ' || true
        ;;
      *) echo "unsupported family=$family" ;;
    esac
    ;;
  module)
    if lsmod | awk -v m="$arg" '$1==m {found=1} END {exit !found}'; then echo "loaded=yes"; else echo "loaded=no"; fi
    modinfo -F filename "$arg" 2>/dev/null | sed 's/^/available=/' || true
    ;;
  sysctl)
    echo "value=$(sysctl -n "$arg" 2>/dev/null || echo unreadable)"
    ;;
  listeners)
    $sudo_cmd ss -tulpnH 2>/dev/null || ss -tulnH
    ;;
  firewall)
    if command -v ufw >/dev/null 2>&1; then $sudo_cmd ufw status verbose 2>&1 | sed -n '1,60p'; fi
    if command -v nft >/dev/null 2>&1; then $sudo_cmd nft list ruleset 2>&1 | sed -n '1,120p'; fi
    ;;
  service)
    echo "active=$(systemctl is-active "$arg" 2>/dev/null || true)"
    echo "enabled=$(systemctl is-enabled "$arg" 2>/dev/null || true)"
    ;;
  docker-ports)
    if command -v docker >/dev/null 2>&1; then
      $sudo_cmd docker ps --format '{{.Names}}	{{.Image}}	{{.Ports}}' 2>&1
    else
      echo "docker=absent"
    fi
    ;;
  reboot-required)
    if [ -f /var/run/reboot-required ]; then echo "reboot_required=yes"; else echo "reboot_required=no"; fi
    echo "running=$(uname -r)"
    if [ "$family" = debian ]; then dpkg-query -W -f='${Package} ${Version}\n' 'linux-image-*' 2>/dev/null | sed -n '1,20p'; fi
    ;;
  updates)
    case "$family" in
      debian) apt-get -s -o Debug::NoLocking=1 upgrade 2>/dev/null | grep -E '^Inst ' | sed -n '1,100p' ;;
      arch) pacman -Qu 2>/dev/null | sed -n '1,100p' ;;
      *) echo "unsupported family=$family" ;;
    esac
    ;;
  tailscale)
    tailscale status --peers=false 2>&1 | sed -n '1,5p'
    ;;
  *)
    echo "unknown probe: $probe" >&2
    exit 2
    ;;
esac
exit 0
