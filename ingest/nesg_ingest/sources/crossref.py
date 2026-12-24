from __future__ import annotations

import time
import urllib.parse

from .http import get_json

API = "https://api.crossref.org/works"


class Crossref:

    def __init__(self, cache: dict[str, dict], *, mailto: str = "", offline: bool = False):
        self.cache = cache
        self.mailto = mailto
        self.offline = offline
        self._missing: set[str] = set()

    def get(self, doi: str) -> dict | None:
        if doi in self.cache:
            return self.cache[doi]
        if self.offline or doi in self._missing:
            return None
        url = f"{API}/{urllib.parse.quote(doi, safe='/')}"
        if self.mailto:
            url += f"?mailto={urllib.parse.quote(self.mailto)}"
        try:
            data = get_json(url, missing_ok=True)
        except Exception:
            data = None
        time.sleep(0.1)
        work = (data or {}).get("message")
        if work:
            self.cache[doi] = work
        else:
            self._missing.add(doi)
        return work
