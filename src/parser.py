"""HTML and Apache Wicket XML-CDATA parsers for Interamt.de."""

import re
import warnings
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning

from .constants import APP_BASE, DETAIL_URL_TEMPLATE
from .models import InteramtContact, InteramtJobDetail, InteramtJobSummary, InteramtLocationSuggestion

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)


@dataclass
class ParsedOptionGroup:
    field_name: str
    value: str
    label: str
    checked: bool = False


@dataclass
class ParsedSelectField:
    field_name: str
    options: list[tuple[str, str]] = field(default_factory=list)  # (value, label)


@dataclass
class ParsedSearchPage:
    action_url: str
    ajax_base_url: str
    submit_field_name: str
    schnellsuche_action_url: Optional[str] = None
    schnellsuche_submit_name: Optional[str] = None
    schnellsuche_kennung_name: str = "stellensucheFilterAttributes.stellenangebotNr"
    schnellsuche_id_name: str = "stellensucheFilterAttributes.stellenangebotId"
    dienstverhaeltnisse_ajax_url: Optional[str] = None
    toggle_erw_suche_ajax_url: Optional[str] = None
    plz_autocomplete_ajax_url: Optional[str] = None
    tarif_ajax_url: Optional[str] = None
    checkboxes: dict[str, list[ParsedOptionGroup]] = field(default_factory=dict)
    radios: dict[str, list[ParsedOptionGroup]] = field(default_factory=dict)
    selects: dict[str, ParsedSelectField] = field(default_factory=dict)
    text_fields: dict[str, str] = field(default_factory=dict)  # short_key -> full field name


@dataclass
class ParsedSortHeader:
    data_field: str
    label: str
    ajax_url: Optional[str]
    direction: str  # "none", "asc", "desc"


@dataclass
class ParsedTrefferliste:
    total_hits: int
    ajax_base_url: str
    load_more_ajax_url: Optional[str]
    sort_headers: dict[str, ParsedSortHeader]
    rows: list[InteramtJobSummary]


def extract_wicket_base_url(html: str) -> str:
    m = re.search(r'Wicket\.Ajax\.baseUrl="([^"]+)"', html)
    return m.group(1) if m else "stellensuche?0"


def extract_wicket_components(xml_text: str) -> dict[str, str]:
    """Return mapping of component_id -> inner CDATA HTML from a Wicket <ajax-response>."""
    components: dict[str, str] = {}
    for cid, cdata in re.findall(
        r'<component id="([^"]+)"[^>]*><!\[CDATA\[(.*?)\]\]></component>',
        xml_text,
        re.S,
    ):
        components[cid] = cdata
    return components


def extract_wicket_redirect(xml_text: str, headers: Optional[dict[str, str]] = None) -> Optional[str]:
    if headers:
        for k, v in headers.items():
            if k.lower() == "ajax-location" and v:
                return v.strip()
    m = re.search(r"<redirect><!\[CDATA\[(.*?)\]\]></redirect>", xml_text, re.S)
    if m:
        return m.group(1).strip()
    return None


def _abs_app_url(relative_or_abs: str) -> str:
    return urljoin(f"{APP_BASE}/", relative_or_abs)


def _extract_fields_from_container(
    container: Tag,
    checkboxes: dict[str, list[ParsedOptionGroup]],
    radios: dict[str, list[ParsedOptionGroup]],
    selects: dict[str, ParsedSelectField],
    text_fields: dict[str, str],
) -> None:
    for inp in container.find_all(["input", "select"]):
        name = inp.get("name")
        if not name:
            continue
        lbl = ""
        if inp.get("id"):
            l_tag = container.find("label", attrs={"for": inp.get("id")})
            if l_tag:
                lbl = " ".join(l_tag.get_text(" ", strip=True).split())

        if inp.name == "select":
            opts: list[tuple[str, str]] = []
            for op in inp.find_all("option"):
                val = str(op.get("value") or "")
                txt = " ".join(op.get_text(" ", strip=True).split())
                if val or txt:
                    opts.append((val, txt))
            selects[name] = ParsedSelectField(field_name=name, options=opts)
            continue

        itype = (inp.get("type") or "text").lower()
        val = str(inp.get("value") or "")
        checked = inp.has_attr("checked")
        if itype == "checkbox":
            checkboxes.setdefault(name, []).append(
                ParsedOptionGroup(field_name=name, value=val, label=lbl or val, checked=checked)
            )
        elif itype == "radio":
            radios.setdefault(name, []).append(
                ParsedOptionGroup(field_name=name, value=val, label=lbl or val, checked=checked)
            )
        elif itype == "text":
            text_fields[name] = val


def parse_search_form(html: str) -> ParsedSearchPage:
    """Parse Interamt /koop/app/stellensuche HTML into structured form fields & AJAX URLs."""
    soup = BeautifulSoup(html, "html.parser")
    ajax_base = extract_wicket_base_url(html)

    # Tab 1: Detailsuche form
    form = soup.find("form", action=re.compile(r"tabOneContentContainer"))
    if not form:
        form = soup.find("form", action=re.compile(r"stellensuche"))
    if not form:
        raise ValueError("Suchformular auf interamt.de/koop/app/stellensuche nicht gefunden.")

    action_url = _abs_app_url(str(form.get("action") or "./stellensuche"))
    submit_inp = form.find("input", attrs={"type": "submit"})
    submit_field_name = (
        str(submit_inp.get("name"))
        if submit_inp and submit_inp.get("name")
        else "navFooter:navFooter_body:submitRow:actions:0:button"
    )

    checkboxes: dict[str, list[ParsedOptionGroup]] = {}
    radios: dict[str, list[ParsedOptionGroup]] = {}
    selects: dict[str, ParsedSelectField] = {}
    text_fields: dict[str, str] = {}
    _extract_fields_from_container(form, checkboxes, radios, selects, text_fields)

    # Tab 2: Schnellsuche form
    s_action = None
    s_submit = None
    s_form = soup.find("form", action=re.compile(r"tabTwoContentContainer"))
    if s_form:
        s_action = _abs_app_url(str(s_form.get("action") or "./stellensuche"))
        s_sub = s_form.find("input", attrs={"type": "submit"})
        s_submit = (
            str(s_sub.get("name"))
            if s_sub and s_sub.get("name")
            else "navFooter:navFooter_body:submitRow:actions:0:button"
        )

    dv_ajax = re.search(r'"u":"(\./stellensuche[^"]*dienstverhaeltnisse[^"]*)"', html)
    toggle_ajax = re.search(r'"u":"(\./stellensuche[^"]*toggleLink-hideShowLink)"', html)
    plz_ajax = re.search(r'"u":"(\./stellensuche[^"]*PLZ)"', html)

    return ParsedSearchPage(
        action_url=action_url,
        ajax_base_url=ajax_base,
        submit_field_name=submit_field_name,
        schnellsuche_action_url=s_action,
        schnellsuche_submit_name=s_submit,
        dienstverhaeltnisse_ajax_url=_abs_app_url(dv_ajax.group(1)) if dv_ajax else None,
        toggle_erw_suche_ajax_url=_abs_app_url(toggle_ajax.group(1)) if toggle_ajax else None,
        plz_autocomplete_ajax_url=_abs_app_url(plz_ajax.group(1)) if plz_ajax else None,
        checkboxes=checkboxes,
        radios=radios,
        selects=selects,
        text_fields=text_fields,
    )


def merge_ajax_fields_into_search_page(page: ParsedSearchPage, xml_text: str) -> None:
    """Update ParsedSearchPage with newly revealed controls from a Wicket AJAX XML response."""
    for _, cdata in extract_wicket_components(xml_text).items():
        soup = BeautifulSoup(cdata, "html.parser")
        new_cb: dict[str, list[ParsedOptionGroup]] = {}
        new_rb: dict[str, list[ParsedOptionGroup]] = {}
        new_sel: dict[str, ParsedSelectField] = {}
        new_txt: dict[str, str] = {}
        _extract_fields_from_container(soup, new_cb, new_rb, new_sel, new_txt)
        page.checkboxes.update(new_cb)
        page.radios.update(new_rb)
        page.selects.update(new_sel)
        page.text_fields.update(new_txt)

    m_tarif = re.search(
        r'"u":"(\./stellensuche[^"]*tarifEbenenRow[^"]*firstDropDownChoice[^"]*)"',
        xml_text,
    )
    if m_tarif:
        page.tarif_ajax_url = _abs_app_url(m_tarif.group(1))


def parse_plz_autocomplete(html_snippet: str) -> list[InteramtLocationSuggestion]:
    soup = BeautifulSoup(html_snippet, "html.parser")
    suggestions: list[InteramtLocationSuggestion] = []
    seen: set[str] = set()
    for li in soup.find_all("li"):
        plz = str(li.get("textvalue") or "").strip()
        label = " ".join(li.get_text(" ", strip=True).split())
        if not plz:
            m = re.match(r"(\d{5})\b", label)
            plz = m.group(1) if m else label
        key = f"{plz}|{label}"
        if label and key not in seen:
            seen.add(key)
            suggestions.append(InteramtLocationSuggestion(plz=plz, label=label))
    return suggestions


def _split_plz_city(text: str) -> tuple[Optional[str], Optional[str]]:
    clean = " ".join(text.split())
    m = re.match(r"^(\d{5})\s+(.+)$", clean)
    if m:
        return m.group(1), m.group(2).strip()
    return None, (clean or None)


def _parse_distance_km(text: str) -> Optional[int]:
    m = re.search(r"(\d+)\s*km", text, re.I)
    return int(m.group(1)) if m else None


def _build_pdf_paths(job_id: str, public_base_url: Optional[str]) -> tuple[str, Optional[str]]:
    route = f"/pdf/{job_id}.pdf"
    if public_base_url:
        return route, f"{public_base_url.rstrip('/')}{route}"
    return route, None


def _parse_table_rows(table: Tag, public_base_url: Optional[str]) -> list[InteramtJobSummary]:
    tbody = table.find("tbody") or table
    rows: list[InteramtJobSummary] = []
    seen_ids: set[str] = set()
    for tr in tbody.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 5:
            continue

        by_field: dict[str, str] = {}
        for td in tds:
            df = str(td.get("data-field") or "").strip()
            if df:
                by_field[df] = " ".join(td.get_text(" ", strip=True).split())

        id_raw = by_field.get("StellenangebotId") or tds[0].get_text(" ", strip=True)
        m_id = re.search(r"\b(\d{4,10})\b", id_raw)
        if not m_id:
            continue
        job_id = m_id.group(1)
        if job_id in seen_ids:
            continue
        seen_ids.add(job_id)

        authority = by_field.get("Behoerde", "")
        title = by_field.get("Stellenbezeichnung", "")
        besoldung = by_field.get("BesoldungGruppeDisplayString") or None
        entgelt = by_field.get("TarifEbeneDisplayString") or None
        loc = by_field.get("PLZOrte", "")
        plz, city = _split_plz_city(loc)
        dist_txt = by_field.get("EntfernungString") or None
        dist_km = _parse_distance_km(dist_txt or "")
        work_mode = by_field.get("Dienstort") or None
        pub_date = by_field.get("Von") or None
        deadline = by_field.get("Bewerbungsfrist") or None

        pdf_route, pdf_url = _build_pdf_paths(job_id, public_base_url)
        rows.append(
            InteramtJobSummary(
                job_id=job_id,
                url=DETAIL_URL_TEMPLATE.format(job_id=job_id),
                pdf_route=pdf_route,
                pdf_url=pdf_url,
                authority=authority,
                title=title,
                besoldung=besoldung,
                entgelt=entgelt,
                location=loc,
                plz=plz,
                city=city,
                distance_km=dist_km,
                distance_text=dist_txt,
                work_mode=work_mode,
                published_date=pub_date,
                deadline=deadline,
            )
        )
    return rows


def parse_sort_headers(soup: BeautifulSoup, source_text: str) -> dict[str, ParsedSortHeader]:
    # Map link id -> ajax url from Wicket.Ajax.ajax(...)
    id_to_url: dict[str, str] = {}
    for u, cid in re.findall(r'"u":"(\./trefferliste[^"]*orderByLink)","c":"([^"]+)"', source_text):
        id_to_url[cid] = _abs_app_url(u)

    headers: dict[str, ParsedSortHeader] = {}
    for th in soup.find_all("th"):
        df = str(th.get("data-field") or "").strip()
        if not df:
            continue
        label = " ".join(th.get_text(" ", strip=True).split())
        a = th.find("a")
        ajax_url = None
        direction = "none"
        if a:
            cid = str(a.get("id") or "")
            if cid and cid in id_to_url:
                ajax_url = id_to_url[cid]
            elif a.get("href") and "orderByLink" in str(a.get("href")):
                ajax_url = _abs_app_url(str(a.get("href")))
            cls_str = " ".join(a.get("class") or [])
            if "orderUp" in cls_str:
                direction = "asc"
            elif "orderDown" in cls_str:
                direction = "desc"
        headers[df] = ParsedSortHeader(
            data_field=df, label=label, ajax_url=ajax_url, direction=direction
        )
    return headers


def parse_trefferliste(
    html: str,
    public_base_url: Optional[str] = None,
) -> ParsedTrefferliste:
    """Parse initial trefferliste HTML page."""
    soup = BeautifulSoup(html, "html.parser")
    ajax_base = extract_wicket_base_url(html)
    if "trefferliste" not in ajax_base:
        ajax_base = "trefferliste?1"

    total_hits = 0
    for tag in soup.find_all(["h1", "caption"]):
        txt = tag.get_text(" ", strip=True)
        m = re.search(r"(\d[\d.]*)\s+Angebote?\s+gefunden", txt)
        if m:
            total_hits = int(m.group(1).replace(".", ""))
            break

    lm_m = re.search(r'"u":"(\./trefferliste[^"]*loadMoreLink)"', html)
    load_more_url = _abs_app_url(lm_m.group(1)) if lm_m else None

    table = soup.find("table")
    rows = _parse_table_rows(table, public_base_url) if table else []
    sort_headers = parse_sort_headers(soup, html)

    return ParsedTrefferliste(
        total_hits=total_hits,
        ajax_base_url=ajax_base,
        load_more_ajax_url=load_more_url,
        sort_headers=sort_headers,
        rows=rows,
    )


def update_trefferliste_from_ajax(
    current: ParsedTrefferliste,
    xml_text: str,
    public_base_url: Optional[str] = None,
) -> ParsedTrefferliste:
    """Apply a Wicket AJAX update (sort click or 'mehr laden' click) onto ParsedTrefferliste."""
    components = extract_wicket_components(xml_text)
    rows = current.rows
    sort_headers = dict(current.sort_headers)

    for _, cdata in components.items():
        csoup = BeautifulSoup(cdata, "html.parser")
        if csoup.find("th"):
            sort_headers.update(parse_sort_headers(csoup, xml_text))
        trs = csoup.find_all("tr")
        if trs and any(len(tr.find_all("td")) >= 5 for tr in trs):
            # In Wicket table body component replacement, cdata contains the updated tbody/table rows
            dummy_wrap = csoup.find("table") or csoup
            parsed_rows = _parse_table_rows(dummy_wrap, public_base_url)
            if parsed_rows:
                rows = parsed_rows

    lm_m = re.search(r'"u":"(\./trefferliste[^"]*loadMoreLink)"', xml_text)
    load_more = _abs_app_url(lm_m.group(1)) if lm_m else current.load_more_ajax_url
    # If footer component was replaced and no longer has loadMore button/link, clear it
    if f'id="id' in xml_text and "mehr laden" not in xml_text and "loadMoreLink" not in xml_text:
        for _, cdata in components.items():
            if "<tfoot" in cdata or 'colspan="10"' in cdata:
                if "loadMoreLink" not in cdata and "mehr laden" not in cdata:
                    load_more = None

    return ParsedTrefferliste(
        total_hits=current.total_hits,
        ajax_base_url=current.ajax_base_url,
        load_more_ajax_url=load_more,
        sort_headers=sort_headers,
        rows=rows,
    )


def _html_to_clean_text(node: Tag) -> str:
    """Convert job description HTML block into clean structured text."""
    lines: list[str] = []
    for child in node.descendants:
        if not isinstance(child, Tag):
            continue
        if child.name in ("h2", "h3", "h4"):
            t = " ".join(child.get_text(" ", strip=True).split())
            if t and t.lower() not in ("stellenbeschreibung",):
                lines.append(f"\n### {t}")
        elif child.name == "li":
            t = " ".join(child.get_text(" ", strip=True).split())
            if t:
                lines.append(f"- {t}")
        elif child.name == "p":
            # Avoid duplicating if p only wraps tags we don't care or contains direct text
            t = " ".join(child.get_text(" ", strip=True).split())
            if t:
                lines.append(t)

    if not lines:
        return "\n".join(
            " ".join(line.split())
            for line in node.get_text("\n", strip=True).splitlines()
            if line.strip()
        )

    # Deduplicate adjacent identical lines while preserving structure
    deduped: list[str] = []
    for ln in lines:
        if not deduped or deduped[-1] != ln:
            deduped.append(ln)
    return "\n".join(deduped).strip()


def parse_job_detail(
    html: str,
    job_id: str,
    public_base_url: Optional[str] = None,
) -> tuple[Optional[InteramtJobDetail], dict[str, Optional[str]]]:
    """
    Parse https://interamt.de/koop/app/stelle?id=<ID>.
    Returns (InteramtJobDetail, action_urls_dict with 'ajax_base', 'apply_url', 'pdf_url').
    """
    soup = BeautifulSoup(html, "html.parser")
    if "Kein Stellenangebot" in html or "Stellenangebot nicht gefunden" in html:
        return None, {}

    raw_meta: dict[str, str] = {}
    org_url: Optional[str] = None

    for dt in soup.find_all("dt"):
        key = " ".join(dt.get_text(" ", strip=True).split())
        dd = dt.find_next_sibling("dd")
        if not key or not dd:
            continue
        val = " ".join(dd.get_text(" ", strip=True).split())
        raw_meta[key] = val
        if key == "Behörde":
            a = dd.find("a", href=True)
            if a and str(a["href"]).startswith("http"):
                org_url = str(a["href"])

    if not raw_meta or not raw_meta.get("Stellenbezeichnung"):
        return None, {}

    # Email & phone links inside content area
    email: Optional[str] = None
    phone: Optional[str] = None
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        if href.lower().startswith("mailto:") and not email:
            email = href.split(":", 1)[1].strip()
        elif href.lower().startswith("tel:") and not phone:
            phone = " ".join(a.get_text(" ", strip=True).split()) or href.split(":", 1)[1].strip()

    # Description section: prefer Interamt's .ia-e-richtext container, or walk up from 'Stellenbeschreibung' heading
    desc_heading: Optional[str] = None
    desc_text = ""
    block = soup.find("div", class_=re.compile(r"\bia-e-richtext\b"))
    if block is None:
        h_desc = soup.find(["h2", "h3"], string=re.compile(r"^\s*Stellenbeschreibung\s*$", re.I))
        if h_desc:
            # On Interamt, <h2> is wrapped in .ia-e-section-title__head -> .ia-e-section-title -> outer container
            cand = h_desc.parent
            while cand is not None and len(" ".join(cand.get_text(" ", strip=True).split())) < 40 and cand.parent is not None:
                cand = cand.parent
            block = cand
    if block is not None:
        h3 = block.find("h3")
        if h3:
            desc_heading = " ".join(h3.get_text(" ", strip=True).split())
        desc_text = _html_to_clean_text(block)
    else:
        main = soup.find("main")
        if main:
            desc_text = _html_to_clean_text(main)

    # Extract Wicket AJAX URLs for 'PDF anzeigen' & 'Bewerben...'
    ajax_base = extract_wicket_base_url(html)
    pdf_ajax_url: Optional[str] = None
    apply_ajax_url: Optional[str] = None
    apply_direct_url: Optional[str] = None

    id_to_ajax: dict[str, str] = {
        cid: _abs_app_url(u)
        for u, cid in re.findall(r'"u":"(\./stelle[^"]*)","c":"([^"]+)"', html)
    }

    for el in soup.find_all(["a", "button"]):
        txt = " ".join(el.get_text(" ", strip=True).split())
        el_id = str(el.get("id") or "")
        href = str(el.get("href") or "")
        if "PDF anzeigen" in txt and el_id in id_to_ajax:
            pdf_ajax_url = id_to_ajax[el_id]
        elif ("Bewerben" in txt or "Bewerbungsseite" in txt):
            if el_id in id_to_ajax:
                apply_ajax_url = id_to_ajax[el_id]
            elif href and href != "#" and not href.startswith("javascript"):
                apply_direct_url = _abs_app_url(href)

    # Positions count
    pos_raw = raw_meta.get("Anzahl Stellen", "")
    pos_int = int(pos_raw) if pos_raw.isdigit() else None

    pdf_route, pdf_url = _build_pdf_paths(job_id, public_base_url)

    detail = InteramtJobDetail(
        job_id=raw_meta.get("INTERAMT Angebots-ID") or str(job_id),
        url=DETAIL_URL_TEMPLATE.format(job_id=job_id),
        kennung=raw_meta.get("Kennung für Bewerbungen"),
        positions_count=pos_int,
        title=raw_meta.get("Stellenbezeichnung") or "",
        authority=raw_meta.get("Behörde") or "",
        street=raw_meta.get("Einsatzort Straße"),
        plz_city=raw_meta.get("Einsatzort PLZ / Ort"),
        work_mode=raw_meta.get("Dienstort"),
        employment_relationship=raw_meta.get("Dienstverhältnis"),
        salary_or_grade=raw_meta.get("Besoldung / Entgelt"),
        working_time_type=raw_meta.get("Teilzeit / Vollzeit"),
        weekly_hours=raw_meta.get("Wochenarbeitszeit"),
        deadline=raw_meta.get("Bewerbungsfrist"),
        published_date=raw_meta.get("Eingestellt am") or raw_meta.get("Veröffentlichungsdatum"),
        description_heading=desc_heading,
        description_text=desc_text,
        contact=InteramtContact(
            name=raw_meta.get("Ansprechpartner"),
            email=email,
            phone=phone,
            organization_url=org_url,
        ),
        pdf_route=pdf_route,
        pdf_url=pdf_url,
        raw_metadata=raw_meta,
    )

    return detail, {
        "ajax_base": ajax_base,
        "pdf_ajax_url": pdf_ajax_url,
        "apply_ajax_url": apply_ajax_url,
        "apply_direct_url": apply_direct_url,
    }
