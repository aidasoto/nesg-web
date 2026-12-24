from __future__ import annotations

import time
import urllib.parse
from collections.abc import Iterator

from .http import get_json

API = "https://api.openalex.org/works"


def _get(url: str) -> dict:
    return get_json(url) or {}


def fetch_works(author_filter: str, *, from_date: str, mailto: str = "", ror: str | None = None) -> Iterator[dict]:
    filters = [author_filter, f"from_publication_date:{from_date}"]
    if ror:
        filters.append(f"institutions.ror:{ror}")
    cursor = "*"
    while cursor:
        params = {"filter": ",".join(filters), "per-page": "200", "cursor": cursor}
        if mailto:
            params["mailto"] = mailto
        data = _get(f"{API}?{urllib.parse.urlencode(params)}")
        yield from data.get("results", [])
        cursor = data.get("meta", {}).get("next_cursor")
        time.sleep(0.1)


def fetch_by_doi(doi: str, *, mailto: str = "") -> dict | None:
    url = f"{API}/https://doi.org/{urllib.parse.quote(doi)}"
    if mailto:
        url += f"?mailto={urllib.parse.quote(mailto)}"
    try:
        return _get(url)
    except Exception:
        return None
