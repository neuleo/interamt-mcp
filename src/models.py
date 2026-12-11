"""Pydantic data models for the Interamt MCP Server."""

from typing import Any, Optional
from pydantic import BaseModel, Field


class InteramtJobSummary(BaseModel):
    job_id: str
    url: str
    pdf_route: str
    pdf_url: Optional[str] = None
    authority: str = ""
    title: str = ""
    besoldung: Optional[str] = None
    entgelt: Optional[str] = None
    location: str = ""
    plz: Optional[str] = None
    city: Optional[str] = None
    distance_km: Optional[int] = None
    distance_text: Optional[str] = None
    work_mode: Optional[str] = None  # Home Office, Hybrid, Vor Ort
    published_date: Optional[str] = None  # Eingestellt (DD.MM.YYYY)
    deadline: Optional[str] = None  # Frist (DD.MM.YYYY or baldmöglichst)


class InteramtContact(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    organization_url: Optional[str] = None


class InteramtPdfInfo(BaseModel):
    job_id: str
    filename: str
    pdf_route: str
    pdf_url: Optional[str] = None
    local_path: str
    size_bytes: int
    content_type: str = "application/pdf"


class InteramtJobDetail(BaseModel):
    job_id: str
    url: str
    kennung: Optional[str] = None
    positions_count: Optional[int] = None
    title: str = ""
    authority: str = ""
    street: Optional[str] = None
    plz_city: Optional[str] = None
    work_mode: Optional[str] = None
    employment_relationship: Optional[str] = None  # Beamte / Arbeitnehmer / ...
    salary_or_grade: Optional[str] = None
    working_time_type: Optional[str] = None  # Vollzeit / Teilzeit
    weekly_hours: Optional[str] = None
    deadline: Optional[str] = None
    published_date: Optional[str] = None
    description_heading: Optional[str] = None
    description_text: str = ""
    apply_url: Optional[str] = None
    apply_mode: str = "unknown"  # external_url, interamt_portal, none, unrequested
    contact: InteramtContact = Field(default_factory=InteramtContact)
    pdf_route: str = ""
    pdf_url: Optional[str] = None
    pdf_cached: Optional[InteramtPdfInfo] = None
    raw_metadata: dict[str, str] = Field(default_factory=dict)


class InteramtLocationSuggestion(BaseModel):
    plz: str
    label: str


class InteramtSelectOption(BaseModel):
    value: str
    label: str


class InteramtFilterCatalog(BaseModel):
    fetched_at: str
    dienstverhaeltnisse: list[str]
    bereiche: list[str]
    beschaeftigungsdauer: list[str]
    dienstort: list[str]
    arbeitszeit: list[str]
    ausbildungsarten: list[str]
    sort_options: list[str]
    beamten_laufbahnen: list[InteramtSelectOption] = Field(default_factory=list)
    besoldungsgruppen: list[InteramtSelectOption] = Field(default_factory=list)
    tarifsysteme: list[InteramtSelectOption] = Field(default_factory=list)
    qualifikationen: list[InteramtSelectOption] = Field(default_factory=list)
    selected_tarifsystem: Optional[str] = None
    entgeltgruppen_for_selected_tarif: list[InteramtSelectOption] = Field(default_factory=list)


class InteramtSearchResult(BaseModel):
    total_hits: int
    returned_count: int
    sort_by: str
    sort_order: str
    applied_filters: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    results: list[InteramtJobSummary] = Field(default_factory=list)
