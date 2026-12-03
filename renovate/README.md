# Updates ohne Konfigurationsdrift

Begleitbeispiel zum IT-Administrator-Artikel über Renovate für Docker, Terraform und CI/CD. Ein statischer Statusdienst wird aus einem offiziellen Nginx-Image gebaut. Terraform skizziert sein Testnetz, GitHub Actions prüft den Build und den Plan.

## Beispiel prüfen

Mit Terraform, Docker und curl aus diesem Verzeichnis `./check.sh` aufrufen. Der Terraform-Plan arbeitet mit dem lokalen Docker-Host. Er wird nicht angewendet. Der HTTP-Test startet einen Container auf einem freien Loopback-Port und entfernt ihn beim Ende des Skripts. `Dockerfile` enthält zum Einstieg bewusst einen Tag ohne Digest, damit Renovate das Pinning vorschlagen kann.

## Renovate zunächst lokal ausführen

```bash
image=ghcr.io/renovatebot/renovate:45.12.1
docker run --rm --entrypoint renovate-config-validator \
  -v "$PWD:/repo:ro" -w /repo "$image" --strict
docker run --rm -e LOG_LEVEL=debug \
  -v "$PWD:/repo:ro" -w /repo "$image" \
  --platform=local --dry-run=lookup
```

Der Validator liest `renovate.json`. Der lokale Lauf schlägt die erkannten Abhängigkeiten nach. Bei einem GitHub-API-Limit ein geeignetes Token über die Umgebungsvariable `RENOVATE_GITHUB_COM_TOKEN` einschleusen und mit `-e RENOVATE_GITHUB_COM_TOKEN` an Docker weiterreichen.

## Einen Update-PR im eigenen Testrepository ausprobieren

1. `Dockerfile`, `index.html`, `check.sh`, `terraform/`, `.github/`, `.gitignore` und `renovate.json` in ein eigenes Testrepository übernehmen. Der Ordner `.github` gehört an dessen Wurzel.
2. `config.json.example` außerhalb des Git-Verzeichnisses als `config.json` ablegen und `repositories` auf dieses Testrepository setzen. Die Datei enthält ausschließlich die Bot-Konfiguration. Token und sonstige Secrets bleiben in einer separat geschützten Umgebungsdatei mit `RENOVATE_TOKEN` oder im Secret Store.
3. Ein dediziertes GitHub-Konto oder eine eigene App mit Schreibrechten für Branches und Pull Requests im Zielrepository verwenden. Für Änderungen an Workflow-Dateien sind zusätzliche Berechtigungen nötig. Für das Dependency Dashboard braucht der Bot Zugriff auf Issues.

```bash
docker run --rm --env-file "$HOME/.config/renovate/bot.env" \
  -e RENOVATE_CONFIG_FILE=/etc/renovate/config.json \
  -v "$HOME/.config/renovate/config.json:/etc/renovate/config.json:ro" \
  ghcr.io/renovatebot/renovate:45.12.1 --dry-run=full
```

Nach Sichtung der geplanten Änderungen den Aufruf für das Testrepository ohne `--dry-run=full` starten. Ein laufender Zeitplan liegt außerhalb des Containers, etwa bei einem Host-Timer oder dem Scheduler der eigenen CI-Plattform. Im Begleitrepository selbst läuft die Prüfung der Beispiele in `.github/workflows/renovate-example.yml`.
