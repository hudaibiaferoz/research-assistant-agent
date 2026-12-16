"""Tools layer: free scholarly APIs, normalised to one paper schema."""
import re
import xml.etree.ElementTree as ET
import requests

UA = {"User-Agent": "research-assistant-agent/0.1 (mailto:you@example.com)"}
TIMEOUT = 25


def _get(url, **params):
    try:
        r = requests.get(url, params=params, headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        return r
    except Exception as e:  # one failing source must not kill the run
        print(f"[source error] {url}: {e}")
        return None


def _paper(source, title, abstract, year, venue, authors, doi, url, citations, ext_id="", pdf_url=""):
    doi = (doi or "").lower().replace("https://doi.org/", "")
    return dict(source=source, title=(title or "").strip(), abstract=(abstract or "").strip(),
                year=year, venue=venue or "", authors=authors or [], doi=doi,
                url=url or "", citations=citations or 0, ext_id=ext_id, pdf_url=pdf_url or "")


def _inv_abstract(inv):
    if not inv:
        return ""
    words = {}
    for w, pos in inv.items():
        for p in pos:
            words[p] = w
    return " ".join(words[k] for k in sorted(words))


def _oa_to_paper(w):
    return _paper("openalex", w.get("title"), _inv_abstract(w.get("abstract_inverted_index")),
                  w.get("publication_year"),
                  ((w.get("primary_location") or {}).get("source") or {}).get("display_name"),
                  [a["author"]["display_name"] for a in w.get("authorships", [])][:8],
                  w.get("doi"), w.get("doi") or w.get("id"), w.get("cited_by_count"), w.get("id", ""),
                  (w.get("open_access") or {}).get("oa_url") or "")


def openalex(query, n=25, year_from=None):
    flt = f"from_publication_date:{year_from}-01-01" if year_from else None
    r = _get("https://api.openalex.org/works", search=query, **{"per-page": n}, filter=flt)
    return [_oa_to_paper(w) for w in (r.json().get("results", []) if r else [])]


def semantic_scholar(query, n=25, year_from=None):
    r = _get("https://api.semanticscholar.org/graph/v1/paper/search", query=query, limit=n,
             fields="title,abstract,year,venue,authors,externalIds,citationCount,url,openAccessPdf",
             year=f"{year_from}-" if year_from else None)
    out = []
    for p in (r.json().get("data", []) if r else []):
        out.append(_paper("semanticscholar", p.get("title"), p.get("abstract"), p.get("year"),
                          p.get("venue"), [a["name"] for a in p.get("authors", [])][:8],
                          (p.get("externalIds") or {}).get("DOI"), p.get("url"),
                          p.get("citationCount"), p.get("paperId", ""), (p.get("openAccessPdf") or {}).get("url") or ""))
    return out


def arxiv(query, n=15, year_from=None):
    r = _get("http://export.arxiv.org/api/query", search_query=f"all:{query}", max_results=n)
    if not r:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in ET.fromstring(r.text).findall("a:entry", ns):
        g = lambda t: (e.findtext(f"a:{t}", default="", namespaces=ns) or "").strip()
        year = int(g("published")[:4]) if g("published") else None
        if year_from and year and year < year_from:
            continue
        out.append(_paper("arxiv", re.sub(r"\s+", " ", g("title")), re.sub(r"\s+", " ", g("summary")),
                          year, "arXiv", [a.findtext("a:name", namespaces=ns) for a in e.findall("a:author", ns)][:8],
                          "", g("id"), 0, g("id"), g("id").replace("/abs/", "/pdf/")))
    return out


def crossref(query, n=15, year_from=None):
    flt = f"from-pub-date:{year_from}" if year_from else None
    r = _get("https://api.crossref.org/works", **{"query": query, "rows": n, "filter": flt})
    out = []
    for w in (r.json()["message"]["items"] if r else []):
        yr = ((w.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        abstract = re.sub(r"<[^>]+>", "", w.get("abstract", ""))
        out.append(_paper("crossref", (w.get("title") or [""])[0], abstract, yr,
                          (w.get("container-title") or [""])[0],
                          [f"{a.get('given', '')} {a.get('family', '')}".strip() for a in w.get("author", [])][:8],
                          w.get("DOI"), w.get("URL"), w.get("is-referenced-by-count"), w.get("DOI", "")))
    return out


def chase_citations(seed_openalex_ids, n=10):
    """Backward (references) and forward (cited-by) citation chasing via OpenAlex."""
    out = []
    for oid in seed_openalex_ids:
        short = oid.split("/")[-1]
        for flt in (f"cited_by:{short}", f"cites:{short}"):
            r = _get("https://api.openalex.org/works", filter=flt, **{"per-page": n, "sort": "cited_by_count:desc"})
            for w in (r.json().get("results", []) if r else []):
                p = _oa_to_paper(w)
                p["source"] = "citation-chase"
                out.append(p)
    return out


def doi_exists(doi: str) -> bool:
    """Used by the citation verifier."""
    if not doi:
        return False
    r = _get(f"https://api.crossref.org/works/{doi}")
    return bool(r and r.status_code == 200)


SOURCES = {"OpenAlex": openalex, "Semantic Scholar": semantic_scholar, "arXiv": arxiv, "CrossRef": crossref}


def norm_title(t):
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())
