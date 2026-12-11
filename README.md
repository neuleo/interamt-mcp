# interamt-mcp

Ein MCP-Server (Model Context Protocol) für das öffentliche Karriereportal **[interamt.de](https://interamt.de)** zur automatisierten Jobsuche, Detailanalyse, PDF-Bereitstellung und dauerhaften Suchjob-/Cronjob-Überwachung mit **MCPHub** und KI-Agenten (z. B. **Hermes**).

## Features

- **Alle Website-Filter abgedeckt:** Textsuche, erweiterte boolesche Suche (`any_words`, `all_words`, `exclude_words`, `exact_phrase`), Dienstverhältnisse (`Beamte`, `Tarifbeschäftigte`, `Ruhestand`, `Ausbildung/Praktikum/Duales Studium`), alle 22 Fachbereiche, Beschäftigungsdauer (`unbefristet`, `befristet`, `befristet, Option unbefristet`), Dienstort (`Home Office`, `Hybrid`, `Vor Ort`), Teilzeit/Vollzeit, PLZ/Ort + Luftlinien-Umkreis, Beamten-Laufbahn & Besoldung (`A2`–`AW R1`), alle 46 Tarifsysteme (`TVöD-VKA`, `TVöD-Bund`, `TV-L`, `Bruttoentgelt` usw.) inkl. `von`/`bis`-Entgeltgruppen, Ausbildungsarten & Qualifikation sowie Schnellsuche (`kennung` / `stellenangebot_id`).
- **Echte Sortierung & Pagination:** Unterstützt serverseitige Sortierung aller 10 Spalten (`eingestellt`, `frist`, `entfernung`, `bezeichnung`, `behoerde`, `besoldung`, `entgelt`, `plz_ort`, `dienstort`, `id`) sowie Wicket-`mehr laden`-Pagination bis 100 Treffer.
- **Permanente URLs & Vollständige Details:** Liefert langlebige Direktlinks (`https://interamt.de/koop/app/stelle?id=<ID>`), strukturierte Metadaten, vollständigen Ausschreibungstext, Ansprechpartner (`email`, `phone`) und löst den finalen `Bewerbungsseite`-Link auf.
- **PDF-Download-Router:** Stellt das offizielle Interamt-Ausschreibungs-PDF unter **`GET /pdf/<job_id>.pdf`** (sowie `/pdf/<job_id>`) per HTTP bereit und cached es auf Wunsch lokal.
- **Persistente Suchjobs & Cronjob-Monitoring (`SQLite`):** Da `interamt.de` kein eigenes Agenten-Monitoring bietet, speichert `interamt-mcp` Suchprofile dauerhaft (`interamt_save_search_job`) und prüft diese regelmäßig über `interamt_check_new_jobs` auf neue Stellen sowie Änderungen an Frist, Besoldung oder Entgeltgruppe.

## Verfügbare MCP-Tools

1. `interamt_search_jobs` – Vollständige Stellensuche mit allen Detailsuche- & Schnellsuche-Filtern
2. `interamt_list_filter_options` – Live-Abruf aller gültigen Filterwerte inkl. Entgeltgruppen zu einem Tarifsystem
3. `interamt_resolve_location` – Offizielle Interamt PLZ-/Orts-Autovervollständigung
4. `interamt_get_job_details` – Vollständige Details, Kontakt, Ausschreibungstext, Bewerbungslink & PDF-Link
5. `interamt_get_job_pdf` – Lädt das offizielle PDF in den Cache und liefert Download-URL (`pdf_url`) & Metadaten
6. `interamt_save_search_job` – Speichert einen dauerhaften Suchjob (inkl. Live-Validierung aller Filter)
7. `interamt_list_search_jobs` – Listet alle gespeicherten Suchjobs inkl. Tracking-Statistik
8. `interamt_delete_search_job` – Löscht einen gespeicherten Suchjob
9. `interamt_check_new_jobs` – Cronjob-Prüfung (unterstützt sowohl gespeicherte Suchjobs als auch Inline-Filter)
10. `interamt_reset_cron_job` – Setzt die bisher gesehenen Stellen einer `search_job_id` zurück

---

## Installation & Inbetriebnahme (Docker + MCPHub)

### 1. Repository klonen & konfigurieren

```bash
git clone https://github.com/neuleo/interamt-mcp.git /mnt/docker/interamt-mcp
cd /mnt/docker/interamt-mcp
```

Falls **MCPHub** in einem eigenen Docker-Netzwerk (z. B. `mcphub_mcphub-network`) läuft, eine `docker-compose.override.yml` anlegen:

```yaml
services:
  interamt-mcp:
    environment:
      - INTERAMT_PUBLIC_BASE_URL=http://<HOST_IP_ODER_SERVICE>:8089
    networks:
      - mcphub_mcphub-network

networks:
  mcphub_mcphub-network:
    external: true
```

### 2. Container bauen und starten

```bash
docker compose up -d --build
```

Erreichbarkeitsprüfung:
- MCP Endpoint: `http://localhost:8089/mcp` (bzw. im MCPHub-Netz `http://interamt-mcp:8089/mcp`)
- PDF Download-Route Beispiel: `http://localhost:8089/pdf/1517914.pdf`

### 3. Einbindung in MCPHub

In MCPHub einen neuen Server vom Typ **`streamable-http`** registrieren:
- **Name:** `interamt-mcp`
- **URL:** `http://interamt-mcp:8089/mcp` (oder `http://<HOST_IP>:8089/mcp`)

### 4. Lokale Entwicklung / Tests (ohne Docker)

```bash
uv sync --extra dev
uv run pytest -v
uv run python -m src.server --transport streamable-http --host 0.0.0.0 --port 8089
```

### Wichtige Umgebungsvariablen

| Variable | Standard | Beschreibung |
| :--- | :--- | :--- |
| `INTERAMT_CACHE_DIR` | `/data/cache` | Speicherort für `cron_cache.db` und gecachte PDFs |
| `INTERAMT_PUBLIC_BASE_URL` | `http://localhost:8089` | Basis-URL für `pdf_url` in Tool-Antworten |
| `INTERAMT_ALLOWED_HOSTS` | *(leer)* | Komma-getrennte erlaubte `Host`-Header (falls DNS-Rebinding-Schutz aktiv sein soll) |
| `INTERAMT_STATELESS_HTTP` | `false` | Optional `true` für zustandslosen Streamable-HTTP-Betrieb |
