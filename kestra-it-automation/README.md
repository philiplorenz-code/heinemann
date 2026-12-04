# Kestra: Alles im Takt

Begleitlabor zum IT-Administrator-Artikel **„Alles im Takt – IT-Prozesse mit Kestra orchestrieren“**. Das fiktive Unternehmen Nordstern führt Identitäten in Microsoft Entra ID und benötigt zusätzlich lokale Konten für zwei simulierte Fachanwendungen.

| Abteilung | Identitätskonto und zwei Gruppen | ERP via PowerShell | Auftragsverwaltung via HTTP |
| --- | --- | --- | --- |
| IT | Ja | – | – |
| Finance | Ja | Ja | – |
| Sales | Ja | Ja | Ja |

## Installation ohne Entra-Tenant

Benötigt werden macOS oder Linux auf ARM64/x86-64, Git, curl, Python ≥ 3.10, ein **lokaler** Docker-Daemon und das moderne Compose-Plugin (`docker compose`). Docker braucht mindestens 2 CPUs und 3 GiB RAM; empfohlen sind 4 CPUs und 4 GiB RAM sowie 8 GiB freier Speicher (Prüfung ab 4 GiB). Der gewählte Loopback-Port muss frei sein. Keine Systempakete werden auf dem Host installiert.

Neuinstallation (nach Prüfung des Skripts):

```bash
f=$(mktemp) && curl -fsSL 'https://raw.githubusercontent.com/philiplorenz-code/heinemann/main/kestra-it-automation/setup.sh' -o "$f" && bash "$f" --ref main
```

Ist der Standardport 18080 belegt, beim selben Befehl einen freien Port angeben, zum Beispiel mit `--port 18081`:

```bash
f=$(mktemp) && curl -fsSL 'https://raw.githubusercontent.com/philiplorenz-code/heinemann/main/kestra-it-automation/setup.sh' -o "$f" && bash "$f" --ref main --port 18081
```

Der Standard für `--ref` ist `main`. Für die Veröffentlichung dieselbe feste Commit-SHA in URL und `--ref` verwenden. Das Ziel `~/kestra-ita-lab` (mit `--dir /absoluter/pfad` änderbar) darf bei einer Neuinstallation noch nicht existieren. Bei bestehendem Checkout im Unterverzeichnis `kestra-it-automation` den Befehl `bash setup.sh --local` verwenden. Dieser Modus behält `.env` samt `LAB_PORT` bei und akzeptiert kein `--port`. Wegen des festen Netzes `ita-kestra-runners` ist pro Docker-Daemon ein Lab vorgesehen, auch bei verschiedenen Ports oder Zielpfaden. `setup.sh` überspringt identische importierte Quellen und überschreibt keine geänderten Flows oder Namespace-Dateien.

Kestra ist anschließend unter **http://localhost:18080** erreichbar (mit `--port 18081` unter **http://localhost:18081**). Benutzername `lab@example.invalid`, Passwort `LAB_UI_PASSWORD` aus der lokalen, ignorierten `.env`. Unter **Flows → ita.kestra → first-flow → Execute** kann man `name` übergeben. `onboarding` verwendet als Standardbeispiel `S1001`, Max Berger, Sales, `DE`. Jede neue Personalnummer muss zu einer fiktiven Person gehören. Für einen Webhook ein JSON-Objekt mit allen fünf Eingabefeldern an `/api/v1/main/executions/webhook/ita.kestra/onboarding/<key>` senden. `<key>` ist der base64-dekodierte `LAB_WEBHOOK_KEY`; niemals in Chat, Shell-History, Proxy-Log oder Screenshot kopieren. Die oben genannte UI-Anmeldung ist dafür nicht erforderlich.

## Komponenten

- **Kestra OSS 2.1.0**: offizielles `-slim`-Image plus Python- und PowerShell-Plugin 1.18.9 (Release-Artefakte mit SHA-256-Prüfung). PostgreSQL 17.10 hält Repository und Queue; ein getrenntes Volume hält Kestra Storage und die Namespace-Dateien.
- **Docker Task Runner**: Python 3.13.13 und selbst gebautes PowerShell 7.6.4 auf Ubuntu 24.04 (ARM64 und AMD64, Release-Tarball mit Prüfsumme). Der Runner für PowerShell hängt am benannten Netzwerk `ita-kestra-runners`. Kestras Worker erreicht dasselbe Netz für native HTTP-Aufrufe zur Auftragsverwaltung.
- **Zwei kleine Python-HTTP-Dienste**, ohne externe Python-Abhängigkeiten: `legacy` implementiert `GET`/`PUT` auf `/erp/{employeeId}` und `/orders/{employeeId}` mit SQLite. `identity` implementiert ausschließlich Benutzeranlage, zwei Gruppenzuordnungen und deren Verifikation. Es hat ein getrenntes Netz mit Kestra und PostgreSQL und ist nicht vom Task-Runner-Netz erreichbar. Im Standardmodus nutzt es eine eigene SQLite-Datenbank; mit expliziter Konfiguration nutzt es Microsoft Graph v1.0.
- **Flow**: Python normalisiert und berechnet in einer zentralen Abteilungsmatrix die Verzweigungen. Anschließend folgen drei native HTTP-Tasks zur Identitätskomponente, `Parallel` mit zwei `If`-Zweigen und die Verifikation. Die HTTP-Tasks sprechen im Live-Modus **nicht selbst** direkt mit Graph. Der Graph-Adapter erhält, nutzt und verwirft das OAuth-Token außerhalb von Kestra. Graph-Payloads und -IDs werden nicht an Kestra zurückgereicht.

## Live-Modus – ausschließlich im dedizierten Testtenant

Im Projektordner mit der Azure CLI als **aktiver Global Administrator oder Privileged Role Administrator** im beabsichtigten Testtenant anmelden. Die initiale, verifizierte `*.onmicrosoft.com`-Domäne und Tenant-ID bewusst einsetzen:

```bash
bash setup-entra.sh setup --tenant '<test-tenant-id>' --domain '<test>.onmicrosoft.com' --apply
docker compose restart identity
bash tests/e2e-test.sh --mode graph
bash setup-entra.sh inspect --tenant '<test-tenant-id>'
```

Der Einrichter erstellt eine separat markierte Single-Tenant-Anwendung mit Service Principal, vier gewöhnliche Sicherheitsgruppen und ein sieben Tage gültiges Secret. Er vergibt ausschließlich `User.ReadWrite.All` (Lesen der vollständigen Benutzerattribute und Erstellen) und `GroupMember.ReadWrite.All` (Lesen/Schreiben gewöhnlicher direkter Mitgliedschaften) als Anwendungseinstellungen und prüft die Leserechte app-only. `User.Create` allein genügt nicht für den Lese-/Vergleichsschritt. Wenn CLI-Consent abgewiesen wird, wie im Skript beschrieben im Entra-Portal für **genau die beiden beantragten Rollen** erteilen und Setup wiederholen. Die Rechte gelten **tenantweit**; der Adapter begrenzt seine eigenen Operationen, nicht die Rechte des Service Principals. Er besitzt keine Rollenverwaltungsrechte. Keine Lizenzen, keine Rollen, keine aktivierten Konten. Nach dem Setup wechselt jeder Neustart von `identity` in den Live-Modus, solange `.lab/identity/graph.json` vorhanden ist. Zum Rückwechsel die Datei aus dem Mount-Pfad verschieben und `identity` neu starten. Zielmodus vor jedem Lauf prüfen, z. B. über `docker compose exec -T identity python -c 'import urllib.request as u; print(u.urlopen("http://127.0.0.1:8000/health").read().decode())'`.

Bereits vorhandene UPNs werden nur wiederverwendet, wenn die lokale Eigentümerdatenbank die Graph-Objekt-ID kennt und die Identitätsattribute exakt übereinstimmen. Verlorene Schreibbestätigung oder verlorene SQLite-Daten: nicht automatisch übernehmen, sondern im Tenant manuell klären. Mitgliedschaften werden vor dem Schreiben geprüft und am Ende erneut gelesen. Langsam sichtbare Änderungen können einen neuen Lauf erfordern. Das Labor ist kein Offboarding- oder Änderungsworkflow: Abteilungswechsel oder korrigierte Stammdaten werden als Konflikt behandelt.

## Fehlerfall und Tests

`bash tests/smoke-test.sh` validiert den ersten Flow. `bash tests/e2e-test.sh` verwendet neue fiktive Personalnummern im Mock-Modus. Mit `--batch 12345` kann man die Testnummern explizit vorgeben; für einen neuen Durchlauf eine neue Nummer wählen. Der Test konfiguriert HTTP 503 pro Auftragskonto lokal per `docker compose exec` in SQLite (`2`: zwei temporäre Fehler, `-1`: bis zur Freigabe, `0`: deaktiviert). Es gibt keinen Admin-HTTP-Endpunkt. Der HTTP-Task versucht maximal dreimal (einschließlich Erstversuch), mit konstant 3 Sekunden zwischen den Task-Versuchen. Der zugrunde liegende Apache HTTP-Client wiederholt eine 503-Anfrage einmal innerhalb eines Task-Versuchs; HTTP-Aufrufe und Task-Versuche daher nicht gleichsetzen. Der labinterne Adapter reicht dauerhafte fachliche Fehler als `{ok:false, code, error}` zurück; `Fail` wertet das ohne Task-Retry aus. Erschöpfte Fehler rufen `errors` auf. Graph 429 respektiert kurze `Retry-After`-Werte; bei langer Wartezeit kontrolliert abbrechen und später neu ausführen.

Es gibt kein Rollback über Systemgrenzen hinweg. Zielsysteme kontrollieren, Störung beheben und mit exakt denselben Eingaben eine **neue** Execution starten. Konten und Gruppenbeziehungen werden dabei nicht dupliziert. `docker compose down` stoppt das Lab und behält seine benannten Volumes.

## Sicherheit und Bereinigung

- Nur vertrauenswürdige Flows und Skripte importieren: Der Docker-Socket gibt Kestra weitreichende Kontrolle über die Docker-Engine bzw. VM. Keine öffentliche Bindung, kein Produktivbetrieb, keine echten Mitarbeiterdaten. Der Port ist auf IPv4-Loopback beschränkt; PostgreSQL, Adapter, Legacy- und Management-Port werden nicht veröffentlicht.
- OSS-Webhook-Secret: `SECRET_WEBHOOK_KEY` (base64 ist **keine** Verschlüsselung); die Konfiguration deaktiviert das Kestra-HTTP-Access-Log wegen des Schlüssels in der URL. Graph-Kredentials bleiben als Datei mit Modus 0600 im geschützten `.lab/`-Verzeichnis und werden nur bei `identity` read-only eingehängt. Keine Credentials in HTTP-Task-Outputs. .env-, Volume- und Docker-Admin-Zugriff bleiben sensibel.
- Cleanup zuerst ohne `--apply` als Vorschau: `bash setup-entra.sh cleanup --tenant '<test-tenant-id>'`. Für die tatsächliche Bereinigung laufende Executions beenden, Kestra stoppen (`docker compose stop kestra`), Identitätscontainer und Volumes behalten und dann denselben Befehl mit `--apply` ausführen. Der Helfer prüft Tenant, ID-Register, Label und Objektmerkmale und verweigert Gruppen mit unbekannten Mitgliedern. Erst danach für ein nicht mehr benötigtes Lab `docker compose down -v` ausführen. Bei Cleanup-Fehlern Ledger behalten und nicht blind nach Namenspräfix löschen.
