"""Constants, endpoints, and parameter alias mappings for Interamt.de."""

BASE_URL = "https://interamt.de"
APP_BASE = f"{BASE_URL}/koop/app"
STELLENSUCHE_URL = f"{APP_BASE}/stellensuche"
TREFFERLISTE_URL = f"{APP_BASE}/trefferliste"
DETAIL_URL_TEMPLATE = f"{APP_BASE}/stelle?id={{job_id}}"

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Maps normalized sort keys -> Interamt <th data-field="...">
SORT_FIELD_MAP: dict[str, str] = {
    "id": "StellenangebotId",
    "stellenangebot_id": "StellenangebotId",
    "behoerde": "Behoerde",
    "authority": "Behoerde",
    "abteilung": "Behoerde",
    "bezeichnung": "Stellenbezeichnung",
    "titel": "Stellenbezeichnung",
    "title": "Stellenbezeichnung",
    "besoldung": "BesoldungGruppeDisplayString",
    "entgelt": "TarifEbeneDisplayString",
    "gehalt": "TarifEbeneDisplayString",
    "plz_ort": "PLZOrte",
    "ort": "PLZOrte",
    "plz": "PLZOrte",
    "entfernung": "EntfernungString",
    "distance": "EntfernungString",
    "dienstort": "Dienstort",
    "arbeitsort": "Dienstort",
    "eingestellt": "Von",
    "datum": "Von",
    "newest": "Von",
    "date": "Von",
    "frist": "Bewerbungsfrist",
    "bewerbungsfrist": "Bewerbungsfrist",
    "deadline": "Bewerbungsfrist",
}

CANONICAL_SORT_FIELDS: list[str] = [
    "eingestellt",
    "frist",
    "entfernung",
    "bezeichnung",
    "behoerde",
    "besoldung",
    "entgelt",
    "plz_ort",
    "dienstort",
    "id",
]

# Friendly German/English aliases -> exact Interamt label (case-insensitive matching is also applied)
DIENSTVERHAELTNIS_ALIASES: dict[str, str] = {
    "beamte": "Beamte",
    "beamter": "Beamte",
    "verbeamtung": "Beamte",
    "tarif": "Tarifbeschäftigte",
    "tarifbeschaeftigte": "Tarifbeschäftigte",
    "tarifbeschäftigte": "Tarifbeschäftigte",
    "arbeitnehmer": "Tarifbeschäftigte",
    "angestellte": "Tarifbeschäftigte",
    "ruhestand": "Ruhestand",
    "pension": "Ruhestand",
    "ausbildung": "Ausbildung/Praktikum/Duales Studium",
    "praktikum": "Ausbildung/Praktikum/Duales Studium",
    "duales studium": "Ausbildung/Praktikum/Duales Studium",
    "duales_studium": "Ausbildung/Praktikum/Duales Studium",
}

DIENSTORT_ALIASES: dict[str, str] = {
    "home office": "Home Office",
    "homeoffice": "Home Office",
    "home_office": "Home Office",
    "remote": "Home Office",
    "hybrid": "Hybrid",
    "vor ort": "Vor Ort",
    "vor_ort": "Vor Ort",
    "praesenz": "Vor Ort",
    "präsenz": "Vor Ort",
}

BESCHAEFTIGUNGSDAUER_ALIASES: dict[str, str] = {
    "unbefristet": "unbefristet",
    "befristet": "befristet",
    "befristet, option unbefristet": "befristet, Option unbefristet",
    "befristet_option_unbefristet": "befristet, Option unbefristet",
    "option_unbefristet": "befristet, Option unbefristet",
    "offen": "offen",
    "alle": "offen",
}

ARBEITSZEIT_ALIASES: dict[str, str] = {
    "teilzeit": "Teilzeit",
    "vollzeit": "Vollzeit",
    "offen": "offen",
    "alle": "offen",
}

AUSBILDUNG_ALIASES: dict[str, str] = {
    "ausbildung": "Ausbildung",
    "beamtenanwaerter": "Beamtenanwärter*in",
    "beamtenanwärter": "Beamtenanwärter*in",
    "beamtenanwärter*in": "Beamtenanwärter*in",
    "duales studium": "Duales Studium",
    "duales_studium": "Duales Studium",
    "praktikum": "Praktikum",
}


def resolve_sort_field(value: str) -> str:
    key = value.strip().lower().replace("-", "_")
    if key not in SORT_FIELD_MAP:
        raise ValueError(
            f"Ungültiges sort_by '{value}'. Erlaubt: {', '.join(CANONICAL_SORT_FIELDS)}"
        )
    return SORT_FIELD_MAP[key]
