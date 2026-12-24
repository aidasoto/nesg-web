from __future__ import annotations

import re
import time

from ..normalize import strip_doi
from .http import get_json

API = "https://pub.orcid.org/v3.0"
HEADERS = {"Accept": "application/json"}


def _v(node: dict | None) -> str | None:
    return (node or {}).get("value")


def _dois(external_ids: dict | None) -> list[str]:
    out = []
    for e in (external_ids or {}).get("external-id", []):
        if (e.get("external-id-type") or "").lower() == "doi" and e.get("external-id-value"):
            out.append(strip_doi(e["external-id-value"]))
    return [d for d in out if d]


def fetch_works(orcid: str) -> list[dict]:
    data = get_json(f"{API}/{orcid}/works", headers=HEADERS) or {}
    out = []
    for g in data.get("group", []):
        summaries = g.get("work-summary") or []
        if not summaries:
            continue
        s = summaries[0]
        dois = _dois(g.get("external-ids")) or [d for ws in summaries for d in _dois(ws.get("external-ids"))]
        pd = s.get("publication-date") or {}
        year = _v(pd.get("year"))
        out.append(
            {
                "doi": dois[0] if dois else None,
                "title": _v((s.get("title") or {}).get("title")),
                "year": int(year) if year and year.isdigit() else None,
                "month": _v(pd.get("month")),
                "day": _v(pd.get("day")),
                "type": (s.get("type") or "").lower(),
                "venue": _v(s.get("journal-title")),
                "url": _v(s.get("url")),
            }
        )
    time.sleep(0.1)
    return [w for w in out if w["title"]]


def fetch_researcher_id(orcid: str) -> str | None:
    data = get_json(f"{API}/{orcid}/external-identifiers", headers=HEADERS, missing_ok=True) or {}
    time.sleep(0.1)
    for e in data.get("external-identifier", []):
        kind = re.sub(r"[^a-z]", "", (e.get("external-id-type") or "").lower())
        if kind == "researcherid" and e.get("external-id-value"):
            return e["external-id-value"].strip()
    return None
