"""Unit tests for Interamt MCP Server parsers, constants, and cron cache."""

from pathlib import Path

import pytest

from src.constants import resolve_sort_field
from src.cron_cache import InteramtCronCache
from src.models import InteramtJobSummary
from src.parser import (
    extract_wicket_components,
    extract_wicket_redirect,
    merge_ajax_fields_into_search_page,
    parse_job_detail,
    parse_plz_autocomplete,
    parse_search_form,
    parse_trefferliste,
    update_trefferliste_from_ajax,
)


def test_sort_field_resolution():
    assert resolve_sort_field("eingestellt") == "Von"
    assert resolve_sort_field("frist") == "Bewerbungsfrist"
    assert resolve_sort_field("entfernung") == "EntfernungString"
    assert resolve_sort_field("besoldung") == "BesoldungGruppeDisplayString"
    assert resolve_sort_field("entgelt") == "TarifEbeneDisplayString"
    with pytest.raises(ValueError):
        resolve_sort_field("ungueltig_xyz")


def test_search_form_and_ajax_merging():
    html = """
    <html><body>
    <script>Wicket.Ajax.baseUrl="stellensuche?0";</script>
    <script>
      Wicket.Ajax.ajax({"u":"./stellensuche?0-1.0-tabOneContentContainer-oneContent-1-item-form-stellensucheFilterAttributes.dienstverhaeltnisse-inputCell-checkGroup","c":"id1"});
      Wicket.Ajax.ajax({"u":"./stellensuche?0-1.0-tabOneContentContainer-oneContent-1-item-form-toggleLink-hideShowLink","c":"id1d"});
      Wicket.AutoComplete({"u":"./stellensuche?0-1.0-tabOneContentContainer-oneContent-1-item-form-stellensucheFilterAttributes.plzDistance-PLZ","c":"id9"});
    </script>
    <form action="./stellensuche?0-1.-tabOneContentContainer-oneContent-1-item-form">
      <input type="submit" name="navFooter:navFooter_body:submitRow:actions:0:button" />
      <input type="checkbox" id="dv0" name="stellensucheFilterAttributes.dienstverhaeltnisse:inputCell:checkGroup" value="check0" />
      <label for="dv0">Beamte</label>
      <input type="checkbox" id="dv1" name="stellensucheFilterAttributes.dienstverhaeltnisse:inputCell:checkGroup" value="check1" />
      <label for="dv1">Tarifbeschäftigte</label>
      <input type="radio" id="bd0" name="beschaeftigungDauerContainer:stellensucheFilterAttributes.beschaeftigungDauer:inputCell:radioGroup" value="radio26" />
      <label for="bd0">unbefristet</label>
      <input type="text" name="stellensucheFilterAttributes.plzDistance:PLZ" value="" />
      <input type="text" name="stellensucheFilterAttributes.suchtextContainer:stellensucheFilterAttributes.suchText" value="" />
    </form>
    </body></html>
    """
    page = parse_search_form(html)
    assert page.dienstverhaeltnisse_ajax_url is not None
    assert page.toggle_erw_suche_ajax_url is not None
    assert page.plz_autocomplete_ajax_url is not None
    assert len(page.checkboxes["stellensucheFilterAttributes.dienstverhaeltnisse:inputCell:checkGroup"]) == 2

    ajax_xml = """<?xml version="1.0" encoding="UTF-8"?><ajax-response>
      <component id="id28"><![CDATA[
        <div id="id28">
          <select name="arbeitnehmerContainer:stellensucheFilterAttributes.tarifEbenenRow:inputCell:firstDropDownChoice">
            <option value="153">TVöD-VKA</option>
            <option value="126">TV-L</option>
          </select>
          <select name="arbeitnehmerContainer:stellensucheFilterAttributes.tarifEbenenRow:inputCell:secondDropDownChoice">
            <option value=""></option>
            <option value="2199">TVöD-VKA E 11</option>
          </select>
        </div>
      ]]></component>
      <evaluate><![CDATA[Wicket.Ajax.ajax({"u":"./stellensuche?0-1.0-tabOneContentContainer-oneContent-1-item-form-arbeitnehmerContainer-stellensucheFilterAttributes.tarifEbenenRow-inputCell-firstDropDownChoice"});]]></evaluate>
    </ajax-response>"""
    merge_ajax_fields_into_search_page(page, ajax_xml)
    assert page.tarif_ajax_url is not None
    assert "arbeitnehmerContainer:stellensucheFilterAttributes.tarifEbenenRow:inputCell:firstDropDownChoice" in page.selects


def test_trefferliste_and_ajax_update():
    html = """
    <html><body>
    <script>Wicket.Ajax.baseUrl="trefferliste?2";</script>
    <script>
      Wicket.Ajax.ajax({"u":"./trefferliste?2-1.0-tabTwoContentContainer-twoContent-1-item-table-topToolbars-toolbars-2-row-headers-9-header-orderByLink","c":"hdr9"});
      Wicket.Ajax.ajax({"u":"./trefferliste?2-1.0-tabTwoContentContainer-twoContent-1-item-table-bottomToolbars-toolbars-1-container-loadMoreLink","c":"load1"});
    </script>
    <h1>Stellenübersicht: 25 Angebote gefunden</h1>
    <table>
      <thead>
        <tr>
          <th data-field="Von"><a id="hdr9" class="ia-e-table__orderbylink orderNone" href="#">Eingestellt</a></th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td data-field="StellenangebotId">1517914 Stellenausschreibung öffnen</td>
          <td data-field="Behoerde">Stadt Gummersbach</td>
          <td data-field="Stellenbezeichnung">Koordinator Digitale Innovation</td>
          <td data-field="BesoldungGruppeDisplayString">A12</td>
          <td data-field="TarifEbeneDisplayString">TVöD-VKA E 11</td>
          <td data-field="PLZOrte">51643 Gummersbach</td>
          <td data-field="EntfernungString">2 km</td>
          <td data-field="Dienstort">Hybrid</td>
          <td data-field="Von">07.12.2026</td>
          <td data-field="Bewerbungsfrist">03.01.2027</td>
        </tr>
      </tbody>
    </table>
    </body></html>
    """
    parsed = parse_trefferliste(html, public_base_url="http://localhost:8089")
    assert parsed.total_hits == 25
    assert len(parsed.rows) == 1
    r = parsed.rows[0]
    assert r.job_id == "1517914"
    assert r.plz == "51643" and r.city == "Gummersbach"
    assert r.distance_km == 2
    assert r.pdf_url == "http://localhost:8089/pdf/1517914.pdf"
    assert r.url == "https://interamt.de/koop/app/stelle?id=1517914"

    # Singular heading + 8-column table (e.g. Ausbildung filter hides Besoldung & Entgelt)
    html_8col = """
    <html><body>
    <h1>Stellenübersicht: 1 Angebot gefunden</h1>
    <table><tbody><tr>
      <td data-field="StellenangebotId">1517107</td>
      <td data-field="Behoerde">Hansestadt Wipperfürth</td>
      <td data-field="Stellenbezeichnung">Duales Studium</td>
      <td data-field="PLZOrte">51688 Wipperfürth</td>
      <td data-field="EntfernungString">16 km</td>
      <td data-field="Dienstort">Vor Ort</td>
      <td data-field="Von">30.11.2026</td>
      <td data-field="Bewerbungsfrist">21.12.2026</td>
    </tr></tbody></table></body></html>
    """
    parsed_8 = parse_trefferliste(html_8col)
    assert parsed_8.total_hits == 1 and len(parsed_8.rows) == 1 and parsed_8.rows[0].city == "Wipperfürth"

    ajax_more = """<?xml version="1.0" encoding="UTF-8"?><ajax-response>
      <component id="tbody1"><![CDATA[
        <tbody>
          <tr>
            <td data-field="StellenangebotId">1517914 Stellenausschreibung öffnen</td><td data-field="Behoerde">Stadt Gummersbach</td><td data-field="Stellenbezeichnung">Job 1</td><td data-field="BesoldungGruppeDisplayString">A12</td><td data-field="TarifEbeneDisplayString">TVöD-VKA E 11</td><td data-field="PLZOrte">51643 Gummersbach</td><td data-field="EntfernungString">2 km</td><td data-field="Dienstort">Hybrid</td><td data-field="Von">07.12.2026</td><td data-field="Bewerbungsfrist">03.01.2027</td>
          </tr>
          <tr>
            <td data-field="StellenangebotId">1520022 Stellenausschreibung öffnen</td><td data-field="Behoerde">Stadt Wiehl</td><td data-field="Stellenbezeichnung">Job 2</td><td data-field="BesoldungGruppeDisplayString"></td><td data-field="TarifEbeneDisplayString">TVöD-VKA E 11</td><td data-field="PLZOrte">51674 Wiehl</td><td data-field="EntfernungString">9 km</td><td data-field="Dienstort">Vor Ort</td><td data-field="Von">08.12.2026</td><td data-field="Bewerbungsfrist">24.01.2027</td>
          </tr>
        </tbody>
      ]]></component>
    </ajax-response>"""
    updated = update_trefferliste_from_ajax(parsed, ajax_more, public_base_url="http://localhost:8089")
    assert len(updated.rows) == 2
    assert updated.rows[1].job_id == "1520022"


def test_detail_and_plz_autocomplete():
    plz = parse_plz_autocomplete('<ul><li textvalue="51643">51643 - Gummersbach </li></ul>')
    assert len(plz) == 1 and plz[0].plz == "51643"

    det_html = """
    <html><body>
    <script>Wicket.Ajax.baseUrl="stelle?0&id=1517914";</script>
    <script>
      Wicket.Ajax.ajax({"u":"./stelle?0-1.0-pdf","c":"btn_pdf"});
      Wicket.Ajax.ajax({"u":"./stelle?0-1.0-apply","c":"btn_apply"});
    </script>
    <dl>
      <dt>INTERAMT Angebots-ID</dt><dd>1517914</dd>
      <dt>Kennung für Bewerbungen</dt><dd>IT-2026</dd>
      <dt>Anzahl Stellen</dt><dd>1</dd>
      <dt>Stellenbezeichnung</dt><dd>IT-Koordinator</dd>
      <dt>Behörde</dt><dd><a href="https://www.gummersbach.de">Stadt Gummersbach</a></dd>
      <dt>Besoldung / Entgelt</dt><dd>TVöD-VKA E 11</dd>
      <dt>Bewerbungsfrist</dt><dd>03.01.2027</dd>
    </dl>
    <div class="ia-h-space--top-l">
      <div class="ia-e-section-title"><div class="ia-e-section-title__head"><h2>Stellenbeschreibung</h2></div></div>
      <div class="ia-e-richtext ia-h-space--top-l">
        <h3>Wir suchen dich</h3>
        <p>Spannende Aufgaben.</p>
        <ul><li>Projektsteuerung</li></ul>
      </div>
    </div>
    <a id="btn_pdf" href="#">PDF anzeigen</a>
    <button id="btn_apply">Bewerben über Behördenseite</button>
    <a href="mailTo:jobs@gummersbach.de">jobs@gummersbach.de</a>
    <a href="tel:+492261871411">+49 2261 87 1411</a>
    </body></html>
    """
    det, actions = parse_job_detail(det_html, "1517914", public_base_url="http://localhost:8089")
    assert det is not None
    assert det.authority == "Stadt Gummersbach"
    assert det.contact.email == "jobs@gummersbach.de"
    assert det.contact.organization_url == "https://www.gummersbach.de"
    assert det.pdf_url == "http://localhost:8089/pdf/1517914.pdf"
    assert "Spannende Aufgaben" in det.description_text
    assert actions["pdf_ajax_url"] is not None and actions["apply_ajax_url"] is not None
    assert extract_wicket_redirect("", {"Ajax-Location": "https://karriere.example/apply"}) == "https://karriere.example/apply"
    assert extract_wicket_components('<ajax-response><component id="x"><![CDATA[<b>ok</b>]]></component></ajax-response>')["x"] == "<b>ok</b>"
    assert parse_job_detail("<html><body><h1>Stellenangebot</h1></body></html>", "999999999")[0] is None


def test_cron_cache_saved_jobs_and_diff(tmp_path: Path):
    cache = InteramtCronCache(db_path=str(tmp_path / "cron.db"))
    cache.save_search_job("it_oberberg", {"plz_oder_ort": "51643", "umkreis_km": 30, "suchtext": "IT"}, description="IT Test")
    listed = cache.list_search_jobs()
    assert len(listed) == 1 and listed[0]["search_job_id"] == "it_oberberg"

    j1 = InteramtJobSummary(
        job_id="1520022",
        url="https://interamt.de/koop/app/stelle?id=1520022",
        pdf_route="/pdf/1520022.pdf",
        authority="Stadt Wiehl",
        title="IT-Admin",
        entgelt="TVöD-VKA E 11",
        deadline="24.01.2027",
    )
    d1 = cache.diff_and_update("it_oberberg", [j1], auto_mark=False)
    assert len(d1["new"]) == 1 and cache.get_job_stats("it_oberberg")["tracked_jobs"] == 0

    d2 = cache.diff_and_update("it_oberberg", [j1], auto_mark=True)
    assert len(d2["new"]) == 1 and cache.get_job_stats("it_oberberg")["tracked_jobs"] == 1

    d3 = cache.diff_and_update("it_oberberg", [j1], auto_mark=True)
    assert len(d3["new"]) == 0 and len(d3["changed"]) == 0

    j1_changed = j1.model_copy(update={"deadline": "15.02.2027"})
    d4 = cache.diff_and_update("it_oberberg", [j1_changed], auto_mark=True)
    assert len(d4["changed"]) == 1 and d4["changed"][0]["changes"]["deadline"]["new"] == "15.02.2027"

    del_res = cache.delete_search_job("it_oberberg", reset_seen=True)
    assert del_res["deleted_search_jobs"] == 1 and del_res["deleted_seen_entries"] == 1
