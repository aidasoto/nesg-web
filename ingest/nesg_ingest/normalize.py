from __future__ import annotations

import html
import re
import unicodedata


def strip_orcid(v: str | None) -> str | None:
    return v.rsplit("/", 1)[-1] if v else None


def strip_doi(v: str | None) -> str | None:
    if not v:
        return None
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", v.strip(), flags=re.I).lower()


def strip_openalex(v: str | None) -> str | None:
    return v.rsplit("/", 1)[-1] if v else None


def slugify(text: str, max_words: int = 7) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", text.lower())
    stop = {"a", "an", "the", "of", "for", "and", "in", "on", "to", "with", "de", "la", "el", "y", "en"}
    words = [w for w in words if w not in stop] or words
    return "-".join(words[:max_words])


def title_key(title: str) -> str:
    return slugify(title, max_words=50)


def _abstract(inv: dict | None) -> str | None:
    if not inv:
        return None
    pos = [(i, w) for w, idxs in inv.items() for i in idxs]
    return " ".join(w for _, w in sorted(pos)) or None


def _type(work: dict) -> str:
    t = work.get("type") or "other"
    src_type = ((work.get("primary_location") or {}).get("source") or {}).get("type")
    if t == "article" and src_type == "conference":
        return "conference-paper"
    return {
        "article": "journal-article",
        "review": "journal-article",
        "proceedings-article": "conference-paper",
        "conference-paper": "conference-paper",
        "book-chapter": "book-chapter",
        "book": "book",
        "preprint": "preprint",
        "posted-content": "preprint",
        "dissertation": "thesis",
        "dataset": "dataset",
    }.get(t, "other")


def _grant_ids(work: dict) -> list[str]:
    ids = [g.get("award_id") for g in work.get("grants") or []]
    ids += [a.get("funder_award_id") for a in work.get("awards") or []]
    return [i for i in ids if i]


def from_openalex(work: dict) -> dict:
    loc = work.get("primary_location") or {}
    src = loc.get("source") or {}
    oa = work.get("open_access") or {}
    doi = strip_doi(work.get("doi"))
    links: dict[str, str] = {}
    if doi:
        links["doi"] = f"https://doi.org/{doi}"
    if loc.get("pdf_url"):
        links["pdf"] = loc["pdf_url"]
    if oa.get("oa_url") and oa.get("oa_url") != links.get("pdf"):
        links["oa"] = oa["oa_url"]

    authors, author_ids = [], []
    for a in work.get("authorships") or []:
        au = a.get("author") or {}
        authors.append(
            {
                "name": au.get("display_name") or a.get("raw_author_name") or "?",
                "orcid": strip_orcid(au.get("orcid")),
                "openalex": strip_openalex(au.get("id")),
                "researcherid": None,
                "person": None,
            }
        )
        author_ids.append(strip_openalex(au.get("id")))

    title = work.get("display_name") or work.get("title") or "(untitled)"
    return {
        "title": title,
        "year": work.get("publication_year"),
        "date": work.get("publication_date"),
        "type": _type(work),
        "venue": src.get("display_name"),
        "publisher": src.get("host_organization_name"),
        "abstract": _abstract(work.get("abstract_inverted_index")),
        "authors": authors,
        "doi": doi,
        "openalex": strip_openalex(work.get("id")),
        "lines": [],
        "projects": [],
        "links": links,
        "citations": work.get("cited_by_count") or 0,
        "openAccess": bool(oa.get("is_oa")),
        "_author_ids": author_ids,
        "_grants": _grant_ids(work),
        "_topics": [t.get("display_name", "") for t in (work.get("topics") or [])]
        + [k.get("display_name", "") for k in (work.get("keywords") or [])],
        "_src_type": work.get("type"),
    }


def name_tokens(name: str) -> frozenset[str]:
    text = "".join(c for c in unicodedata.normalize("NFKD", name.lower()) if not unicodedata.combining(c))
    return frozenset(re.findall(r"[^\W\d_]+", text))


def same_name(a: str, b: str) -> bool:
    ta, tb = name_tokens(a), name_tokens(b)
    return len(ta & tb) >= 2 and (ta <= tb or tb <= ta)


_CROSSREF_TYPE = {
    "journal-article": "journal-article",
    "proceedings-article": "conference-paper",
    "book-chapter": "book-chapter",
    "book": "book",
    "monograph": "book",
    "edited-book": "book",
    "posted-content": "preprint",
    "dissertation": "thesis",
    "dataset": "dataset",
}

_ORCID_TYPE = {
    "journal-article": "journal-article",
    "conference-paper": "conference-paper",
    "conference-abstract": "conference-paper",
    "conference-poster": "conference-paper",
    "book-chapter": "book-chapter",
    "book": "book",
    "edited-book": "book",
    "preprint": "preprint",
    "dissertation-thesis": "thesis",
    "dissertation": "thesis",
    "data-set": "dataset",
}


def _first(v) -> str | None:
    return (v[0] if isinstance(v, list) and v else v) or None


def _crossref_date(work: dict) -> tuple[int | None, str | None]:
    for key in ("published", "issued", "published-online", "published-print"):
        parts = ((work.get(key) or {}).get("date-parts") or [[]])[0]
        if parts and parts[0]:
            date = "-".join([str(parts[0]), *(f"{p:02d}" for p in parts[1:3])]) if len(parts) == 3 else None
            return int(parts[0]), date
    return None, None


def from_crossref(work: dict) -> dict:
    doi = strip_doi(work.get("DOI"))
    abstract = work.get("abstract")
    if abstract:
        abstract = html.unescape(re.sub(r"<[^>]+>", " ", abstract))
        abstract = re.sub(r"^\s*abstract\s*[:.]?\s*", "", re.sub(r"\s+", " ", abstract).strip(), flags=re.I) or None
    year, date = _crossref_date(work)
    authors = [
        {
            "name": " ".join(x for x in (a.get("given"), a.get("family")) if x) or a.get("name") or "?",
            "orcid": strip_orcid(a.get("ORCID")),
            "openalex": None,
            "researcherid": None,
            "person": None,
        }
        for a in work.get("author") or []
    ]
    return {
        "title": _first(work.get("title")) or "(untitled)",
        "year": year,
        "date": date,
        "type": _CROSSREF_TYPE.get(work.get("type") or "", "other"),
        "venue": _first(work.get("container-title")),
        "publisher": work.get("publisher"),
        "abstract": abstract,
        "authors": authors,
        "doi": doi,
        "openalex": None,
        "lines": [],
        "projects": [],
        "links": {"doi": f"https://doi.org/{doi}"} if doi else {},
        "citations": work.get("is-referenced-by-count") or 0,
        "openAccess": False,
        "_author_ids": [None] * len(authors),
        "_grants": [],
        "_topics": work.get("subject") or [],
        "_src_type": work.get("type"),
    }


def from_orcid(summary: dict, *, person_id: str, person_name: str, orcid: str) -> dict:
    doi = summary.get("doi")
    y, m, d = summary.get("year"), summary.get("month"), summary.get("day")
    date = f"{y}-{m}-{d}" if y and m and d else None
    return {
        "title": summary["title"],
        "year": y,
        "date": date,
        "type": _ORCID_TYPE.get(summary.get("type") or "", "other"),
        "venue": summary.get("venue"),
        "publisher": None,
        "abstract": None,
        "authors": [{"name": person_name, "orcid": orcid, "openalex": None, "researcherid": None, "person": person_id}],
        "doi": doi,
        "openalex": None,
        "lines": [],
        "projects": [],
        "links": {"doi": f"https://doi.org/{doi}"} if doi else {},
        "citations": 0,
        "openAccess": False,
        "_author_ids": [None],
        "_grants": [],
        "_topics": [],
        "_src_type": summary.get("type"),
    }
