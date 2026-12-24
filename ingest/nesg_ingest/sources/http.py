from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

USER_AGENT = "nesg-web-ingest/0.2"


def get_json(url: str, *, headers: dict[str, str] | None = None, retries: int = 3, timeout: int = 30, missing_ok: bool = False) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404 and missing_ok:
                return None
            if attempt == retries - 1:
                raise
        except Exception:
            if attempt == retries - 1:
                raise
        time.sleep(2**attempt)
    raise RuntimeError("unreachable")
