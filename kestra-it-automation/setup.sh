#!/usr/bin/env bash
set -euo pipefail
umask 077

fail() { printf 'Preflight: %s\n' "$*" >&2; exit 2; }
repo=https://github.com/philiplorenz-code/heinemann.git
ref=feature/kestra-it-automation
target="$HOME/kestra-ita-lab"
local_install=false
while (($#)); do
  case "$1" in
    --local) local_install=true; shift ;;
    --ref) (($# >= 2)) || fail 'Referenz nach --ref fehlt.'; ref=$2; shift 2 ;;
    --dir) (($# >= 2)) || fail 'Pfad nach --dir fehlt.'; target=$2; shift 2 ;;
    *) fail "Unbekannte Option: $1" ;;
  esac
done

case "$(uname -s)/$(uname -m)" in
  Darwin/arm64|Darwin/x86_64|Linux/aarch64|Linux/arm64|Linux/x86_64) ;;
  *) fail 'Verwende macOS oder Linux auf ARM64 oder x86-64.' ;;
esac
for cmd in git curl docker python3; do
  command -v "$cmd" >/dev/null || fail "$cmd fehlt. Bitte installiere das Werkzeug und starte erneut."
done
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || fail 'Bitte Python 3.10 oder neuer installieren.'
docker compose version --short >/dev/null 2>&1 || fail 'Bitte das moderne Docker Compose Plugin mit docker compose installieren.'
resources=$(docker info --format '{{.NCPU}} {{.MemTotal}}' 2>/dev/null) || fail 'Docker-Daemon nicht erreichbar. Docker Desktop, Colima oder Docker Engine starten.'
read -r cpus bytes <<< "$resources"
((cpus >= 2 && bytes >= 2800000000)) || fail 'Der Docker-VM mindestens 2 CPUs und 3 GiB RAM zuweisen.'
if ((cpus < 4 || bytes < 4000000000)); then
  printf 'Empfehlung: Docker mit mindestens 4 CPUs und 4 GiB RAM betreiben.\n' >&2
fi

if $local_install; then
  cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
  [[ -f compose.yaml ]] || fail '--local aus dem Projektverzeichnis verwenden.'
  target=$PWD
else
  [[ "$target" = /* ]] || fail 'Für --dir ist ein absoluter Pfad nötig.'
  [[ ! -e "$target" && ! -L "$target" ]] || fail 'Ziel existiert bereits. Verwende für das bestehende Lab dessen setup.sh --local.'
  [[ -d "$(dirname "$target")" && -w "$(dirname "$target")" ]] || fail 'Das übergeordnete Zielverzeichnis muss existieren und beschreibbar sein.'
  [[ "$ref" =~ ^[[:alnum:]][[:alnum:]/_.-]*$ ]] || fail 'Ungültige Git-Referenz.'
fi

port=18080
if $local_install && [[ -f .env ]]; then
  port=$(sed -n 's/^LAB_PORT=//p' .env)
  port=${port:-18080}
fi
# Never accept a bind conflict from someone else's Compose project.
if ! $local_install || [[ -z "$(docker compose ps -q --status running kestra 2>/dev/null || true)" ]]; then
  python3 - "$port" <<'PY' || fail "Loopback-Port $port ist nicht nutzbar. Belege ihn zuvor frei oder ändere LAB_PORT im lokalen Projekt."
import socket, sys
with socket.socket() as sock:
    sock.bind(('127.0.0.1', int(sys.argv[1])))
PY
fi
disk_path=$target
[[ -d "$disk_path" ]] || disk_path=$(dirname "$disk_path")
free_kb=$(df -Pk "$disk_path" | awk 'NR==2 {print $4}')
((free_kb >= 4*1024*1024)) || fail 'Mindestens 4 GiB freien Speicher bereitstellen; 8 GiB empfohlen.'
GIT_TERMINAL_PROMPT=0 git ls-remote "$repo" HEAD >/dev/null 2>&1 || fail 'GitHub ist nicht erreichbar. Prüfe Netzwerk und Proxy.'
if [[ -z "$(docker compose ls -q | grep -Fx "${COMPOSE_PROJECT_NAME:-kestra-ita}" || true)" ]]; then
  :
elif ! $local_install || [[ -z "$(docker compose ps -aq 2>/dev/null || true)" ]]; then
  fail 'Eine andere Installation des Labs läuft bereits. Beende nur diese mit docker compose down.'
fi

if ! $local_install; then
  mkdir -m 700 -- "$target"
  git -C "$target" init -q
  git -C "$target" remote add origin "$repo"
  GIT_TERMINAL_PROMPT=0 git -C "$target" fetch --depth 1 origin "$ref"
  git -C "$target" checkout -q --detach FETCH_HEAD
  cd -- "$target/kestra-it-automation"
fi

git check-ignore -q .env || fail '.env ist nicht durch Git geschützt.'
git check-ignore -q .lab/identity/graph.json || fail '.lab ist nicht durch Git geschützt.'
[[ ! -L .env && ! -L .lab && ! -L .lab/identity ]] || fail 'Konfigurationspfade dürfen keine Symlinks sein.'
mkdir -p .lab/identity
chmod 700 .lab .lab/identity
if [[ ! -e .env ]]; then
  python3 - <<'PY'
import base64, secrets
from pathlib import Path
key = base64.b64encode(secrets.token_urlsafe(32).encode()).decode()
with Path('.env').open('x') as out:
    out.write(f'LAB_PORT=18080\nLAB_DB_PASSWORD={secrets.token_hex(24)}\n'
              f'LAB_UI_PASSWORD=Aa9{secrets.token_hex(20)}\nLAB_WEBHOOK_KEY={key}\n')
PY
fi
chmod 600 .env
docker compose config --quiet
docker compose build kestra powershell-image legacy identity
docker compose up -d --wait --wait-timeout 210 postgres legacy identity kestra
python3 tests/lab_api.py install
bash tests/smoke-test.sh
printf 'Kestra: http://localhost:%s/ (Benutzer lab@example.invalid). Kennwort steht in der geschützten .env.\n' "$port"
printf 'Projekt: %s\n' "$PWD"
