"""Async Apache Wicket HTTP client for Interamt.de."""

import asyncio
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlencode, urljoin

import httpx

from .constants import (
    APP_BASE,
    ARBEITSZEIT_ALIASES,
    AUSBILDUNG_ALIASES,
    BESCHAEFTIGUNGSDAUER_ALIASES,
    DIENSTORT_ALIASES,
    DIENSTVERHAELTNIS_ALIASES,
    STELLENSUCHE_URL,
    TREFFERLISTE_URL,
    USER_AGENT,
    resolve_sort_field,
)
from .models import (
    InteramtFilterCatalog,
    InteramtJobDetail,
    InteramtLocationSuggestion,
    InteramtPdfInfo,
    InteramtSearchResult,
    InteramtSelectOption,
)
from .parser import (
    ParsedOptionGroup,
    ParsedSearchPage,
    ParsedSelectField,
    extract_wicket_base_url,
    extract_wicket_redirect,
    merge_ajax_fields_into_search_page,
    parse_job_detail,
    parse_plz_autocomplete,
    parse_search_form,
    parse_trefferliste,
    update_trefferliste_from_ajax,
)

logger = logging.getLogger("interamt-mcp.client")

DEFAULT_CACHE_DIR = os.environ.get("INTERAMT_CACHE_DIR", os.path.expanduser("~/.cache/interamt-mcp"))


class InteramtApiError(Exception):
    def __init__(self, error_type: str, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.error_type = error_type
        self.message = message
        self.status_code = status_code


def _normalize_token(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).lower()


def _match_checkbox_group(
    options: list[ParsedOptionGroup],
    user_values: list[str],
    aliases: dict[str, str],
    param_name: str,
) -> list[ParsedOptionGroup]:
    matched: list[ParsedOptionGroup] = []
    available_labels = [o.label for o in options]
    for raw in user_values:
        token = _normalize_token(raw)
        if not token:
            continue
        aliased = aliases.get(token, raw.strip())
        a_norm = _normalize_token(aliased)

        exact = [o for o in options if _normalize_token(o.label) == a_norm or _normalize_token(o.value) == token]
        if exact:
            for item in exact:
                if item not in matched:
                    matched.append(item)
            continue

        partial = [o for o in options if a_norm in _normalize_token(o.label)]
        if len(partial) == 1:
            if partial[0] not in matched:
                matched.append(partial[0])
            continue

        raise InteramtApiError(
            "validation_error",
            f"Ungültiger Wert '{raw}' für {param_name}. Erlaubt: {', '.join(available_labels)}",
        )
    return matched


def _match_single_option(
    options: list[ParsedOptionGroup],
    user_value: str,
    aliases: dict[str, str],
    param_name: str,
) -> ParsedOptionGroup:
    res = _match_checkbox_group(options, [user_value], aliases, param_name)
    if not res:
        available = [o.label for o in options]
        raise InteramtApiError(
            "validation_error",
            f"Leerer Wert für {param_name}. Erlaubt: {', '.join(available)}",
        )
    return res[0]


def _match_select_value(
    select_field: ParsedSelectField,
    user_value: str,
    param_name: str,
    allow_short_grade: bool = False,
) -> tuple[str, str]:
    """Resolve user value to (option_value, option_label) for an HTML <select>."""
    raw = user_value.strip()
    raw_norm = _normalize_token(raw)
    raw_compact = raw_norm.replace(" ", "")
    valid_opts = [(v, l) for v, l in select_field.options if v]

    # 1. Exact value or label match
    for v, l in valid_opts:
        if v == raw or _normalize_token(l) == raw_norm or _normalize_token(l).replace(" ", "") == raw_compact:
            return v, l

    # 2. If short grade like "E 11" / "E11" / "S 8a" inside prefixed labels ("TVöD-VKA E 11")
    if allow_short_grade:
        suffix_hits = []
        for v, l in valid_opts:
            l_norm = _normalize_token(l)
            l_compact = l_norm.replace(" ", "")
            # Match trailing grade token
            if l_norm.endswith(" " + raw_norm) or l_compact.endswith(raw_compact):
                suffix_hits.append((v, l))
        if len(suffix_hits) == 1:
            return suffix_hits[0]

    # 3. Partial substring match if unique
    sub_hits = [
        (v, l)
        for v, l in valid_opts
        if raw_norm in _normalize_token(l) or raw_compact in _normalize_token(l).replace(" ", "")
    ]
    if len(sub_hits) == 1:
        return sub_hits[0]

    preview = ", ".join(l for _, l in valid_opts[:25])
    suffix = " ..." if len(valid_opts) > 25 else ""
    raise InteramtApiError(
        "validation_error",
        f"Ungültiger Wert '{user_value}' für {param_name}. Erlaubte Optionen: {preview}{suffix}",
    )


class InteramtClient:
    """Thread-safe async client managing isolated Wicket cookie sessions per request."""

    def __init__(
        self,
        cache_dir: str = DEFAULT_CACHE_DIR,
        public_base_url: Optional[str] = None,
    ):
        self.cache_dir = Path(cache_dir)
        self.pdf_dir = self.cache_dir / "pdfs"
        self.pdf_dir.mkdir(parents=True, exist_ok=True)
        self.public_base_url = (public_base_url or "").strip() or None
        self._catalog_lock = asyncio.Lock()
        self._catalog_cache: dict[str, tuple[float, InteramtFilterCatalog]] = {}

    def _make_http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
            },
            follow_redirects=True,
            timeout=25.0,
        )

    @staticmethod
    async def _post_form(
        http: httpx.AsyncClient,
        url: str,
        form_items: list[tuple[str, str]] | dict[str, str],
        headers: Optional[dict[str, str]] = None,
    ) -> httpx.Response:
        body = urlencode(form_items)
        req_headers = {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"}
        if headers:
            req_headers.update(headers)
        return await http.post(url, content=body, headers=req_headers)
    @staticmethod
    def _ajax_headers(base_url: str, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
        hdrs = {
            "Wicket-Ajax": "true",
            "Wicket-Ajax-BaseURL": base_url,
            "X-Requested-With": "XMLHttpRequest",
        }
        if extra:
            hdrs.update(extra)
        return hdrs

    @staticmethod
    def _find_field_name(page: ParsedSearchPage, suffix: str) -> Optional[str]:
        for name in (
            list(page.checkboxes)
            + list(page.radios)
            + list(page.selects)
            + list(page.text_fields)
        ):
            if name.endswith(suffix) or suffix in name:
                return name
        return None

    async def _load_search_page_with_panels(
        self,
        http: httpx.AsyncClient,
        activate_beamte: bool = False,
        activate_tarif: bool = False,
        activate_ausbildung: bool = False,
        tarifsystem_query: Optional[str] = None,
        activate_boolean_search: bool = False,
    ) -> tuple[ParsedSearchPage, Optional[tuple[str, str]]]:
        """Open /stellensuche, reveal requested dynamic Wicket panels, return (page, resolved_tarif_option)."""
        try:
            resp = await http.get(STELLENSUCHE_URL)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise InteramtApiError("upstream_error", f"Fehler beim Laden von {STELLENSUCHE_URL}: {exc}") from exc

        page = parse_search_form(resp.text)

        if activate_boolean_search and page.toggle_erw_suche_ajax_url:
            r_tog = await http.get(
                page.toggle_erw_suche_ajax_url,
                headers=self._ajax_headers(page.ajax_base_url),
            )
            r_tog.raise_for_status()
            merge_ajax_fields_into_search_page(page, r_tog.text)

        dv_field = self._find_field_name(page, "dienstverhaeltnisse:inputCell:checkGroup")
        dv_values: list[str] = []
        if dv_field and dv_field in page.checkboxes:
            dv_opts = page.checkboxes[dv_field]
            if activate_beamte:
                dv_values.append(_match_single_option(dv_opts, "Beamte", DIENSTVERHAELTNIS_ALIASES, "dienstverhaeltnisse").value)
            if activate_tarif:
                dv_values.append(_match_single_option(dv_opts, "Tarifbeschäftigte", DIENSTVERHAELTNIS_ALIASES, "dienstverhaeltnisse").value)
            if activate_ausbildung:
                dv_values.append(_match_single_option(dv_opts, "Ausbildung/Praktikum/Duales Studium", DIENSTVERHAELTNIS_ALIASES, "dienstverhaeltnisse").value)

        if dv_values and page.dienstverhaeltnisse_ajax_url and dv_field:
            form_data = [(dv_field, v) for v in dv_values]
            r_dv = await self._post_form(
                http,
                page.dienstverhaeltnisse_ajax_url,
                form_data,
                headers=self._ajax_headers(page.ajax_base_url),
            )
            r_dv.raise_for_status()
            merge_ajax_fields_into_search_page(page, r_dv.text)

        resolved_tarif: Optional[tuple[str, str]] = None
        if tarifsystem_query:
            tarif_sel_name = self._find_field_name(page, "tarifEbenenRow:inputCell:firstDropDownChoice")
            if not tarif_sel_name or tarif_sel_name not in page.selects:
                raise InteramtApiError("upstream_error", "Tarifsystem-Dropdown auf Interamt nicht gefunden.")
            resolved_tarif = _match_select_value(page.selects[tarif_sel_name], tarifsystem_query, "tarifsystem")
            if page.tarif_ajax_url:
                r_t = await self._post_form(
                    http,
                    page.tarif_ajax_url,
                    {tarif_sel_name: resolved_tarif[0]},
                    headers=self._ajax_headers(page.ajax_base_url),
                )
                r_t.raise_for_status()
                merge_ajax_fields_into_search_page(page, r_t.text)

        return page, resolved_tarif

    async def resolve_location(self, query: str) -> list[InteramtLocationSuggestion]:
        q = query.strip()
        if not q:
            raise InteramtApiError("validation_error", "Suchbegriff 'query' für PLZ/Ort darf nicht leer sein.")
        async with self._make_http() as http:
            resp = await http.get(STELLENSUCHE_URL)
            resp.raise_for_status()
            page = parse_search_form(resp.text)
            if not page.plz_autocomplete_ajax_url:
                raise InteramtApiError("upstream_error", "PLZ-Autocomplete-Endpoint nicht gefunden.")
            sep = "&" if "?" in page.plz_autocomplete_ajax_url else "?"
            url = f"{page.plz_autocomplete_ajax_url}{sep}q={quote(q)}"
            r_auto = await http.get(url, headers=self._ajax_headers(page.ajax_base_url))
            r_auto.raise_for_status()
            return parse_plz_autocomplete(r_auto.text)

    async def list_filter_options(
        self,
        tarifsystem: Optional[str] = None,
        force_refresh: bool = False,
    ) -> InteramtFilterCatalog:
        cache_key = (tarifsystem or "").strip().lower()
        now_ts = datetime.now(timezone.utc).timestamp()
        async with self._catalog_lock:
            if not force_refresh and cache_key in self._catalog_cache:
                ts, cached = self._catalog_cache[cache_key]
                if now_ts - ts < 6 * 3600:
                    return cached

        async with self._make_http() as http:
            page, resolved_tarif = await self._load_search_page_with_panels(
                http,
                activate_beamte=True,
                activate_tarif=True,
                activate_ausbildung=True,
                tarifsystem_query=tarifsystem,
                activate_boolean_search=False,
            )

        def _labels(suffix: str) -> list[str]:
            fn = self._find_field_name(page, suffix)
            if not fn:
                return []
            grp = page.checkboxes.get(fn) or page.radios.get(fn) or []
            return [o.label for o in grp]

        def _opts(suffix: str) -> list[InteramtSelectOption]:
            fn = self._find_field_name(page, suffix)
            if not fn or fn not in page.selects:
                return []
            return [InteramtSelectOption(value=v, label=l) for v, l in page.selects[fn].options if v]

        from .constants import CANONICAL_SORT_FIELDS

        catalog = InteramtFilterCatalog(
            fetched_at=datetime.now(timezone.utc).isoformat(),
            dienstverhaeltnisse=_labels("dienstverhaeltnisse:inputCell:checkGroup"),
            bereiche=_labels("fachrichtungCluster:inputCell:checkGroup"),
            beschaeftigungsdauer=_labels("beschaeftigungDauer:inputCell:radioGroup"),
            dienstort=_labels("dienstort:inputCell:checkGroup"),
            arbeitszeit=_labels("teilzeit:inputCell:radioGroup"),
            ausbildungsarten=_labels("ausbildungen:inputCell:checkGroup"),
            sort_options=CANONICAL_SORT_FIELDS,
            beamten_laufbahnen=_opts("laufbahnGruppe:inputCell:dropdown"),
            besoldungsgruppen=_opts("besoldungGruppeRow:inputCell:firstDropDownChoice"),
            tarifsysteme=_opts("tarifEbenenRow:inputCell:firstDropDownChoice"),
            qualifikationen=_opts("qualifikationRow:inputCell:firstDropDownChoice"),
            selected_tarifsystem=resolved_tarif[1] if resolved_tarif else None,
            entgeltgruppen_for_selected_tarif=_opts("tarifEbenenRow:inputCell:secondDropDownChoice"),
        )
        async with self._catalog_lock:
            self._catalog_cache[cache_key] = (now_ts, catalog)
        return catalog

    async def search(
        self,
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
    ) -> InteramtSearchResult:
        if max_results < 1 or max_results > 100:
            raise InteramtApiError("validation_error", f"Ungültiges max_results={max_results} (erlaubt: 1..100).")
        if umkreis_km is not None and (umkreis_km < 0 or umkreis_km > 1000):
            raise InteramtApiError("validation_error", f"Ungültiges umkreis_km={umkreis_km} (erlaubt: 0..1000).")

        target_data_field = resolve_sort_field(sort_by)
        if sort_order is not None:
            so = sort_order.strip().lower()
            if so not in ("asc", "desc"):
                raise InteramtApiError("validation_error", f"Ungültiges sort_order='{sort_order}' (erlaubt: 'asc', 'desc').")
            want_order = so
        else:
            want_order = "asc" if target_data_field in ("EntfernungString", "Bewerbungsfrist") else "desc"

        if (entgelt_von or entgelt_bis) and not tarifsystem:
            # Auto-detect if user prefixed like "TV-L E 11" -> "TV-L", else require tarifsystem
            sample = (entgelt_von or entgelt_bis or "").strip()
            m_prefix = re.match(r"^(TV[^\s]+|BAT[^\s]+|AVR[^\s]+|KAT|KAVO)\s+", sample, re.I)
            if m_prefix:
                tarifsystem = m_prefix.group(1)
            else:
                raise InteramtApiError(
                    "validation_error",
                    "Bei entgelt_von/entgelt_bis bitte 'tarifsystem' angeben (z. B. 'TVöD-VKA', 'TV-L', 'TVöD-Bund', 'Bruttoentgelt'). "
                    "Alle Systeme liefert interamt_list_filter_options.",
                )

        use_boolean = any(bool(v and v.strip()) for v in (any_words, all_words, exclude_words, exact_phrase))
        use_beamte = bool(beamten_laufbahn or besoldung_von or besoldung_bis)
        use_tarif = bool(tarifsystem or entgelt_von or entgelt_bis)
        use_ausbildung = bool(ausbildungsarten or qualifikation_von or qualifikation_bis)

        warnings: list[str] = []
        applied_filters: dict[str, Any] = {}

        async with self._make_http() as http:
            # Fast-path Schnellsuche if kennung or stellenangebot_id given without detail filters
            if (kennung and kennung.strip()) or (stellenangebot_id and stellenangebot_id.strip()):
                resp = await http.get(STELLENSUCHE_URL)
                resp.raise_for_status()
                page = parse_search_form(resp.text)
                if not page.schnellsuche_action_url:
                    raise InteramtApiError("upstream_error", "Schnellsuche-Formular auf interamt.de nicht gefunden.")
                q_payload: list[tuple[str, str]] = [
                    (page.schnellsuche_submit_name or "navFooter:navFooter_body:submitRow:actions:0:button", "1"),
                ]
                if kennung and kennung.strip():
                    q_payload.append((page.schnellsuche_kennung_name, kennung.strip()))
                    applied_filters["kennung"] = kennung.strip()
                if stellenangebot_id and stellenangebot_id.strip():
                    q_payload.append((page.schnellsuche_id_name, stellenangebot_id.strip()))
                    applied_filters["stellenangebot_id"] = stellenangebot_id.strip()
                r_sub = await self._post_form(http, page.schnellsuche_action_url, q_payload)
                r_sub.raise_for_status()
                treffer_html = r_sub.text
            else:
                # If plz_oder_ort is a city name (non-digits), resolve first PLZ via autocomplete if needed
                plz_val: Optional[str] = None
                if plz_oder_ort and plz_oder_ort.strip():
                    raw_plz = plz_oder_ort.strip()
                    if re.match(r"^\d{5}$", raw_plz):
                        plz_val = raw_plz
                    else:
                        try:
                            sugs = await self.resolve_location(raw_plz)
                            if sugs:
                                plz_val = sugs[0].plz
                                if len(sugs) > 1:
                                    warnings.append(
                                        f"Ort '{raw_plz}' auf PLZ '{plz_val}' ({sugs[0].label}) aufgelöst; "
                                        f"für anderen Stadtteil ggf. exakte PLZ aus interamt_resolve_location angeben."
                                    )
                            else:
                                plz_val = raw_plz
                        except Exception:
                            plz_val = raw_plz
                    applied_filters["plz"] = plz_val

                page, resolved_tarif = await self._load_search_page_with_panels(
                    http,
                    activate_beamte=use_beamte,
                    activate_tarif=use_tarif,
                    activate_ausbildung=use_ausbildung,
                    tarifsystem_query=tarifsystem,
                    activate_boolean_search=use_boolean,
                )

                payload: list[tuple[str, str]] = [(page.submit_field_name, "1")]

                # 1. Dienstverhältnisse (union of explicit + implied dynamic sections)
                dv_field = self._find_field_name(page, "dienstverhaeltnisse:inputCell:checkGroup")
                selected_dvs: list[ParsedOptionGroup] = []
                if dienstverhaeltnisse:
                    selected_dvs.extend(
                        _match_checkbox_group(
                            page.checkboxes.get(dv_field or "", []),
                            dienstverhaeltnisse,
                            DIENSTVERHAELTNIS_ALIASES,
                            "dienstverhaeltnisse",
                        )
                    )
                implied = []
                if use_beamte:
                    implied.append("Beamte")
                if use_tarif:
                    implied.append("Tarifbeschäftigte")
                if use_ausbildung:
                    implied.append("Ausbildung/Praktikum/Duales Studium")
                if implied and dv_field:
                    for imp in _match_checkbox_group(page.checkboxes[dv_field], implied, DIENSTVERHAELTNIS_ALIASES, "dienstverhaeltnisse"):
                        if imp not in selected_dvs:
                            selected_dvs.append(imp)
                if dv_field and selected_dvs:
                    for o in selected_dvs:
                        payload.append((dv_field, o.value))
                    applied_filters["dienstverhaeltnisse"] = [o.label for o in selected_dvs]

                # 2. Bereiche / Fachrichtungen
                if bereiche:
                    ber_field = self._find_field_name(page, "fachrichtungCluster:inputCell:checkGroup")
                    if ber_field:
                        matched_ber = _match_checkbox_group(page.checkboxes[ber_field], bereiche, {}, "bereiche")
                        for o in matched_ber:
                            payload.append((ber_field, o.value))
                        applied_filters["bereiche"] = [o.label for o in matched_ber]

                # 3. Beschäftigungsdauer (always send radio default 'offen' or selected)
                bd_field = self._find_field_name(page, "beschaeftigungDauer:inputCell:radioGroup")
                if bd_field and bd_field in page.radios:
                    target_bd = beschaeftigungsdauer or "offen"
                    bd_opt = _match_single_option(page.radios[bd_field], target_bd, BESCHAEFTIGUNGSDAUER_ALIASES, "beschaeftigungsdauer")
                    payload.append((bd_field, bd_opt.value))
                    if beschaeftigungsdauer:
                        applied_filters["beschaeftigungsdauer"] = bd_opt.label

                # 4. Dienstort (Home Office / Hybrid / Vor Ort)
                if dienstort:
                    do_field = self._find_field_name(page, "dienstort:inputCell:checkGroup")
                    if do_field:
                        matched_do = _match_checkbox_group(page.checkboxes[do_field], dienstort, DIENSTORT_ALIASES, "dienstort")
                        for o in matched_do:
                            payload.append((do_field, o.value))
                        applied_filters["dienstort"] = [o.label for o in matched_do]

                # 5. Arbeitszeit (Teilzeit / Vollzeit / offen)
                az_field = self._find_field_name(page, "teilzeit:inputCell:radioGroup")
                if az_field and az_field in page.radios:
                    target_az = arbeitszeit or "offen"
                    az_opt = _match_single_option(page.radios[az_field], target_az, ARBEITSZEIT_ALIASES, "arbeitszeit")
                    payload.append((az_field, az_opt.value))
                    if arbeitszeit:
                        applied_filters["arbeitszeit"] = az_opt.label

                # 6. PLZ & Umkreis
                plz_field = self._find_field_name(page, "plzDistance:PLZ")
                dist_field = self._find_field_name(page, "maxEntfernung")
                if plz_val and plz_field:
                    payload.append((plz_field, plz_val))
                if dist_field:
                    dist_val = str(umkreis_km if umkreis_km is not None else 50)
                    payload.append((dist_field, dist_val))
                    if umkreis_km is not None:
                        applied_filters["umkreis_km"] = umkreis_km

                # 7. Textsuche / erweiterte boolesche Textsuche
                if suchtext and suchtext.strip():
                    txt_field = self._find_field_name(page, "suchText")
                    if txt_field:
                        payload.append((txt_field, suchtext.strip()))
                        applied_filters["suchtext"] = suchtext.strip()
                for param_key, suffix in [
                    ("any_words", "disjunction:inputCell:textField"),
                    ("all_words", "conjunction:inputCell:textField"),
                    ("exclude_words", "negation:inputCell:textField"),
                    ("exact_phrase", "group:inputCell:textField"),
                ]:
                    val = locals()[param_key]
                    if val and val.strip():
                        fn = self._find_field_name(page, suffix)
                        if fn:
                            payload.append((fn, val.strip()))
                            applied_filters[param_key] = val.strip()

                # 8. Parameter Beamte
                if beamten_laufbahn:
                    fn = self._find_field_name(page, "laufbahnGruppe:inputCell:dropdown")
                    if fn and fn in page.selects:
                        v, l = _match_select_value(page.selects[fn], beamten_laufbahn, "beamten_laufbahn")
                        payload.append((fn, v))
                        applied_filters["beamten_laufbahn"] = l
                if besoldung_von:
                    fn = self._find_field_name(page, "besoldungGruppeRow:inputCell:firstDropDownChoice")
                    if fn and fn in page.selects:
                        v, l = _match_select_value(page.selects[fn], besoldung_von, "besoldung_von")
                        payload.append((fn, v))
                        applied_filters["besoldung_von"] = l
                if besoldung_bis:
                    fn = self._find_field_name(page, "besoldungGruppeRow:inputCell:secondDropDownChoice")
                    if fn and fn in page.selects:
                        v, l = _match_select_value(page.selects[fn], besoldung_bis, "besoldung_bis")
                        payload.append((fn, v))
                        applied_filters["besoldung_bis"] = l

                # 9. Parameter Tarifbeschäftigte
                if resolved_tarif:
                    t_fn = self._find_field_name(page, "tarifEbenenRow:inputCell:firstDropDownChoice")
                    if t_fn:
                        payload.append((t_fn, resolved_tarif[0]))
                        applied_filters["tarifsystem"] = resolved_tarif[1]
                if entgelt_von:
                    fn = self._find_field_name(page, "tarifEbenenRow:inputCell:secondDropDownChoice")
                    if fn and fn in page.selects:
                        v, l = _match_select_value(page.selects[fn], entgelt_von, "entgelt_von", allow_short_grade=True)
                        payload.append((fn, v))
                        applied_filters["entgelt_von"] = l
                if entgelt_bis:
                    fn = self._find_field_name(page, "tarifEbenenRow:inputCell:thirdDropDownChoice")
                    if fn and fn in page.selects:
                        v, l = _match_select_value(page.selects[fn], entgelt_bis, "entgelt_bis", allow_short_grade=True)
                        payload.append((fn, v))
                        applied_filters["entgelt_bis"] = l

                # 10. Parameter Ausbildung
                if ausbildungsarten:
                    fn = self._find_field_name(page, "ausbildungen:inputCell:checkGroup")
                    if fn and fn in page.checkboxes:
                        matched_ab = _match_checkbox_group(page.checkboxes[fn], ausbildungsarten, AUSBILDUNG_ALIASES, "ausbildungsarten")
                        for o in matched_ab:
                            payload.append((fn, o.value))
                        applied_filters["ausbildungsarten"] = [o.label for o in matched_ab]
                if qualifikation_von:
                    fn = self._find_field_name(page, "qualifikationRow:inputCell:firstDropDownChoice")
                    if fn and fn in page.selects:
                        v, l = _match_select_value(page.selects[fn], qualifikation_von, "qualifikation_von")
                        payload.append((fn, v))
                        applied_filters["qualifikation_von"] = l
                if qualifikation_bis:
                    fn = self._find_field_name(page, "qualifikationRow:inputCell:secondDropDownChoice")
                    if fn and fn in page.selects:
                        v, l = _match_select_value(page.selects[fn], qualifikation_bis, "qualifikation_bis")
                        payload.append((fn, v))
                        applied_filters["qualifikation_bis"] = l

                r_sub = await self._post_form(http, page.action_url, payload)
                r_sub.raise_for_status()
                treffer_html = r_sub.text

            parsed = parse_trefferliste(treffer_html, public_base_url=self.public_base_url)

            # Apply server-side column sorting if >1 hits and requested order != current order
            if parsed.total_hits > 1 and target_data_field in parsed.sort_headers:
                for _ in range(2):
                    hdr = parsed.sort_headers.get(target_data_field)
                    if not hdr or not hdr.ajax_url or hdr.direction == want_order:
                        break
                    r_sort = await http.get(
                        hdr.ajax_url,
                        headers=self._ajax_headers(parsed.ajax_base_url),
                    )
                    r_sort.raise_for_status()
                    parsed = update_trefferliste_from_ajax(
                        parsed, r_sort.text, public_base_url=self.public_base_url
                    )

            # Paginate via Wicket 'mehr laden' (+10 per call) until max_results or end
            safety_loops = 0
            while (
                len(parsed.rows) < max_results
                and len(parsed.rows) < parsed.total_hits
                and parsed.load_more_ajax_url
                and safety_loops < 12
            ):
                safety_loops += 1
                prev_len = len(parsed.rows)
                r_more = await http.get(
                    parsed.load_more_ajax_url,
                    headers=self._ajax_headers(parsed.ajax_base_url),
                )
                r_more.raise_for_status()
                parsed = update_trefferliste_from_ajax(
                    parsed, r_more.text, public_base_url=self.public_base_url
                )
                if len(parsed.rows) <= prev_len:
                    break

            sliced = parsed.rows[:max_results]
            actual_hdr = parsed.sort_headers.get(target_data_field)
            actual_dir = actual_hdr.direction if actual_hdr and actual_hdr.direction != "none" else want_order

            return InteramtSearchResult(
                total_hits=parsed.total_hits,
                returned_count=len(sliced),
                sort_by=sort_by,
                sort_order=actual_dir,
                applied_filters=applied_filters,
                warnings=warnings,
                results=sliced,
            )

    async def get_detail(
        self,
        job_id: str,
        resolve_apply_url: bool = True,
        cache_pdf: bool = False,
    ) -> InteramtJobDetail:
        jid = str(job_id).strip()
        if not jid.isdigit():
            raise InteramtApiError("invalid_job_id", f"Ungültige job_id '{job_id}' (erwartet numerische Interamt-ID).")

        async with self._make_http() as http:
            url = f"{APP_BASE}/stelle?id={jid}"
            try:
                resp = await http.get(url)
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                raise InteramtApiError("upstream_error", f"Fehler beim Abruf von {url}: {exc}") from exc

            detail, actions = parse_job_detail(
                resp.text, job_id=jid, public_base_url=self.public_base_url
            )
            if not detail:
                raise InteramtApiError("not_found", f"Stellenangebot {jid} nicht gefunden.", 404)

            ajax_base = actions.get("ajax_base") or f"stelle?0&id={jid}"

            # Optionally resolve final Bewerbungslink via Wicket AJAX / redirect
            if resolve_apply_url:
                if actions.get("apply_ajax_url"):
                    try:
                        r_app = await http.get(
                            str(actions["apply_ajax_url"]),
                            headers=self._ajax_headers(ajax_base),
                            follow_redirects=False,
                        )
                        loc = extract_wicket_redirect(r_app.text, dict(r_app.headers))
                        if loc:
                            detail.apply_url = loc
                            detail.apply_mode = (
                                "interamt_portal" if "interamt.de" in loc.lower() else "external_url"
                            )
                    except Exception as exc:
                        logger.debug("Konnte Bewerbungs-AJAX für %s nicht auflösen: %s", jid, exc)
                elif actions.get("apply_direct_url"):
                    try:
                        r_dir = await http.get(str(actions["apply_direct_url"]), follow_redirects=False)
                        loc = r_dir.headers.get("location") or str(r_dir.url)
                        if loc:
                            abs_loc = urljoin(f"{APP_BASE}/", loc)
                            detail.apply_url = abs_loc
                            detail.apply_mode = (
                                "interamt_portal" if "interamt.de" in abs_loc.lower() else "external_url"
                            )
                    except Exception as exc:
                        logger.debug("Konnte Bewerbungs-Link für %s nicht auflösen: %s", jid, exc)
                else:
                    detail.apply_mode = "none"
            else:
                detail.apply_mode = "unrequested"

            if cache_pdf:
                detail.pdf_cached = await self._download_pdf_with_client(
                    http, jid, ajax_base, actions.get("pdf_ajax_url")
                )

            return detail

    async def _download_pdf_with_client(
        self,
        http: httpx.AsyncClient,
        job_id: str,
        ajax_base: str,
        pdf_ajax_url: Optional[str],
    ) -> InteramtPdfInfo:
        filename = f"{job_id}.pdf"
        target = self.pdf_dir / filename
        if target.is_file() and target.stat().st_size > 100:
            pdf_route = f"/pdf/{filename}"
            return InteramtPdfInfo(
                job_id=job_id,
                filename=filename,
                pdf_route=pdf_route,
                pdf_url=f"{self.public_base_url.rstrip('/')}{pdf_route}" if self.public_base_url else None,
                local_path=str(target),
                size_bytes=target.stat().st_size,
            )

        if not pdf_ajax_url:
            raise InteramtApiError("pdf_unavailable", f"Kein PDF-Download-Link für Stelle {job_id} gefunden.")

        r_ajax = await http.get(pdf_ajax_url, headers=self._ajax_headers(ajax_base))
        r_ajax.raise_for_status()
        m_loc = re.search(r"window\.location\.href='([^']+)'", r_ajax.text)
        if not m_loc:
            raise InteramtApiError("pdf_unavailable", f"Interamt lieferte keinen PDF-Pfad für Stelle {job_id}.")

        res_url = urljoin(f"{APP_BASE}/", m_loc.group(1))
        r_pdf = await http.get(res_url)
        r_pdf.raise_for_status()
        content = r_pdf.content
        if not content.startswith(b"%PDF"):
            raise InteramtApiError("pdf_unavailable", f"Antwort für Stelle {job_id} ist kein gültiges PDF.")

        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(content)
        tmp.replace(target)

        pdf_route = f"/pdf/{filename}"
        return InteramtPdfInfo(
            job_id=job_id,
            filename=filename,
            pdf_route=pdf_route,
            pdf_url=f"{self.public_base_url.rstrip('/')}{pdf_route}" if self.public_base_url else None,
            local_path=str(target),
            size_bytes=len(content),
        )

    async def ensure_pdf(self, job_id: str) -> InteramtPdfInfo:
        jid = str(job_id).strip()
        if not jid.isdigit():
            raise InteramtApiError("invalid_job_id", f"Ungültige job_id '{job_id}' (erwartet numerische Interamt-ID).")

        filename = f"{jid}.pdf"
        target = self.pdf_dir / filename
        if target.is_file() and target.stat().st_size > 100:
            pdf_route = f"/pdf/{filename}"
            return InteramtPdfInfo(
                job_id=jid,
                filename=filename,
                pdf_route=pdf_route,
                pdf_url=f"{self.public_base_url.rstrip('/')}{pdf_route}" if self.public_base_url else None,
                local_path=str(target),
                size_bytes=target.stat().st_size,
            )

        async with self._make_http() as http:
            url = f"{APP_BASE}/stelle?id={jid}"
            resp = await http.get(url)
            resp.raise_for_status()
            detail, actions = parse_job_detail(resp.text, job_id=jid, public_base_url=self.public_base_url)
            if not detail:
                raise InteramtApiError("not_found", f"Stellenangebot {jid} nicht gefunden.", 404)
            ajax_base = actions.get("ajax_base") or f"stelle?0&id={jid}"
            return await self._download_pdf_with_client(
                http, jid, ajax_base, actions.get("pdf_ajax_url")
            )
