#!/usr/bin/env bash
set -euo pipefail
umask 077

fail() { printf 'Preflight: %s\n' "$*" >&2; exit 2; }
repo=https://github.com/philiplorenz-code/heinemann.git
ref=main
target="$HOME/kestra-ita-lab"
local_install=false
port=18080
port_option=false
while (($#)); do
  case "$1" in
    --local) local_install=true; shift ;;
    --ref) (($# >= 2)) || fail 'Referenz nach --ref fehlt.'; ref=$2; shift 2 ;;
    --dir) (($# >= 2)) || fail 'Pfad nach --dir fehlt.'; target=$2; shift 2 ;;
    --port) (($# >= 2)) || fail 'Port nach --port fehlt.'; port=$2; port_option=true; shift 2 ;;
    *) fail "Unbekannte Option: $1" ;;
  esac
done
if $local_install && $port_option; then
  fail '--port ist nur für Neuinstallationen vorgesehen. --local verwendet LAB_PORT aus der bestehenden .env.'
fi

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
  target=$(pwd -P)
  [[ ! -L .env ]] || fail '.env darf kein Symlink sein.'
  if [[ -f .env ]]; then
    port=$(python3 -B -c 'import sys; sys.path.insert(0, "tests"); from lab_api import settings; print(settings().get("LAB_PORT") or "18080")') ||
      fail 'LAB_PORT konnte nicht aus .env gelesen werden.'
  fi
else
  [[ "$target" = /* ]] || fail 'Für --dir ist ein absoluter Pfad nötig.'
  [[ ! -e "$target" && ! -L "$target" ]] || fail 'Ziel existiert bereits. Verwende für das bestehende Lab dessen setup.sh --local.'
  [[ -d "$(dirname "$target")" && -w "$(dirname "$target")" ]] || fail 'Das übergeordnete Zielverzeichnis muss existieren und beschreibbar sein.'
  [[ "$ref" =~ ^[[:alnum:]][[:alnum:]/_.-]*$ ]] || fail 'Ungültige Git-Referenz.'
fi

if ! [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] || ((port > 65535)); then
  fail 'LAB_PORT bzw. --port muss eine ganze Zahl von 1 bis 65535 ohne führende Nullen sein.'
fi
# Compose gives shell variables precedence over .env.
export LAB_PORT="$port"

runner_network=$(docker network ls --filter 'name=^ita-kestra-runners$' --format '{{.Name}}') ||
  fail 'Das Docker-Netz konnte nicht geprüft werden.'
project_containers=
if $local_install && [[ -f .env ]]; then
  project_containers=$(docker compose ps -aq) || fail 'Das lokale Compose-Projekt konnte nicht geprüft werden.'
else
  project_containers=$(docker ps -aq --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME:-kestra-ita}") ||
    fail 'Bestehende Docker-Container konnten nicht geprüft werden.'
fi
owned_port=
if [[ -n "$project_containers" ]] || [[ -n "$runner_network" ]]; then
  if ! $local_install || [[ -z "$project_containers" ]]; then
    fail 'Ein anderes Lab belegt das Compose-Projekt oder das feste Netz ita-kestra-runners. Verwende das bestehende Lab. Ein anderer Port ermöglicht keine Parallelinstallation.'
  fi
  [[ -f .env ]] || fail 'Die .env für das bestehende Lab fehlt. Stelle sie aus einer Sicherung wieder her.'
  while IFS= read -r container; do
    owner=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$container") ||
      fail 'Die Herkunft der vorhandenen Lab-Container konnte nicht geprüft werden.'
    [[ "$owner" == "$target" ]] || fail 'Die Lab-Container gehören zu einem anderen Projektverzeichnis.'
  done <<< "$project_containers"
  owned_port=$(docker compose port kestra 8080 2>/dev/null || true)
fi
if [[ "$owned_port" != "127.0.0.1:$port" ]]; then
  if $local_install; then
    port_hint='Prüfe LAB_PORT in der lokalen .env.'
  else
    port_hint='Wähle mit --port einen freien Port, z. B. --port 18081.'
  fi
  python3 - "$port" <<'PY' || fail "Loopback-Port $port ist nicht nutzbar. $port_hint"
import socket, sys
with socket.socket() as sock:
    try:
        sock.bind(('127.0.0.1', int(sys.argv[1])))
    except OSError:
        sys.exit(1)
PY
fi
disk_path=$target
[[ -d "$disk_path" ]] || disk_path=$(dirname "$disk_path")
free_kb=$(df -Pk "$disk_path" | awk 'NR==2 {print $4}')
((free_kb >= 4*1024*1024)) || fail 'Mindestens 4 GiB freien Speicher bereitstellen; 8 GiB empfohlen.'
GIT_TERMINAL_PROMPT=0 git ls-remote "$repo" HEAD >/dev/null 2>&1 || fail 'GitHub ist nicht erreichbar. Prüfe Netzwerk und Proxy.'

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
  python3 - "$port" <<'PY'
import base64, secrets, sys
from pathlib import Path
key = base64.b64encode(secrets.token_urlsafe(32).encode()).decode()
with Path('.env').open('x') as out:
    out.write(f'LAB_PORT={sys.argv[1]}\nLAB_DB_PASSWORD={secrets.token_hex(24)}\n'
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
