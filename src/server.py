"""
Interamt.de MCP Server.
Provides full German public-sector job search across all Interamt Wicket filters,
live option & PLZ discovery, full job details + application URL resolution,
HTTP PDF download routing (/pdf/{job_id}.pdf), and persistent SQLite Suchjobs / cron monitoring.
"""

import argparse
import json
import logging
import os
import re
import sys
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse

from .client import DEFAULT_CACHE_DIR, InteramtApiError, InteramtClient
from .cron_cache import InteramtCronCache

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("interamt-mcp")

CACHE_DIR = os.environ.get("INTERAMT_CACHE_DIR", DEFAULT_CACHE_DIR)
PUBLIC_BASE_URL = os.environ.get("INTERAMT_PUBLIC_BASE_URL", "").strip() or None

client = InteramtClient(cache_dir=CACHE_DIR, public_base_url=PUBLIC_BASE_URL)
cron_cache = InteramtCronCache(db_path=os.path.join(CACHE_DIR, "cron_cache.db"))

app = MCPServer("interamt-mcp")

_DIGITS_RE = re.compile(r"^\d{4,12}$")


def _err_json(error_type: str, error: str, status_code: Optional[int] = None) -> str:
    payload: dict[str, Any] = {"error_type": error_type, "error": error}
    if status_code is not None:
        payload["status_code"] = status_code
    return json.dumps(payload, ensure_ascii=False)


async def _serve_pdf_by_id(raw_id: str):
    job_id = raw_id.removesuffix(".pdf").strip()
    if not _DIGITS_RE.match(job_id):
        return JSONResponse({"error": f"Invalid Interamt job_id '{raw_id}'"}, status_code=400)
    try:
        info = await client.ensure_pdf(job_id)
    except InteramtApiError as exc:
        status = exc.status_code or (404 if exc.error_type in ("not_found", "pdf_unavailable") else 502)
        return JSONResponse({"error_type": exc.error_type, "error": exc.message}, status_code=status)
    except Exception as exc:
        logger.warning("PDF-Abruf für %s fehlgeschlagen: %s", job_id, exc)
        return JSONResponse({"error": str(exc)}, status_code=502)

    return FileResponse(
        info.local_path,
        media_type="application/pdf",
        filename=f"Interamt_Stelle_{job_id}.pdf",
    )


@app.custom_route("/pdf/{job_id}.pdf", methods=["GET"])
async def serve_job_pdf_dot(request: Request):
    """Download/serve cached Interamt job posting PDF over HTTP (/pdf/1517914.pdf)."""
    return await _serve_pdf_by_id(request.path_params.get("job_id", ""))


@app.custom_route("/pdf/{job_id}", methods=["GET"])
async def serve_job_pdf_plain(request: Request):
    """Download/serve cached Interamt job posting PDF over HTTP (/pdf/1517914)."""
    return await _serve_pdf_by_id(request.path_params.get("job_id", ""))


def _build_filter_kwargs(
    suchtext: Optional[str] = None,
    any_words: Optional[str] = None,
    all_words: Optional[str] = None,
    exclude_words: Optional[str] = None,
    exact_phrase: Optional[str] = None,
    dienstverhaeltnisse: Optional[list[str]] = None,
    bereiche: Optional[list[str]] = None,
    beschaeftigungsdauer: Optional[str] = None,
    dienstort: Optional[list[str]] = None,
    arbeitszeit: Optional[str] = None,
    plz_oder_ort: Optional[str] = None,
    umkreis_km: Optional[int] = None,
    beamten_laufbahn: Optional[str] = None,
    besoldung_von: Optional[str] = None,
    besoldung_bis: Optional[str] = None,
    tarifsystem: Optional[str] = None,
    entgelt_von: Optional[str] = None,
    entgelt_bis: Optional[str] = None,
    ausbildungsarten: Optional[list[str]] = None,
    qualifikation_von: Optional[str] = None,
    qualifikation_bis: Optional[str] = None,
    kennung: Optional[str] = None,
    stellenangebot_id: Optional[str] = None,
    sort_by: str = "eingestellt",
    sort_order: Optional[str] = None,
) -> dict[str, Any]:
    return {
        "suchtext": suchtext,
        "any_words": any_words,
        "all_words": all_words,
        "exclude_words": exclude_words,
        "exact_phrase": exact_phrase,
        "dienstverhaeltnisse": dienstverhaeltnisse,
        "bereiche": bereiche,
        "beschaeftigungsdauer": beschaeftigungsdauer,
        "dienstort": dienstort,
        "arbeitszeit": arbeitszeit,
        "plz_oder_ort": plz_oder_ort,
        "umkreis_km": umkreis_km,
        "beamten_laufbahn": beamten_laufbahn,
        "besoldung_von": besoldung_von,
        "besoldung_bis": besoldung_bis,
        "tarifsystem": tarifsystem,
        "entgelt_von": entgelt_von,
        "entgelt_bis": entgelt_bis,
        "ausbildungsarten": ausbildungsarten,
        "qualifikation_von": qualifikation_von,
        "qualifikation_bis": qualifikation_bis,
        "kennung": kennung,
        "stellenangebot_id": stellenangebot_id,
        "sort_by": sort_by,
        "sort_order": sort_order,
    }


@app.tool()
async def interamt_list_filter_options(
    tarifsystem: Optional[str] = None,
    force_refresh: bool = False,
) -> str:
    """
    Liefert alle gültigen Suchfilter-Optionen direkt live aus interamt.de:
    Dienstverhältnisse, 22 Fachbereiche, Beschäftigungsdauer, Dienstort, Arbeitszeit,
    Beamten-Laufbahnen, Besoldungsgruppen (A2–AW R1), alle 46 Tarifsysteme,
    Ausbildungsarten, Qualifikationen sowie Sortieroptionen.
    Mit tarifsystem (z. B. 'TVöD-VKA', 'TV-L', 'TVöD-Bund', 'Bruttoentgelt') werden
    zusätzlich die exakten Entgeltgruppen (entgeltgruppen_for_selected_tarif) geladen.
    """
    try:
        catalog = await client.list_filter_options(tarifsystem=tarifsystem, force_refresh=force_refresh)
        return json.dumps(catalog.model_dump(), ensure_ascii=False, indent=2)
    except InteramtApiError as exc:
        return _err_json(exc.error_type, exc.message, exc.status_code)
    except Exception as exc:
        return _err_json("upstream_error", str(exc))


@app.tool()
async def interamt_resolve_location(query: str) -> str:
    """
    Fragt die offizielle Interamt-PLZ-/Orts-Autovervollständigung ab
    (z. B. 'Gummersbach' -> '51641', '51643', '51645', '51647').
    Ideal vor einer Umkreissuche mit plz_oder_ort + umkreis_km.
    """
    try:
        suggestions = await client.resolve_location(query)
        return json.dumps(
            {
                "query": query,
                "count": len(suggestions),
                "suggestions": [s.model_dump() for s in suggestions],
            },
            ensure_ascii=False,
            indent=2,
        )
    except InteramtApiError as exc:
        return _err_json(exc.error_type, exc.message, exc.status_code)
    except Exception as exc:
        return _err_json("upstream_error", str(exc))


@app.tool()
async def interamt_search_jobs(
    suchtext: Optional[str] = None,
    any_words: Optional[str] = None,
    all_words: Optional[str] = None,
    exclude_words: Optional[str] = None,
    exact_phrase: Optional[str] = None,
    dienstverhaeltnisse: Optional[list[str]] = None,
    bereiche: Optional[list[str]] = None,
    beschaeftigungsdauer: Optional[str] = None,
    dienstort: Optional[list[str]] = None,
    arbeitszeit: Optional[str] = None,
    plz_oder_ort: Optional[str] = None,
    umkreis_km: Optional[int] = None,
    beamten_laufbahn: Optional[str] = None,
    besoldung_von: Optional[str] = None,
    besoldung_bis: Optional[str] = None,
    tarifsystem: Optional[str] = None,
    entgelt_von: Optional[str] = None,
    entgelt_bis: Optional[str] = None,
    ausbildungsarten: Optional[list[str]] = None,
    qualifikation_von: Optional[str] = None,
    qualifikation_bis: Optional[str] = None,
    kennung: Optional[str] = None,
    stellenangebot_id: Optional[str] = None,
    sort_by: str = "eingestellt",
    sort_order: Optional[str] = None,
    max_results: int = 20,
) -> str:
    """
    Durchsucht interamt.de (öffentlicher Dienst) über alle Filter der Detailsuche & Schnellsuche:
    - Textsuche: suchtext oder boolesch (any_words, all_words, exclude_words, exact_phrase)
    - Dienstverhältnis: ['Beamte', 'Tarifbeschäftigte', 'Ruhestand', 'Ausbildung/Praktikum/Duales Studium']
    - Bereiche: 22 Fachbereiche (z. B. ['IT und Telekommunikation', 'Allgemeine Verwaltung'])
    - Beschäftigungsdauer: 'unbefristet', 'befristet', 'befristet, Option unbefristet', 'offen'
    - Dienstort: ['Home Office', 'Hybrid', 'Vor Ort']
    - Arbeitszeit: 'Teilzeit', 'Vollzeit', 'offen'
    - Ort: plz_oder_ort (z. B. '51643' oder 'Gummersbach') + umkreis_km (km Luftlinie)
    - Beamte: beamten_laufbahn, besoldung_von, besoldung_bis (z. B. 'A11'..'A13')
    - Tarif: tarifsystem (z. B. 'TVöD-VKA', 'TV-L') + entgelt_von, entgelt_bis (z. B. 'E 11'..'E 13')
    - Ausbildung: ausbildungsarten, qualifikation_von, qualifikation_bis
    - Schnellsuche: kennung oder stellenangebot_id
    - Sortierung: sort_by ('eingestellt', 'frist', 'entfernung', 'bezeichnung', 'behoerde', 'besoldung', 'entgelt', 'plz_ort', 'dienstort', 'id'), sort_order ('asc'/'desc'), max_results (1..100).
    """
    try:
        res = await client.search(
            max_results=max_results,
            **_build_filter_kwargs(
                suchtext=suchtext,
                any_words=any_words,
                all_words=all_words,
                exclude_words=exclude_words,
                exact_phrase=exact_phrase,
                dienstverhaeltnisse=dienstverhaeltnisse,
                bereiche=bereiche,
                beschaeftigungsdauer=beschaeftigungsdauer,
                dienstort=dienstort,
                arbeitszeit=arbeitszeit,
                plz_oder_ort=plz_oder_ort,
                umkreis_km=umkreis_km,
                beamten_laufbahn=beamten_laufbahn,
                besoldung_von=besoldung_von,
                besoldung_bis=besoldung_bis,
                tarifsystem=tarifsystem,
                entgelt_von=entgelt_von,
                entgelt_bis=entgelt_bis,
                ausbildungsarten=ausbildungsarten,
                qualifikation_von=qualifikation_von,
                qualifikation_bis=qualifikation_bis,
                kennung=kennung,
                stellenangebot_id=stellenangebot_id,
                sort_by=sort_by,
                sort_order=sort_order,
            ),
        )
        return json.dumps(res.model_dump(), ensure_ascii=False, indent=2)
    except ValueError as exc:
        return _err_json("validation_error", str(exc))
    except InteramtApiError as exc:
        return _err_json(exc.error_type, exc.message, exc.status_code)
    except Exception as exc:
        return _err_json("upstream_error", str(exc))


@app.tool()
async def interamt_get_job_details(
    job_id: str,
    resolve_apply_url: bool = True,
    cache_pdf: bool = False,
) -> str:
    """
    Lädt eine vollständige Interamt-Stellenausschreibung über die permanente URL
    https://interamt.de/koop/app/stelle?id=<job_id>:
    Alle strukturierten Metadaten (Behörde, Kennung, Adresse, Besoldung/Entgelt,
    Wochenarbeitszeit, Frist), Volltextbeschreibung, Kontakt (Name, E-Mail, Telefon),
    optional aufgelöster finaler Bewerbungslink (resolve_apply_url=True) sowie
    PDF-Download-URL (/pdf/<job_id>.pdf; optional direkt vorgeladen bei cache_pdf=True).
    """
    try:
        detail = await client.get_detail(
            job_id=job_id,
            resolve_apply_url=resolve_apply_url,
            cache_pdf=cache_pdf,
        )
        return json.dumps(detail.model_dump(), ensure_ascii=False, indent=2)
    except InteramtApiError as exc:
        return _err_json(exc.error_type, exc.message, exc.status_code)
    except Exception as exc:
        return _err_json("upstream_error", str(exc))


@app.tool()
async def interamt_get_job_pdf(job_id: str) -> str:
    """
    Lädt das offizielle Ausschreibungs-PDF einer Interamt-Stelle herunter, cached es lokal
    und liefert sowohl pdf_route (/pdf/<job_id>.pdf) als auch die vollständige HTTP pdf_url
    (abhängig von INTERAMT_PUBLIC_BASE_URL), local_path und size_bytes zurück.
    """
    try:
        info = await client.ensure_pdf(job_id)
        return json.dumps(info.model_dump(), ensure_ascii=False, indent=2)
    except InteramtApiError as exc:
        return _err_json(exc.error_type, exc.message, exc.status_code)
    except Exception as exc:
        return _err_json("upstream_error", str(exc))


@app.tool()
async def interamt_save_search_job(
    search_job_id: str,
    description: Optional[str] = None,
    suchtext: Optional[str] = None,
    any_words: Optional[str] = None,
    all_words: Optional[str] = None,
    exclude_words: Optional[str] = None,
    exact_phrase: Optional[str] = None,
    dienstverhaeltnisse: Optional[list[str]] = None,
    bereiche: Optional[list[str]] = None,
    beschaeftigungsdauer: Optional[str] = None,
    dienstort: Optional[list[str]] = None,
    arbeitszeit: Optional[str] = None,
    plz_oder_ort: Optional[str] = None,
    umkreis_km: Optional[int] = None,
    beamten_laufbahn: Optional[str] = None,
    besoldung_von: Optional[str] = None,
    besoldung_bis: Optional[str] = None,
    tarifsystem: Optional[str] = None,
    entgelt_von: Optional[str] = None,
    entgelt_bis: Optional[str] = None,
    ausbildungsarten: Optional[list[str]] = None,
    qualifikation_von: Optional[str] = None,
    qualifikation_bis: Optional[str] = None,
    kennung: Optional[str] = None,
    stellenangebot_id: Optional[str] = None,
    sort_by: str = "eingestellt",
    sort_order: Optional[str] = None,
) -> str:
    """
    Speichert oder aktualisiert einen dauerhaften Suchjob (Suchprofil) in SQLite.
    Alle Filter werden vor dem Speichern live gegen interamt.de validiert.
    Danach kann interamt_check_new_jobs(search_job_id=...) einfach ohne erneute
    Filterangabe regelmäßig per Cronjob ausgeführt werden.
    """
    kwargs = _build_filter_kwargs(
        suchtext=suchtext,
        any_words=any_words,
        all_words=all_words,
        exclude_words=exclude_words,
        exact_phrase=exact_phrase,
        dienstverhaeltnisse=dienstverhaeltnisse,
        bereiche=bereiche,
        beschaeftigungsdauer=beschaeftigungsdauer,
        dienstort=dienstort,
        arbeitszeit=arbeitszeit,
        plz_oder_ort=plz_oder_ort,
        umkreis_km=umkreis_km,
        beamten_laufbahn=beamten_laufbahn,
        besoldung_von=besoldung_von,
        besoldung_bis=besoldung_bis,
        tarifsystem=tarifsystem,
        entgelt_von=entgelt_von,
        entgelt_bis=entgelt_bis,
        ausbildungsarten=ausbildungsarten,
        qualifikation_von=qualifikation_von,
        qualifikation_bis=qualifikation_bis,
        kennung=kennung,
        stellenangebot_id=stellenangebot_id,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    try:
        test_res = await client.search(max_results=1, **kwargs)
    except ValueError as exc:
        return _err_json("validation_error", str(exc))
    except InteramtApiError as exc:
        return _err_json(exc.error_type, exc.message, exc.status_code)
    except Exception as exc:
        return _err_json("upstream_error", str(exc))

    saved = cron_cache.save_search_job(
        search_job_id=search_job_id,
        filters=kwargs,
        description=description,
    )
    return json.dumps(
        {
            "saved": True,
            "search_job_id": saved["search_job_id"],
            "description": saved["description"],
            "filters": saved["filters"],
            "current_matching_hits": test_res.total_hits,
            "warnings": test_res.warnings,
        },
        ensure_ascii=False,
        indent=2,
    )


@app.tool()
def interamt_list_search_jobs() -> str:
    """Listet alle gespeicherten Suchjobs (Suchprofile) inklusive Anzahl bisher gesehener Stellen auf."""
    jobs = cron_cache.list_search_jobs()
    return json.dumps({"count": len(jobs), "search_jobs": jobs}, ensure_ascii=False, indent=2)


@app.tool()
def interamt_delete_search_job(search_job_id: str, reset_seen: bool = True) -> str:
    """Löscht einen gespeicherten Suchjob (und optional dessen gesehene Stellen-Historie)."""
    res = cron_cache.delete_search_job(search_job_id=search_job_id, reset_seen=reset_seen)
    return json.dumps({"search_job_id": search_job_id, **res}, ensure_ascii=False)


@app.tool()
async def interamt_check_new_jobs(
    search_job_id: str,
    suchtext: Optional[str] = None,
    any_words: Optional[str] = None,
    all_words: Optional[str] = None,
    exclude_words: Optional[str] = None,
    exact_phrase: Optional[str] = None,
    dienstverhaeltnisse: Optional[list[str]] = None,
    bereiche: Optional[list[str]] = None,
    beschaeftigungsdauer: Optional[str] = None,
    dienstort: Optional[list[str]] = None,
    arbeitszeit: Optional[str] = None,
    plz_oder_ort: Optional[str] = None,
    umkreis_km: Optional[int] = None,
    beamten_laufbahn: Optional[str] = None,
    besoldung_von: Optional[str] = None,
    besoldung_bis: Optional[str] = None,
    tarifsystem: Optional[str] = None,
    entgelt_von: Optional[str] = None,
    entgelt_bis: Optional[str] = None,
    ausbildungsarten: Optional[list[str]] = None,
    qualifikation_von: Optional[str] = None,
    qualifikation_bis: Optional[str] = None,
    kennung: Optional[str] = None,
    stellenangebot_id: Optional[str] = None,
    sort_by: str = "eingestellt",
    sort_order: Optional[str] = None,
    max_results: int = 40,
    auto_mark: bool = True,
) -> str:
    """
    Cronjob-/Suchjob-Tool für KI-Agenten (Hermes):
    Prüft ein Suchprofil auf interamt.de gegen den SQLite-Cache und meldet neue
    Stellenangebote sowie Änderungen an Frist, Besoldung oder Entgeltgruppe.
    Unterstützt alle Website-Filter direkt inline ODER lädt automatisch die
    gespeicherten Filter eines zuvor mit interamt_save_search_job angelegten Suchjobs.
    Über max_results (1..100, Standard 40) lässt sich die Prüftiefe steuern;
    coverage_complete zeigt an, ob der komplette Trefferbestand abgedeckt wurde.
    """
    inline = _build_filter_kwargs(
        suchtext=suchtext,
        any_words=any_words,
        all_words=all_words,
        exclude_words=exclude_words,
        exact_phrase=exact_phrase,
        dienstverhaeltnisse=dienstverhaeltnisse,
        bereiche=bereiche,
        beschaeftigungsdauer=beschaeftigungsdauer,
        dienstort=dienstort,
        arbeitszeit=arbeitszeit,
        plz_oder_ort=plz_oder_ort,
        umkreis_km=umkreis_km,
        beamten_laufbahn=beamten_laufbahn,
        besoldung_von=besoldung_von,
        besoldung_bis=besoldung_bis,
        tarifsystem=tarifsystem,
        entgelt_von=entgelt_von,
        entgelt_bis=entgelt_bis,
        ausbildungsarten=ausbildungsarten,
        qualifikation_von=qualifikation_von,
        qualifikation_bis=qualifikation_bis,
        kennung=kennung,
        stellenangebot_id=stellenangebot_id,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    saved_job = cron_cache.get_search_job(search_job_id)
    effective_kwargs = dict(inline)
    used_saved = False
    if saved_job:
        saved_filters = saved_job["filters"]
        # Apply saved filters wherever inline parameter is unset (None)
        # Note: sort_by defaults to "eingestellt"; preserve saved sort_by if user didn't change default or if no inline filters given
        has_any_inline = any(
            v is not None for k, v in inline.items() if k not in ("sort_by",)
        )
        for k, sv in saved_filters.items():
            if not has_any_inline:
                effective_kwargs[k] = sv
            elif effective_kwargs.get(k) is None:
                effective_kwargs[k] = sv
        used_saved = True

    try:
        res = await client.search(max_results=max_results, **effective_kwargs)
    except ValueError as exc:
        return _err_json("validation_error", str(exc))
    except InteramtApiError as exc:
        return _err_json(exc.error_type, exc.message, exc.status_code)
    except Exception as exc:
        return _err_json("upstream_error", str(exc))

    diff = cron_cache.diff_and_update(
        search_job_id=search_job_id,
        items=res.results,
        auto_mark=auto_mark,
    )
    stats = cron_cache.get_job_stats(search_job_id)
    coverage_complete = res.returned_count >= res.total_hits
    coverage_warning = (
        None
        if coverage_complete
        else (
            f"Es wurden nur die neuesten/ersten {res.returned_count} von {res.total_hits} passenden Stellen "
            f"geprüft. Ältere Stellen außerhalb dieses Fensters werden nicht erfasst – ggf. Suchfilter "
            f"verfeinern oder max_results (bis 100) erhöhen."
        )
    )

    return json.dumps(
        {
            "search_job_id": search_job_id,
            "used_saved_profile": used_saved,
            "total_matching_now": res.total_hits,
            "scanned_count": res.returned_count,
            "coverage_complete": coverage_complete,
            "coverage_warning": coverage_warning,
            "applied_filters": res.applied_filters,
            "warnings": res.warnings,
            "new_count": len(diff["new"]),
            "changed_count": len(diff["changed"]),
            "new": diff["new"],
            "changed": diff["changed"],
            "cache_stats": stats,
        },
        ensure_ascii=False,
        indent=2,
    )


@app.tool()
def interamt_reset_cron_job(search_job_id: str) -> str:
    """Setzt die Liste bisher gesehener Stellen für einen search_job_id zurück (Suchprofil bleibt erhalten)."""
    deleted = cron_cache.reset_job(search_job_id)
    return json.dumps({"search_job_id": search_job_id, "deleted_entries": deleted}, ensure_ascii=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Interamt.de MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse", "streamable-http"],
        default="stdio",
        help="MCP Transportmodus (Standard: stdio)",
    )
    parser.add_argument("--host", default="0.0.0.0", help="Bind-Host für HTTP/SSE")
    parser.add_argument("--port", type=int, default=8089, help="Port für HTTP/SSE")
    args = parser.parse_args()

    global PUBLIC_BASE_URL
    if not PUBLIC_BASE_URL and args.transport in ("sse", "streamable-http"):
        PUBLIC_BASE_URL = f"http://localhost:{args.port}"
        client.public_base_url = PUBLIC_BASE_URL

    logger.info("Starte interamt-mcp (%s) auf %s:%s", args.transport, args.host, args.port)
    if args.transport == "stdio":
        app.run(transport="stdio")
    else:
        allowed_hosts_env = os.environ.get("INTERAMT_ALLOWED_HOSTS", "").strip()
        if allowed_hosts_env:
            ts = TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=[h.strip() for h in allowed_hosts_env.split(",") if h.strip()],
            )
        else:
            ts = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        stateless = os.environ.get("INTERAMT_STATELESS_HTTP", "").strip().lower() in ("1", "true", "yes")
        app.run(
            transport=args.transport,
            host=args.host,
            port=args.port,
            stateless_http=stateless,
            transport_security=ts,
        )


if __name__ == "__main__":
    main()
