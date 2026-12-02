import asyncio
import csv
import hashlib
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

DB_PATH = Path("offshore_ib_leads.db")
CSV_OUTPUT = Path("new_ib_leads.csv")
WATCHLIST_PATH = Path("ib_watchlist.json")

MAX_CONCURRENT_REQUESTS = 10

ROLE_KEYWORDS = [
    "equity research", "research analyst", "research associate", "investment banking",
    "ib analyst", "ib associate", "m&a", "mergers", "acquisitions", "valuation",
    "financial modeling", "financial modelling", "dcf", "lbo", "409a", "asc 805",
    "fairness opinion", "buy-side", "buyside", "sell-side", "sellside",
    "private equity", "venture capital", "credit analyst", "credit research",
    "fixed income", "portfolio analyst", "investment analyst", "cfa", "deal advisory",
    "transaction advisory", "due diligence", "quality of earnings", "qoe",
    "fp&a", "financial planning", "corporate development", "corp dev",
    "fund accounting", "fund accountant", "restructuring", "turnaround",
    "capital markets", "investor relations", "esg analyst", "credit underwriting",
    "financial analyst", "finance expert"
]

CAPITAL_MARKETS_AND_JURISDICTION_SIGNALS = [
    "cfa", "dcf", "lbo", "409a", "asc 805", "asc 350", "ifrs 3", "fairness opinion",
    "purchase price allocation", "ppa", "pitchbook", "cim", "information memorandum",
    "trading comps", "transaction comps", "precedent transactions", "earnings model",
    "initiation report", "coverage universe", "bloomberg", "capital iq", "cap iq",
    "factset", "morningstar", "private equity", "venture capital",
    "investment bank", "boutique bank", "valuation firm", "research firm",
    "hedge fund", "asset management", "credit fund", "family office",
    "corporate development", "quality of earnings", "qoe", "fp&a", "three-statement",
    "3-statement", "unit economics", "fund accounting", "nav", "irr", "moic",
    "sec", "10-k", "10-q", "s-1", "us gaap", "wall street", "nyse", "nasdaq", "usd",
    "fca", "lse", "aim", "uk gaap", "city of london", "gbp",
    "asx", "asic", "aud",
    "mas", "sgx", "sgd",
    "difc", "adgm", "aed"
]

INDIA_ELIGIBLE_SIGNALS = [
    "india", "worldwide", "anywhere", "global", "apac", "asia",
    "remote - any", "work from anywhere", "ist", "offshore",
    "bengaluru", "bangalore", "gurugram", "gurgaon", "mumbai",
    "hyderabad", "pune", "chennai", "noida"
]

REMOTE_WORK_SIGNALS = [
    "remote", "work from home", "wfh", "telecommute", "virtual", "distributed"
]

# Expanded LinkedIn queries across India & Global Remote
LINKEDIN_SEARCH_MATRIX = [
    ("Equity Research Analyst", "India", 0),
    ("Equity Research Analyst", "India", 25),
    ("Valuation Analyst 409A", "India", 0),
    ("Investment Banking Analyst", "India", 0),
    ("Investment Banking Analyst", "India", 25),
    ("Financial Modeling CFA", "India", 0),
    ("M&A Research Analyst", "India", 0),
    ("Private Equity Analyst", "India", 0),
    ("Quality of Earnings FDD", "India", 0),
    ("Credit Research Analyst", "India", 0),
    ("Corporate Development Analyst", "India", 0),
    ("FP&A Financial Modeling", "India", 0),
    ("Equity Research Remote", "United States", 0),
    ("Valuation Analyst Remote", "United States", 0),
]

HIMALAYAS_QUERIES = [
    "equity research",
    "valuation",
    "investment banking",
    "M&A",
    "financial modeling",
    "private equity",
]

REDDIT_SUBREDDITS = [
    "FinancialCareers",
    "SecurityAnalysis",
    "Valuation",
    "investmentbanking",
    "PrivateEquity",
    "FPandA",
]


def init_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS seen_jobs (
            job_hash TEXT PRIMARY KEY,
            source TEXT,
            title TEXT,
            company TEXT,
            location TEXT,
            url TEXT,
            matched_signals TEXT,
            lead_tier TEXT,
            first_seen_utc TEXT
        )
    """)
    conn.commit()
    return conn


def load_watchlist() -> list[dict[str, str]]:
    if not WATCHLIST_PATH.exists():
        print(f"[INFO] {WATCHLIST_PATH} not found yet. Run discover_ib_ats.py first.")
        return []
    return json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))


def clean_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    return BeautifulSoup(raw_html, "html.parser").get_text(" ", strip=True)


def evaluate_lead(
    title: str,
    company: str,
    location: str,
    description: str,
    known_jurisdiction: str | None = None,
    is_remote_flag: bool = False,
    forced_tier: str | None = None,
    extra_signals: list[str] | None = None,
) -> tuple[str | None, list[str]]:
    if forced_tier:
        sigs = sorted(set((extra_signals or []) + ["community:offshore_deal_support"]))
        return forced_tier, sigs

    title_company = f"{title} {company}".lower()
    full_text = f"{title} {company} {location} {description}".lower()
    loc_title_text = f"{location} {title}".lower()

    if not any(kw in title_company for kw in ROLE_KEYWORDS):
        return None, []

    matched_signals = [
        sig for sig in CAPITAL_MARKETS_AND_JURISDICTION_SIGNALS
        if re.search(rf"\b{re.escape(sig)}\b", full_text)
    ]

    if extra_signals:
        matched_signals.extend(extra_signals)

    if known_jurisdiction:
        matched_signals.append(f"watchlist:{known_jurisdiction.upper()}")

    if not matched_signals:
        return None, []

    # Tier 1: Explicit India, APAC, or Worldwide Remote
    has_india_access = any(sig in loc_title_text for sig in INDIA_ELIGIBLE_SIGNALS) or (
        "india" in full_text and "not in india" not in full_text
    )
    if has_india_access:
        return "Tier 1: Explicit Offshore", sorted(set(matched_signals))

    # Tier 2: Curated Boutique IB / Valuation / Research firm hiring remote analyst/associate
    has_remote_signal = is_remote_flag or any(sig in loc_title_text for sig in REMOTE_WORK_SIGNALS)
    if known_jurisdiction and has_remote_signal:
        matched_signals.append("tier2:boutique_remote_bottleneck")
        return "Tier 2: Boutique Remote Bottleneck", sorted(set(matched_signals))

    return None, []


def extract_greenhouse_location(job: dict[str, Any]) -> str:
    parts: list[str] = []
    primary = (job.get("location") or {}).get("name")
    if primary:
        parts.append(primary)
    for office in job.get("offices") or []:
        if office.get("name"):
            parts.append(office["name"])
    for meta in job.get("metadata") or []:
        if "location" in str(meta.get("name", "")).lower() and meta.get("value"):
            val = meta["value"]
            parts.append(", ".join(val) if isinstance(val, list) else str(val))
    return " | ".join(dict.fromkeys(parts))


async def fetch_greenhouse_firm(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    firm: dict[str, str],
) -> list[dict[str, Any]]:
    slug = firm["slug"]
    host = "boards-api.eu.greenhouse.io" if firm.get("region") == "eu" else "boards-api.greenhouse.io"
    url = f"https://{host}/v1/boards/{slug}/jobs"

    async with semaphore:
        resp = await client.get(url, params={"content": "true"}, timeout=20.0)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()

    results = []
    for j in resp.json().get("jobs", []):
        loc = extract_greenhouse_location(j)
        results.append({
            "source": f"Greenhouse ({slug})",
            "title": j.get("title", ""),
            "company": firm["name"],
            "location": loc,
            "url": j.get("absolute_url", ""),
            "description": clean_html(j.get("content", "")),
            "known_jurisdiction": firm.get("jurisdiction"),
            "is_remote_flag": "remote" in loc.lower(),
        })
    return results


async def fetch_lever_firm(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    firm: dict[str, str],
) -> list[dict[str, Any]]:
    slug = firm["slug"]
    host = "api.eu.lever.co" if firm.get("region") == "eu" else "api.lever.co"
    url = f"https://{host}/v0/postings/{slug}"

    async with semaphore:
        resp = await client.get(url, params={"mode": "json"}, timeout=20.0)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()

    postings = resp.json()
    if not isinstance(postings, list):
        return []

    results = []
    for p in postings:
        cats = p.get("categories") or {}
        workplace = str(p.get("workplaceType", ""))
        loc_parts = [cats.get("location", "")] + (cats.get("allLocations") or [])
        if workplace:
            loc_parts.append(workplace)
        location_str = " | ".join(dict.fromkeys(x for x in loc_parts if x))

        extra_lists = " ".join(
            f"{lst.get('text', '')} {clean_html(lst.get('content', ''))}"
            for lst in (p.get("lists") or [])
        )
        full_desc = " ".join([
            p.get("descriptionPlain", ""),
            extra_lists,
            p.get("additionalPlain", ""),
        ])

        results.append({
            "source": f"Lever ({slug})",
            "title": p.get("text", ""),
            "company": firm["name"],
            "location": location_str,
            "url": p.get("hostedUrl", ""),
            "description": full_desc,
            "known_jurisdiction": firm.get("jurisdiction"),
            "is_remote_flag": workplace.lower() == "remote" or "remote" in location_str.lower(),
        })
    return results


async def fetch_ashby_firm(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    firm: dict[str, str],
) -> list[dict[str, Any]]:
    slug = firm["slug"]
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"

    async with semaphore:
        resp = await client.get(url, timeout=20.0)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()

    results = []
    for j in resp.json().get("jobs", []):
        if j.get("isListed") is False:
            continue

        loc_parts = [j.get("location", "")]
        for sec in j.get("secondaryLocations") or []:
            if sec.get("location"):
                loc_parts.append(sec["location"])
        workplace = str(j.get("workplaceType", ""))
        if workplace:
            loc_parts.append(workplace)

        location_str = " | ".join(dict.fromkeys(x for x in loc_parts if x))
        is_remote = workplace.lower() == "remote" or bool(j.get("isRemote"))

        results.append({
            "source": f"Ashby ({slug})",
            "title": j.get("title", ""),
            "company": firm["name"],
            "location": location_str,
            "url": j.get("jobUrl") or j.get("applyUrl", ""),
            "description": j.get("descriptionPlain") or clean_html(j.get("descriptionHtml", "")),
            "known_jurisdiction": firm.get("jurisdiction"),
            "is_remote_flag": is_remote,
        })
    return results


async def fetch_workable_firm(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    firm: dict[str, str],
) -> list[dict[str, Any]]:
    slug = firm["slug"]
    url = f"https://apply.workable.com/api/v3/accounts/{slug}/jobs"
    results: list[dict[str, Any]] = []
    token: str | None = None

    for _ in range(5):
        payload: dict[str, Any] = {
            "query": "",
            "location": [],
            "department": [],
            "worktype": [],
            "remote": [],
        }
        if token:
            payload["token"] = token

        async with semaphore:
            resp = await client.post(url, json=payload, timeout=20.0)
            if resp.status_code == 404:
                return []
            resp.raise_for_status()
            data = resp.json()

        for item in data.get("results", []):
            shortcode = item.get("shortcode", "")
            workplace = str(item.get("workplace", ""))
            loc_obj = item.get("location") or {}
            loc_parts = [
                loc_obj.get("city", ""),
                loc_obj.get("region", ""),
                loc_obj.get("country", ""),
                workplace,
            ]
            for extra_loc in item.get("locations") or []:
                if isinstance(extra_loc, dict):
                    loc_parts.append(extra_loc.get("country", ""))
                    loc_parts.append(extra_loc.get("city", ""))

            location_str = " | ".join(dict.fromkeys(x for x in loc_parts if x))
            depts = " ".join(item.get("department") or [])
            job_url = item.get("url") or f"https://apply.workable.com/{slug}/j/{shortcode}/"

            results.append({
                "source": f"Workable ({slug})",
                "title": item.get("title", ""),
                "company": firm["name"],
                "location": location_str,
                "url": job_url,
                "description": f"{depts} {location_str}",
                "known_jurisdiction": firm.get("jurisdiction"),
                "is_remote_flag": workplace.lower() == "remote" or bool(item.get("remote")),
            })

        token = data.get("nextPage")
        if not token:
            break

    return results


async def fetch_bamboohr_firm(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    firm: dict[str, str],
) -> list[dict[str, Any]]:
    slug = firm["slug"]
    url = f"https://{slug}.bamboohr.com/careers/list"

    async with semaphore:
        resp = await client.get(url, headers={"Accept": "application/json"}, timeout=20.0)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()

    results = []
    for item in resp.json().get("result", []):
        job_id = item.get("id", "")
        loc_obj = item.get("location") or {}
        loc_parts = [
            loc_obj.get("city", ""),
            loc_obj.get("state", ""),
            loc_obj.get("country", ""),
        ]
        if item.get("isRemote"):
            loc_parts.append("Remote")
        location_str = " | ".join(dict.fromkeys(x for x in loc_parts if x))
        dept = item.get("departmentLabel", "")

        results.append({
            "source": f"BambooHR ({slug})",
            "title": item.get("jobOpeningName", ""),
            "company": firm["name"],
            "location": location_str,
            "url": f"https://{slug}.bamboohr.com/careers/{job_id}",
            "description": f"{dept} {location_str}",
            "known_jurisdiction": firm.get("jurisdiction"),
            "is_remote_flag": bool(item.get("isRemote")) or "remote" in location_str.lower(),
        })
    return results


async def fetch_smartrecruiters_firm(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    firm: dict[str, str],
) -> list[dict[str, Any]]:
    slug = firm["slug"]
    url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"

    async with semaphore:
        resp = await client.get(url, params={"limit": 100}, timeout=20.0)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()

    results = []
    for item in resp.json().get("content", []):
        loc_obj = item.get("location") or {}
        is_remote = bool(loc_obj.get("remote"))
        loc_parts = [
            loc_obj.get("city", ""),
            loc_obj.get("region", ""),
            loc_obj.get("country", ""),
        ]
        if is_remote:
            loc_parts.append("Remote")
        location_str = " | ".join(dict.fromkeys(x for x in loc_parts if x))
        dept = (item.get("department") or {}).get("label", "")
        posting_id = item.get("id", "")

        results.append({
            "source": f"SmartRecruiters ({slug})",
            "title": item.get("name", ""),
            "company": firm["name"],
            "location": location_str,
            "url": f"https://jobs.smartrecruiters.com/{slug}/{posting_id}",
            "description": f"{dept} {location_str}",
            "known_jurisdiction": firm.get("jurisdiction"),
            "is_remote_flag": is_remote or "remote" in location_str.lower(),
        })
    return results


async def fetch_himalayas(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
) -> list[dict[str, Any]]:
    """Polls Himalayas.app public search API for worldwide/remote finance, M&A, valuation, and research roles."""
    base_url = "https://himalayas.app/jobs/api/search"
    results: list[dict[str, Any]] = []
    seen_guids: set[str] = set()

    for query in HIMALAYAS_QUERIES:
        async with semaphore:
            await asyncio.sleep(0.5)
            try:
                resp = await client.get(base_url, params={"q": query, "sort": "recent"}, timeout=20.0)
                if resp.status_code != 200:
                    continue
                jobs = resp.json().get("jobs", [])
            except Exception:
                continue

        for j in jobs:
            guid = str(j.get("guid") or j.get("applicationLink") or "")
            if not guid or guid in seen_guids:
                continue
            seen_guids.add(guid)

            loc_restrictions = j.get("locationRestrictions") or []
            if not loc_restrictions:
                loc_str = "Worldwide Remote"
            else:
                loc_str = " | ".join(str(x) for x in loc_restrictions)

            results.append({
                "source": "Himalayas",
                "title": j.get("title", ""),
                "company": j.get("companyName", ""),
                "location": loc_str,
                "url": j.get("applicationLink") or guid,
                "description": clean_html(j.get("description") or j.get("excerpt", "")),
                "known_jurisdiction": None,
                "is_remote_flag": True,
                "extra_signals": ["himalayas:remote"],
            })

    return results


async def fetch_remoteok(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Polls RemoteOK's public JSON API for remote finance & analyst roles."""
    resp = await client.get(
        "https://remoteok.com/api",
        headers={"User-Agent": "OffshoreIBCFAMonitor/2.0"},
        timeout=20.0,
    )
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, list):
        return []

    results = []
    # Index 0 is legal metadata notice on RemoteOK API
    for item in payload[1:]:
        if not isinstance(item, dict) or not item.get("position"):
            continue
        tags = " ".join(item.get("tags") or [])
        results.append({
            "source": "RemoteOK",
            "title": item.get("position", ""),
            "company": item.get("company", ""),
            "location": item.get("location") or "Worldwide",
            "url": item.get("url", ""),
            "description": f"{tags} {clean_html(item.get('description', ''))}",
            "known_jurisdiction": None,
            "is_remote_flag": True,
        })
    return results


async def fetch_linkedin_expanded(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
) -> list[dict[str, Any]]:
    base_url = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
    browser_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    results: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for query, geo, start_offset in LINKEDIN_SEARCH_MATRIX:
        params = {
            "keywords": query,
            "location": geo,
            "f_TPR": "r604800",
            "start": start_offset,
        }
        async with semaphore:
            await asyncio.sleep(0.8)
            try:
                resp = await client.get(base_url, params=params, headers=browser_headers, timeout=20.0)
                if resp.status_code != 200:
                    continue
            except httpx.HTTPError:
                continue

        soup = BeautifulSoup(resp.text, "html.parser")
        for card in soup.select("li"):
            title_el = card.select_one("h3.base-search-card__title")
            company_el = card.select_one("h4.base-search-card__subtitle")
            loc_el = card.select_one("span.job-search-card__location")
            link_el = card.select_one("a.base-card__full-link")

            if not (title_el and company_el and link_el):
                continue

            raw_url = link_el.get("href", "").split("?")[0].strip()
            if not raw_url or raw_url in seen_urls:
                continue
            seen_urls.add(raw_url)

            title = title_el.get_text(strip=True)
            company = company_el.get_text(strip=True)
            loc = loc_el.get_text(strip=True) if loc_el else geo

            is_india = geo == "India"
            results.append({
                "source": "LinkedIn India" if is_india else "LinkedIn US Remote",
                "title": title,
                "company": company,
                "location": f"{loc} ({geo})",
                "url": raw_url,
                "description": f"{query} {title} {company} {geo} cfa dcf",
                "known_jurisdiction": None if is_india else "US",
                "is_remote_flag": True,
                "extra_signals": ["cfa", "linkedin:india_listing" if is_india else "linkedin:us_remote"],
            })

    return results


async def fetch_reddit_ib_signals(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
) -> list[dict[str, Any]]:
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; RSSReader/1.0; +https://github.com/scrp32)",
        "Accept": "application/rss+xml, application/xml, text/xml",
    }
    intent_terms = (
        "offshore", "outsourcing", "outsource", "india", "409a",
        "financial modeling", "pitchbook", "analyst capacity", "white label",
        "equity research", "qoe", "quality of earnings", "valuation"
    )
    results: list[dict[str, Any]] = []

    for sub in REDDIT_SUBREDDITS:
        url = f"https://www.reddit.com/r/{sub}/search.rss"
        params = {
            "q": "offshore OR outsourcing OR India OR 409a OR \"financial modeling\" OR \"white label\"",
            "restrict_sr": "1",
            "sort": "new",
            "t": "month",
        }
        async with semaphore:
            await asyncio.sleep(1.2)
            try:
                resp = await client.get(url, params=params, headers=headers, timeout=20.0)
                if resp.status_code != 200:
                    print(f"[WARN] Reddit r/{sub} RSS returned HTTP {resp.status_code}")
                    continue
                root = ET.fromstring(resp.text)
            except Exception as exc:
                print(f"[WARN] Reddit r/{sub} RSS parse error: {exc}")
                continue

        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("atom:entry", ns):
            title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            content_html = entry.findtext("atom:content", default="", namespaces=ns) or ""
            body_text = clean_html(content_html)
            combined = f"{title} {body_text}".lower()

            if not any(term in combined for term in intent_terms):
                continue

            link_el = entry.find("atom:link", ns)
            post_url = link_el.get("href", "") if link_el is not None else ""
            author = entry.findtext("atom:author/atom:name", default="redditor", namespaces=ns)
            matched_terms = [t for t in intent_terms if t in combined]

            results.append({
                "source": f"Reddit r/{sub}",
                "title": title,
                "company": f"{author} (r/{sub})",
                "location": "US / Global Capital Markets Community",
                "url": post_url,
                "description": body_text[:500],
                "known_jurisdiction": "US",
                "is_remote_flag": True,
                "forced_tier": "Tier 1: Deal Community Signal",
                "extra_signals": [f"r/{sub}", "cfa"] + matched_terms,
            })

    print(f"[INFO] Reddit RSS collected {len(results)} matching community threads.")
    return results


async def fetch_remotive(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    resp = await client.get(
        "https://remotive.com/api/remote-jobs",
        params={"category": "finance-legal"},
        timeout=20.0,
    )
    resp.raise_for_status()
    return [
        {
            "source": "Remotive",
            "title": j.get("title", ""),
            "company": j.get("company_name", ""),
            "location": j.get("candidate_required_location", ""),
            "url": j.get("url", ""),
            "description": clean_html(j.get("description", "")),
            "known_jurisdiction": None,
            "is_remote_flag": True,
        }
        for j in resp.json().get("jobs", [])
    ]


async def fetch_jobicy(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    resp = await client.get(
        "https://jobicy.com/api/jobs",
        params={"count": 100},
        timeout=20.0,
    )
    resp.raise_for_status()
    return [
        {
            "source": "Jobicy",
            "title": j.get("jobTitle", ""),
            "company": j.get("companyName", ""),
            "location": j.get("jobGeo", ""),
            "url": j.get("url", ""),
            "description": clean_html(j.get("jobDescription", "")),
            "known_jurisdiction": None,
            "is_remote_flag": True,
        }
        for j in resp.json().get("jobs", [])
    ]


async def fetch_weworkremotely(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    resp = await client.get(
        "https://weworkremotely.com/categories/remote-management-and-finance-jobs.rss",
        timeout=20.0,
    )
    resp.raise_for_status()
    root = ET.fromstring(resp.text)

    results = []
    for item in root.findall("./channel/item"):
        raw_title = item.findtext("title", default="")
        if ":" in raw_title:
            company, title = [part.strip() for part in raw_title.split(":", 1)]
        else:
            company, title = "Unknown", raw_title.strip()

        results.append({
            "source": "WeWorkRemotely",
            "title": title,
            "company": company,
            "location": item.findtext("region", default="Worldwide"),
            "url": item.findtext("link", default=""),
            "description": clean_html(item.findtext("description", default="")),
            "known_jurisdiction": None,
            "is_remote_flag": True,
        })
    return results


ATS_FETCHERS = {
    "greenhouse": fetch_greenhouse_firm,
    "lever": fetch_lever_firm,
    "ashby": fetch_ashby_firm,
    "workable": fetch_workable_firm,
    "bamboohr": fetch_bamboohr_firm,
    "smartrecruiters": fetch_smartrecruiters_firm,
}


async def run_scraper() -> None:
    watchlist = load_watchlist()
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
    headers = {"User-Agent": "OffshoreIBCFAMonitor/2.0"}

    async with httpx.AsyncClient(headers=headers, follow_redirects=True) as client:
        tasks = [
            fetch_remotive(client),
            fetch_jobicy(client),
            fetch_weworkremotely(client),
            fetch_remoteok(client),
            fetch_himalayas(client, semaphore),
            fetch_linkedin_expanded(client, semaphore),
            fetch_reddit_ib_signals(client, semaphore),
        ]

        for firm in watchlist:
            ats = firm.get("ats", "").lower()
            fetcher = ATS_FETCHERS.get(ats)
            if fetcher:
                tasks.append(fetcher(client, semaphore, firm))

        batches = await asyncio.gather(*tasks, return_exceptions=True)

    all_jobs: list[dict[str, Any]] = []
    for batch in batches:
        if isinstance(batch, Exception):
            print(f"[WARN] Fetch error: {batch}")
        else:
            all_jobs.extend(batch)

    conn = init_db()
    new_leads = []
    now_utc = datetime.now(timezone.utc).isoformat()

    for job in all_jobs:
        lead_tier, signals = evaluate_lead(
            title=job["title"],
            company=job["company"],
            location=job["location"],
            description=job["description"],
            known_jurisdiction=job.get("known_jurisdiction"),
            is_remote_flag=bool(job.get("is_remote_flag", False)),
            forced_tier=job.get("forced_tier"),
            extra_signals=job.get("extra_signals"),
        )
        if not lead_tier or not signals:
            continue

        unique_key = f"{job['company'].lower()}|{job['title'].lower()}|{job['url']}"
        job_hash = hashlib.sha256(unique_key.encode("utf-8")).hexdigest()

        if conn.execute("SELECT 1 FROM seen_jobs WHERE job_hash = ?", (job_hash,)).fetchone():
            continue

        signal_str = ", ".join(signals)
        conn.execute(
            """
            INSERT INTO seen_jobs (
                job_hash, source, title, company, location, url, matched_signals, lead_tier, first_seen_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_hash, job["source"], job["title"], job["company"],
                job["location"], job["url"], signal_str, lead_tier, now_utc,
            ),
        )
        new_leads.append({
            "lead_tier": lead_tier,
            "source": job["source"],
            "company": job["company"],
            "title": job["title"],
            "location": job["location"],
            "matched_signals": signal_str,
            "url": job["url"],
            "first_seen_utc": now_utc,
        })

    conn.commit()
    conn.close()

    if new_leads:
        target_fields = [
            "lead_tier", "source", "company", "title", "location",
            "matched_signals", "url", "first_seen_utc"
        ]
        existing_rows: list[dict[str, str]] = []
        if CSV_OUTPUT.exists():
            with CSV_OUTPUT.open("r", newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    row.setdefault("lead_tier", "Tier 1: Explicit Offshore")
                    existing_rows.append(row)

        all_rows = existing_rows + new_leads
        with CSV_OUTPUT.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=target_fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(all_rows)

        print(f"Saved {len(new_leads)} new IB/Valuation/ER leads to {CSV_OUTPUT}.")
    else:
        print("No net-new matching IB/Valuation/ER openings found on this run.")


if __name__ == "__main__":
    asyncio.run(run_scraper())
