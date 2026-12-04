# Updates ohne Konfigurationsdrift

Begleitbeispiel zum IT-Administrator-Artikel über Renovate für Docker, Terraform und CI/CD: Nginx liefert eine statische Statusseite aus, Terraform plant ein Docker-Testnetz.

## Schnellstart

Voraussetzungen: Bash, ein laufender lokaler Docker-Daemon, Terraform (CI: 1.15.8) und curl.

```bash
git clone https://github.com/philiplorenz-code/heinemann.git
cd heinemann/renovate
./check.sh
```

Verwendet der lokale Docker-Kontext einen anderen Socket als `/var/run/docker.sock` (z. B. bei Colima), vor dem Aufruf `export DOCKER_HOST="$(docker context inspect --format '{{.Endpoints.docker.Host}}')"` setzen. Terraform führt nur den Plan aus (erwartet: `1 to add, 0 to change, 0 to destroy`). Der HTTP-Smoke-Test prüft die Statusseite auf einem freien Loopback-Port und entfernt den Testcontainer danach.

## Listings zum Artikel

| Thema | Dateien |
| --- | --- |
| Renovate-Regeln und Bot-Konfiguration | [`renovate.json`](renovate.json), [`config.json.example`](config.json.example) |
| Statusdienst mit gepinntem Nginx-Image | [`Dockerfile`](Dockerfile), [`index.html`](index.html) |
| Terraform-Testnetz | [`main.tf`](terraform/main.tf), [Provider-Lockfile](terraform/.terraform.lock.hcl) |
| CI und Testskript | [Workflow fürs eigene Testrepo](.github/workflows/ci.yml), [gemeinsame Prüfschritte](.github/actions/check/action.yml), [`check.sh`](check.sh) |
| CI im Begleitrepository | [`renovate-example.yml`](../.github/workflows/renovate-example.yml) |

## Renovate zunächst lokal ausführen

```bash
image=ghcr.io/renovatebot/renovate:45.12.1
docker run --rm --entrypoint renovate-config-validator \
  -v "$PWD:/repo:ro" -w /repo "$image" --strict
docker run --rm -e LOG_LEVEL=debug -e RENOVATE_GITHUB_COM_TOKEN \
  -v "$PWD:/repo:ro" -w /repo "$image" \
  --platform=local --dry-run=lookup
```

Die Befehle laufen aus `renovate/`. Der Validator liest `renovate.json`. Der Lookup prüft Docker-Image, Terraform-Abhängigkeiten und GitHub-Actions-Referenzen, ohne Branches oder PRs anzulegen. Bei einem GitHub-API-Limit ein geeignetes Token als Umgebungsvariable `RENOVATE_GITHUB_COM_TOKEN` setzen. Der gezeigte Docker-Aufruf reicht die Variable weiter, wenn sie gesetzt ist.

## Einen Update-PR im eigenen Testrepository ausprobieren

1. `Dockerfile`, `index.html`, `check.sh`, `terraform/`, `.github/`, `.dockerignore`, `.gitignore` und `renovate.json` in die Wurzel eines eigenen Testrepositorys übernehmen. Workflow und gemeinsame Action aus `.github/` gehören zusammen. Aus `terraform/` werden nur `main.tf` und `.terraform.lock.hcl` benötigt.
2. `config.json.example` außerhalb des Git-Verzeichnisses als `config.json` ablegen und `repositories` auf dieses Testrepository setzen. Die Datei enthält ausschließlich die Bot-Konfiguration. Token und sonstige Secrets bleiben in einer separat geschützten Umgebungsdatei mit `RENOVATE_TOKEN` oder im Secret Store.
3. Ein dediziertes GitHub-Konto oder eine eigene App mit Schreibrechten für Branches und Pull Requests im Zielrepository verwenden. Für Änderungen an Workflow-Dateien sind zusätzliche Berechtigungen nötig. Für das Dependency Dashboard braucht der Bot Zugriff auf Issues.

```bash
docker run --rm --env-file "$HOME/.config/renovate/bot.env" \
  -e RENOVATE_CONFIG_FILE=/etc/renovate/config.json \
  -v "$HOME/.config/renovate/config.json:/etc/renovate/config.json:ro" \
  ghcr.io/renovatebot/renovate:45.12.1 --dry-run=full
```

Für einen Pinning-PR den `@sha256:…`-Teil des Nginx-Images nur im eigenen Testrepository entfernen. Nach Sichtung des Dry-Runs den Aufruf dort ohne `--dry-run=full` starten. Ein Zeitplan für wiederkehrende Läufe liegt außerhalb des Containers, etwa in der CI-Plattform.

## Mehr auf GitHub

Hat Ihnen das Beispiel geholfen, freue ich mich über einen [Stern für das Repository](https://github.com/philiplorenz-code/heinemann). Für weitere Praxisbeispiele können Sie mir [auf GitHub folgen](https://github.com/philiplorenz-code).
