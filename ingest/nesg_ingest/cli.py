from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

import yaml

from . import merge
from .normalize import from_crossref, from_openalex, from_orcid, strip_doi, title_key
from .roster import load_roster
from .sources import openalex, orcid
from .sources.crossref import Crossref

ROOT = Path(__file__).resolve().parents[2]
INGEST = ROOT / "ingest"
CONTENT = ROOT / "src" / "content"
OUT = ROOT / "data"


def collect_online(roster, cfg: dict) -> list[dict]:
    ror = cfg.get("ror") if cfg.get("filter_by_institution") else None
    raw: list[dict] = []
    for p in roster.people:
        if not p.active:
            continue
        if p.orcid:
            flt = f"author.orcid:{p.orcid}"
        elif p.openalex:
            flt = f"author.id:{p.openalex}"
        else:
            print(f"  ! {p.id}: no ORCID or OpenAlex id, skipped", file=sys.stderr)
            continue
        works = list(openalex.fetch_works(flt, from_date=cfg["from_date"], mailto=cfg.get("mailto", ""), ror=ror))
        print(f"  {p.id}: {len(works)} works")
        raw.extend(works)
    return raw


CACHE_DIR = INGEST / ".cache"


def _load(name: str, default):
    f = CACHE_DIR / name
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else default


def _save(name: str, data) -> None:
    CACHE_DIR.mkdir(exist_ok=True)
    (CACHE_DIR / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def collect_orcid(roster, cfg: dict, raw: list[dict], crossref: Crossref, mailto: str) -> tuple[list[dict], dict[str, list[str]]]:
    have_dois = {strip_doi(w.get("doi")) for w in raw}
    have_titles = {title_key(w.get("display_name") or "") for w in raw}
    from_year = int(cfg["from_date"][:4])
    extra: list[dict] = []
    claims: dict[str, set[str]] = {}
    for p in roster.people:
        if not p.orcid or not p.active:
            continue
        try:
            works = orcid.fetch_works(p.orcid)
        except Exception as e:
            print(f"  ! {p.id}: ORCID unavailable ({e})", file=sys.stderr)
            continue
        new = 0
        for w in works:
            if not w["year"] or w["year"] < from_year:
                continue
            doi = w["doi"]
            if doi:
                claims.setdefault(doi, set()).add(p.id)
                if doi in have_dois:
                    continue
            elif title_key(w["title"]) in have_titles:
                continue
            summary = from_orcid(w, person_id=p.id, person_name=p.name, orcid=p.orcid)
            if doi and (oa := openalex.fetch_by_doi(doi, mailto=mailto)):
                raw.append(oa)
            elif doi and (cw := crossref.get(doi)):
                rec = from_crossref(cw)
                if rec["year"]:
                    extra.append(rec)
            else:
                extra.append(summary)
            have_dois.add(doi)
            have_titles.add(title_key(w["title"]))
            new += 1
        print(f"  {p.id} (ORCID): {len(works)} declared, {new} missing from OpenAlex")
    return extra, {d: sorted(v) for d, v in claims.items()}


def main() -> None:
    ap = argparse.ArgumentParser(description="Build data/publications.json and data/stats.json from OpenAlex, ORCID and Crossref")
    ap.add_argument("--offline", action="store_true", help="reprocess the last download without network access")
    ap.add_argument("--dry-run", action="store_true", help="do not write any file")
    ap.add_argument("--force", action="store_true", help="write even if the result has far fewer publications than the current data")
    args = ap.parse_args()

    cfg = yaml.safe_load((INGEST / "config.yaml").read_text(encoding="utf-8"))
    overrides = yaml.safe_load((INGEST / "overrides.yaml").read_text(encoding="utf-8")) or {}
    roster = load_roster(CONTENT)

    mailto = cfg.get("mailto") or os.environ.get("INGEST_MAILTO", "")
    use_orcid = cfg.get("orcid", True)
    crossref = Crossref(_load("crossref_raw.json", {}), mailto=mailto, offline=args.offline)
    rids: dict[str, str | None] = _load("orcid_ids.json", {})

    print("Downloading…" if not args.offline else "Offline mode (cache)…")
    if args.offline:
        raw = _load("openalex_raw.json", None)
        if raw is None:
            sys.exit("No cache: run `pnpm ingest` with network access first.")
        cached = _load("extra.json", {})
        extra, claims = cached.get("records", []), cached.get("claims", {})
    else:
        raw = collect_online(roster, cfg)
        extra, claims = collect_orcid(roster, cfg, raw, crossref, mailto) if use_orcid else ([], {})
        _save("openalex_raw.json", raw)
        _save("extra.json", {"records": extra, "claims": claims})

    excluded_types = set(cfg.get("exclude_types", []))
    records = [from_openalex(w) for w in raw if w.get("type") not in excluded_types] + extra
    for r in records:
        if r.get("doi") in claims:
            r["_claimed"] = claims[r["doi"]]
    n_raw = len(records)
    records = merge.dedupe(records)
    if cfg.get("crossref", True):
        print(f"Crossref: {merge.enrich_crossref(records, crossref)} publications completed")
    merge.link(records, roster, overrides.get("authors") or {})
    records = merge.apply_overrides(records, overrides)
    merge.assign_scope(records, cfg.get("national_conferences", []))
    records = merge.keep_group_only(records)

    def rid_lookup(o: str) -> str | None:
        if o not in rids and not args.offline:
            try:
                rids[o] = orcid.fetch_researcher_id(o)
            except Exception:
                return None
        return rids.get(o)

    merge.fill_author_ids(records, roster, rid_lookup if use_orcid else (lambda o: None))
    merge.assign_ids(records)
    records = merge.finalize(records)
    st = merge.stats(records)

    print(f"{n_raw} works → {len(records)} publications after deduplication and filtering")
    scopes = Counter(r["scope"] for r in records if r["scope"])
    print(f"  conference papers: {scopes['national']} national, {scopes['international']} international")
    unlinked = [r["id"] for r in records if not r["lines"]]
    if unlinked:
        print(f"  ! {len(unlinked)} without a research line (review keywords or overrides.patch):")
        for i in unlinked[:20]:
            print(f"    - {i}")

    if args.dry_run:
        return
    if not args.offline:
        _save("crossref_raw.json", crossref.cache)
        _save("orcid_ids.json", rids)
    previous = OUT / "publications.json"
    if previous.exists() and not args.force:
        before = len(json.loads(previous.read_text(encoding="utf-8")))
        if before and len(records) < before * cfg.get("min_ratio", 0.8):
            sys.exit(f"ABORTED: {len(records)} publications versus {before} currently (did a source fail?). Use --force if this is intended.")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "publications.json").write_text(json.dumps(records, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (OUT / "stats.json").write_text(json.dumps(st, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"Wrote {OUT.relative_to(ROOT)}/publications.json and stats.json")


if __name__ == "__main__":
    main()
