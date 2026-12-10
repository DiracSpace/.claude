#!/usr/bin/env bash
# Clones Personal-Vault and the work, startup and personal repositories into one folder per world.
#
#   1. Clones Personal-Vault to <root>/Personal-Vault (always first, always the same URL).
#   2. Reads the repository lists from --list-file (default: <root>/Personal-Vault/Workspace/repos.txt).
#   3. Clones the lists in parallel:
#        [work]     -> <root>/edwire/<repo>
#        [startup]  -> <root>/constelutions/<repo>
#        [personal] -> <root>/personal/<repo>
#
# Existing folders are skipped, never overwritten. URLs are used exactly as written, so the SSH host
# alias in each URL (github-edwire, github-diracspace) picks the account and key.
#
# Usage: clone-workspace.sh [--root DIR] [--list-file FILE] [--jobs N] [--dry-run]

set -euo pipefail

# The parallel throttle relies on `wait -n`.
if (( BASH_VERSINFO[0] < 4 || (BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] < 3) )); then
  echo "bash 4.3 or newer is required (found $BASH_VERSION)." >&2
  exit 1
fi

VAULT_URL='git@github-diracspace:DiracSpace/Personal-Vault.git'
root="$HOME/Documents"
list_file=''
jobs=4
dry_run=0

usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --root) root="$2"; shift 2 ;;
    --list-file) list_file="$2"; shift 2 ;;
    --jobs) jobs="$2"; [[ "$jobs" =~ ^[1-9][0-9]?$ ]] || { echo "--jobs must be 1-99" >&2; exit 2; }; shift 2 ;;
    --dry-run) dry_run=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

section_folder() {
  case "$1" in
    work) echo edwire ;;
    startup) echo constelutions ;;
    personal) echo personal ;;
    *) return 1 ;;
  esac
}

repo_folder_name() {
  local name="${1%/}"
  name="${name##*[/:]}"
  echo "${name%.git}"
}

# Bitwarden's SSH agent on Windows listens on the Windows OpenSSH named pipe; Git Bash's own ssh cannot reach it.
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*)
    if [[ -z "${GIT_SSH_COMMAND:-}${GIT_SSH:-}" ]] && \
       ! git config --get core.sshCommand 2>/dev/null | grep -qi 'System32/OpenSSH'; then
      echo "warning: git is not using Windows OpenSSH, so the Bitwarden SSH agent may be unreachable. Fix with:" >&2
      echo '  git config --global core.sshCommand "C:/Windows/System32/OpenSSH/ssh.exe"' >&2
    fi ;;
esac

vault_path="$root/Personal-Vault"
if [[ -d "$vault_path" ]]; then
  echo "Personal-Vault already at $vault_path"
elif [[ $dry_run -eq 1 ]]; then
  echo "would clone $VAULT_URL -> $vault_path"
else
  mkdir -p "$root"
  git clone "$VAULT_URL" "$vault_path"
fi

list_file="${list_file:-$vault_path/Workspace/repos.txt}"
if [[ ! -f "$list_file" ]]; then
  if [[ $dry_run -eq 1 ]]; then
    echo "List file $list_file does not exist yet; pass --list-file to preview the rest."
    exit 0
  fi
  echo "List file not found: $list_file" >&2
  exit 1
fi

results_dir="$(mktemp -d)"
trap 'rm -rf "$results_dir"' EXIT

template_dir="$(cd "$(dirname "$0")" && pwd)/worktreeinclude"

clone_one() {
  local url="$1" folder="$2" id="$3" section="$4" output detail=''
  local dest="$root/$folder" template="$template_dir/$section.worktreeinclude"
  mkdir -p "$(dirname "$dest")"
  if ! output="$(git clone --quiet "$url" "$dest" 2>&1)"; then
    printf 'failed\t%s\t%s\n' "$folder" "$(tail -n 1 <<<"$output")" > "$results_dir/$id"
    return
  fi
  # A repo that ships its own .worktreeinclude keeps it; otherwise install the world's template, excluded so it is never committed.
  if [[ ! -e "$dest/.worktreeinclude" && -f "$template" ]]; then
    local exclude
    exclude="$(git -C "$dest" rev-parse --path-format=absolute --git-path info/exclude)"
    mkdir -p "$(dirname "$exclude")"
    echo '.worktreeinclude' >> "$exclude"
    cp "$template" "$dest/.worktreeinclude"
    detail="+ $section .worktreeinclude"
  fi
  printf 'cloned\t%s\t%s\n' "$folder" "$detail" > "$results_dir/$id"
}

section=''
line_number=0
count=0
while IFS= read -r raw_line || [[ -n "$raw_line" ]]; do
  line_number=$((line_number + 1))
  line="$(sed -E 's/(^|[[:space:]])#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//' <<<"${raw_line%$'\r'}")"
  [[ -z "$line" ]] && continue

  if [[ "$line" =~ ^\[([A-Za-z]+)\]$ ]]; then
    section="$(tr '[:upper:]' '[:lower:]' <<<"${BASH_REMATCH[1]}")"
    section_folder "$section" >/dev/null || {
      echo "$list_file:$line_number: unknown section [$section]; expected [work], [startup] or [personal]." >&2
      exit 1
    }
    continue
  fi
  [[ -z "$section" ]] && { echo "$list_file:$line_number: repository listed before any [section]." >&2; exit 1; }

  read -r url folder <<<"$line"
  folder="${folder:-$(repo_folder_name "$url")}"
  folder="$(section_folder "$section")/$folder"
  count=$((count + 1))

  if [[ -e "$root/$folder" ]]; then
    printf 'skipped\t%s\tfolder exists\n' "$folder" > "$results_dir/$count"
  elif [[ $dry_run -eq 1 ]]; then
    echo "would clone $url -> $root/$folder"
  else
    while [[ $(jobs -rp | wc -l) -ge $jobs ]]; do wait -n || true; done
    clone_one "$url" "$folder" "$count" "$section" &
  fi
done < "$list_file"
wait

if compgen -G "$results_dir/*" >/dev/null; then
  table() { printf 'STATUS\tFOLDER\tDETAIL\n'; cat "$results_dir"/* | sort; }
  if command -v column >/dev/null; then table | column -t -s $'\t'; else table; fi
fi

failed="$(cat "$results_dir"/* 2>/dev/null | grep -c '^failed' || true)"
if [[ "$failed" -gt 0 ]]; then
  echo "$failed clone(s) failed." >&2
  exit 1
fi
