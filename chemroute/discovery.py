"""Bibliographic discovery using the Crossref public API."""

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def search(query, limit=10, email=None):
    if not query.strip() or not 1 <= limit <= 100:
        raise ValueError("supply a query and a limit between 1 and 100")
    params = {"query.bibliographic": query, "rows": limit}
    if email:
        params["mailto"] = email
    request = Request(
        "https://api.crossref.org/works?" + urlencode(params),
        headers={"User-Agent": "ChemRoute/0.1" + (f" (mailto:{email})" if email else "")},
    )
    with urlopen(request, timeout=30) as response:
        items = json.load(response)["message"]["items"]
    results = []
    for item in items:
        dates = item.get("issued", {}).get("date-parts") or [[]]
        year = dates[0][0] if dates[0] else None
        results.append({
            "doi": item.get("DOI"), "url": item.get("URL"),
            "title": next(iter(item.get("title") or []), None),
            "year": year, "type": item.get("type"), "status": "metadata_only",
        })
    return {"schema_version": 1, "query": query, "provider": "crossref", "results": results}
