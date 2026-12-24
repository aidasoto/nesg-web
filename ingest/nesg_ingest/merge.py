from __future__ import annotations

import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timezone

from .normalize import from_crossref, same_name, slugify, strip_doi, title_key
from .roster import Roster

TYPE_RANK = {"journal-article": 0, "conference-paper": 1, "book-chapter": 2, "book": 2, "thesis": 3, "dataset": 4, "other": 5, "preprint": 6}


def _richness(r: dict) -> int:
    return sum(bool(r.get(k)) for k in ("abstract", "venue", "doi", "date")) + len(r.get("links", {}))


def dedupe(records: list[dict]) -> list[dict]:
    by_doi: dict[str, dict] = {}
    no_doi: list[dict] = []
    for r in records:
        if r.get("doi"):
            prev = by_doi.get(r["doi"])
            best = r if prev is None or _richness(r) > _richness(prev) else prev
            if prev is not None:
                best["_claimed"] = sorted({*r.get("_claimed", []), *prev.get("_claimed", [])})
            by_doi[r["doi"]] = best
        else:
            no_doi.append(r)

    groups: dict[str, list[dict]] = {}
    for r in [*by_doi.values(), *no_doi]:
        groups.setdefault(title_key(r["title"]), []).append(r)

    out = []
    for group in groups.values():
        group.sort(key=lambda r: (TYPE_RANK.get(r["type"], 9), -_richness(r)))
        keep, *rest = group
        for other in rest:
            keep["_claimed"] = sorted({*keep.get("_claimed", []), *other.get("_claimed", [])})
            if keep["year"] and other["year"] and abs(keep["year"] - other["year"]) > 1:
                out.append(other)
                continue
            for k, v in other.get("links", {}).items():
                keep["links"].setdefault("oa" if k == "doi" else k, v)
            keep["citations"] = max(keep["citations"], other["citations"])
            keep["openAccess"] = keep["openAccess"] or other["openAccess"]
        out.append(keep)
    return out


def link(records: list[dict], roster: Roster, author_map: dict[str, str]) -> None:
    by_orcid = {p.orcid: p.id for p in roster.people if p.orcid}
    by_oa = {p.openalex: p.id for p in roster.people if p.openalex}
    by_oa.update(author_map)
    by_id = {p.id: p for p in roster.people}
    grant_to_project = {_norm_grant(g): pr for pr in roster.projects for g in pr.grant_ids}

    for r in records:
        ids = r.get("_author_ids") or [None] * len(r["authors"])
        for a, oa_id in zip(r["authors"], ids):
            a["person"] = a.get("person") or by_orcid.get(a.get("orcid")) or by_oa.get(oa_id) or by_oa.get(a.get("openalex"))
            if not a["person"]:
                a["person"] = next((p.id for p in roster.people if same_name(a["name"], p.name)), None)

        for pid in r.get("_claimed", []):
            if any(a.get("person") == pid for a in r["authors"]):
                continue
            name = by_id[pid].name
            cand = [a for a in r["authors"] if not a.get("person") and same_name(a["name"], name)]
            if cand:
                cand[0]["person"] = pid
            else:
                print(f"  ! {r.get('doi') or r['title'][:50]}: claimed in ORCID by {pid} but no author matches (use overrides.authors)", file=sys.stderr)

        projects = set(r.get("projects", []))
        for g in r.get("_grants", []):
            pr = grant_to_project.get(_norm_grant(g))
            if pr:
                projects.add(pr.id)
        r["projects"] = sorted(projects)

        lines = set(r.get("lines", []))
        proj_by_id = {p.id: p for p in roster.projects}
        for pid in r["projects"]:
            lines.update(proj_by_id[pid].lines)
        haystack = " ".join([r["title"], r.get("abstract") or "", *r.get("_topics", [])]).lower()
        for line in roster.lines:
            if any(kw.lower() in haystack for kw in line.keywords):
                lines.add(line.id)
        r["lines"] = sorted(lines)


def _norm_grant(g: str) -> str:
    return re.sub(r"[^a-z0-9]", "", g.lower())


def _matches(r: dict, key: str) -> bool:
    key = str(key)
    return key.lower() == (r.get("openalex") or "").lower() or strip_doi(key) == r.get("doi") or title_key(key) == title_key(r["title"])


def apply_overrides(records: list[dict], ov: dict) -> list[dict]:
    excluded = [str(k) for k in ov.get("exclude") or []]
    records = [r for r in records if not any(_matches(r, k) for k in excluded)]
    for key, patch in (ov.get("patch") or {}).items():
        for r in records:
            if _matches(r, key):
                patch = dict(patch)
                r["links"].update(patch.pop("links", {}))
                r.update(patch)
    for m in ov.get("manual") or []:
        rec = {"date": None, "venue": None, "publisher": None, "abstract": None, "doi": None, "openalex": None,
               "lines": [], "projects": [], "links": {}, "citations": 0, "openAccess": False, **m}
        rec["authors"] = [{"orcid": None, "openalex": None, "researcherid": None, "person": None, **a} for a in rec.get("authors", [])]
        records.append(rec)
    return records


def enrich_crossref(records: list[dict], crossref) -> int:
    n = 0
    for r in records:
        if not r.get("doi") or all(r.get(k) for k in ("venue", "publisher", "abstract", "date")):
            continue
        work = crossref.get(r["doi"])
        if not work:
            continue
        c = from_crossref(work)
        changed = False
        for k in ("venue", "publisher", "abstract", "date"):
            if not r.get(k) and c.get(k):
                r[k] = c[k]
                changed = True
        if r["type"] == "other" and c["type"] != "other":
            r["type"], changed = c["type"], True
        n += changed
    return n


def fill_author_ids(records: list[dict], roster: Roster, rid_lookup: Callable[[str], str | None]) -> None:
    by_id = {p.id: p for p in roster.people}
    by_orcid: dict[str, str | None] = {}
    for r in records:
        for a in r["authors"]:
            p = by_id.get(a.get("person"))
            if p:
                a["orcid"] = a.get("orcid") or p.orcid
                a["openalex"] = a.get("openalex") or p.openalex
                a["researcherid"] = a.get("researcherid") or p.researcherid
            if a.get("orcid") and not a.get("researcherid"):
                if a["orcid"] not in by_orcid:
                    by_orcid[a["orcid"]] = rid_lookup(a["orcid"])
                a["researcherid"] = by_orcid[a["orcid"]]


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def assign_scope(records: list[dict], national_patterns: list[str]) -> None:
    patterns = [_plain(p) for p in national_patterns]
    for r in records:
        if r["type"] != "conference-paper":
            r["scope"] = None
        elif not r.get("scope"):
            venue = _plain(r.get("venue") or "")
            r["scope"] = "national" if any(re.search(rf"\b{re.escape(p)}\b", venue) for p in patterns) else "international"


def keep_group_only(records: list[dict]) -> list[dict]:
    return [r for r in records if any(a.get("person") for a in r["authors"])]


def assign_ids(records: list[dict]) -> None:
    records.sort(key=lambda r: (r.get("doi") or r.get("openalex") or r["title"]))
    seen: Counter[str] = Counter()
    for r in records:
        base = r.pop("slug", None) or f"{r['year']}-{slugify(r['title'])}"
        seen[base] += 1
        r["id"] = base if seen[base] == 1 else f"{base}-{seen[base]}"


def finalize(records: list[dict]) -> list[dict]:
    for r in records:
        for k in [k for k in r if k.startswith("_")]:
            del r[k]
    records.sort(key=lambda r: (r.get("date") or f"{r['year']}-00-00", r["id"]), reverse=True)
    return records


def stats(records: list[dict]) -> dict:
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total": len(records),
        "citations": sum(r["citations"] for r in records),
        "openAccess": sum(r["openAccess"] for r in records),
        "byYear": dict(sorted(Counter(r["year"] for r in records).items())),
        "byType": dict(Counter(r["type"] for r in records).most_common()),
        "byLine": dict(Counter(l for r in records for l in r["lines"]).most_common()),
        "byPerson": dict(Counter(a["person"] for r in records for a in r["authors"] if a["person"]).most_common()),
    }
