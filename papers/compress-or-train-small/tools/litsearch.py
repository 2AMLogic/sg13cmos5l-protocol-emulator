#!/usr/bin/env python3
"""Logged literature search behind `../search-log.md`.

Usage:
    litsearch.py --topic TOPIC --service SERVICE [--n N] [--date YYYY-MM-DD]
                 [--out FILE] QUERY [QUERY ...]

Writes one JSON record per query to FILE. Each record carries the date, topic,
service, the query as sent, the hit count the service reported, the hits that
came back, and an `error` field when a request failed, so a refused service
shows in the log instead of vanishing. Hits hold titles, years, venues and
identifiers only. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date

USER_AGENT = "litsearch/1.0 (repeatable literature search log)"
ATOM = {"a": "http://www.w3.org/2005/Atom", "o": "http://a9.com/-/spec/opensearch/1.1/"}
PAUSE_S = {"github": 6.5}


def fetch(url: str, timeout: int = 40) -> str:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json, */*"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text or "")).strip()


def arxiv(query: str, n: int) -> tuple[int, list[dict]]:
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
        {"search_query": query, "max_results": n, "sortBy": "relevance"}
    )
    root = ET.fromstring(fetch(url))
    hits = [
        {
            "title": clean(entry.findtext("a:title", namespaces=ATOM)),
            "year": (entry.findtext("a:published", namespaces=ATOM) or "")[:4],
            "venue": "arXiv",
            "id": clean(entry.findtext("a:id", namespaces=ATOM)).rsplit("/", 1)[-1],
        }
        for entry in root.findall("a:entry", ATOM)
    ]
    return int(root.findtext("o:totalResults", namespaces=ATOM) or 0), hits


def openalex(query: str, n: int) -> tuple[int, list[dict]]:
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(
        {
            "search": query,
            "per-page": n,
            "sort": "relevance_score:desc",
            "select": "id,title,publication_year,primary_location,doi,cited_by_count",
        }
    )
    data = json.loads(fetch(url))
    hits = []
    for work in data.get("results", []):
        location = work.get("primary_location") or {}
        source = (location.get("source") or {}).get("display_name") or ""
        hits.append(
            {
                "title": clean(work.get("title")),
                "year": work.get("publication_year"),
                "venue": source,
                "id": work.get("doi") or work.get("id"),
                "cites": work.get("cited_by_count"),
            }
        )
    return data.get("meta", {}).get("count", 0), hits


def crossref(query: str, n: int) -> tuple[int, list[dict]]:
    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(
        {
            "query.bibliographic": query,
            "rows": n,
            "select": "DOI,title,issued,container-title,is-referenced-by-count",
        }
    )
    message = json.loads(fetch(url)).get("message", {})
    hits = []
    for work in message.get("items", []):
        parts = ((work.get("issued") or {}).get("date-parts") or [[None]])[0]
        hits.append(
            {
                "title": clean((work.get("title") or [""])[0]),
                "year": parts[0],
                "venue": clean((work.get("container-title") or [""])[0]),
                "id": work.get("DOI"),
                "cites": work.get("is-referenced-by-count"),
            }
        )
    return message.get("total-results", 0), hits


def dblp(query: str, n: int) -> tuple[int, list[dict]]:
    url = "https://dblp.org/search/publ/api?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "h": n}
    )
    hits_sent = json.loads(fetch(url)).get("result", {}).get("hits", {})
    hits = []
    for sent in hits_sent.get("hit", []):
        info = sent.get("info", {})
        hits.append(
            {
                "title": clean(info.get("title")),
                "year": info.get("year"),
                "venue": info.get("venue"),
                "id": info.get("doi") or info.get("url"),
            }
        )
    return int(hits_sent.get("@total", 0) or 0), hits


def github(query: str, n: int) -> tuple[int, list[dict]]:
    url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
        {"q": query, "per_page": n, "sort": "stars"}
    )
    data = json.loads(fetch(url))
    hits = [
        {
            "title": clean(f"{repo.get('full_name')} -- {repo.get('description') or ''}"),
            "year": (repo.get("pushed_at") or "")[:4],
            "venue": "GitHub",
            "id": repo.get("html_url"),
            "cites": repo.get("stargazers_count"),
        }
        for repo in data.get("items", [])
    ]
    return data.get("total_count", 0), hits


SERVICES = {
    "arxiv": arxiv,
    "openalex": openalex,
    "crossref": crossref,
    "dblp": dblp,
    "github": github,
}


def run(args: argparse.Namespace, query: str) -> dict:
    record = {
        "date": args.date,
        "topic": args.topic,
        "service": args.service,
        "query": query,
        "n_requested": args.n,
    }
    try:
        total, hits = SERVICES[args.service](query, args.n)
        record["total_reported"] = total
        record["returned"] = len(hits)
        record["hits"] = hits
    except Exception as error:
        record["error"] = f"{type(error).__name__}: {str(error)[:200]}"
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--topic", required=True)
    parser.add_argument("--service", required=True, choices=sorted(SERVICES))
    parser.add_argument("--n", type=int, default=8)
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--out", default="-")
    parser.add_argument("queries", nargs="+")
    args = parser.parse_args(argv)
    lines = []
    for query in args.queries:
        record = run(args, query)
        lines.append(json.dumps(record, ensure_ascii=False))
        print(
            f"[{args.topic}/{args.service}] {query!r} total={record.get('total_reported')} "
            f"returned={record.get('returned')} {record.get('error', '')}"
        )
        time.sleep(PAUSE_S.get(args.service, 3.0))
    text = "\n".join(lines) + "\n"
    if args.out == "-":
        print(text, end="")
    else:
        with open(args.out, "a", encoding="utf-8") as handle:
            handle.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
