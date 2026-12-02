import asyncio
import csv
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

INPUT_CSV = Path("ib_firms_input.csv")
WATCHLIST_OUT = Path("ib_watchlist.json")
SCANNED_CACHE = Path("scanned_domains.json")

MAX_CONCURRENT_PROBES = 50
REQUEST_TIMEOUT = 5.0
CAREER_PATHS = ["", "/careers", "/jobs", "/join-us", "/about/careers", "/team/careers"]

LEGAL_AND_FIRM_SUFFIXES = {
    "llp", "llc", "pc", "pllc", "inc", "corp", "ltd", "limited", "pty",
    "group", "partners", "associates", "advisory", "advisors", "capital",
    "securities", "research", "valuation", "holdings", "company", "co", "and", "the"
}

ATS_REGEXES = [
    (
        "greenhouse",
        "global",
        re.compile(
            r"(?:job-boards|boards|boards-api)\.greenhouse\.io/(?:v1/boards/|embed/job_board\?for=)?([a-z0-9_-]+)",
            re.I,
        ),
    ),
    (
        "greenhouse",
        "eu",
        re.compile(
            r"(?:job-boards|boards|boards-api)\.eu\.greenhouse\.io/(?:v1/boards/|embed/job_board\?for=)?([a-z0-9_-]+)",
            re.I,
        ),
    ),
    (
        "lever",
        "global",
        re.compile(r"(?:jobs|api)\.lever\.co/(?:v0/postings/)?([a-z0-9_-]+)", re.I),
    ),
    (
        "lever",
        "eu",
        re.compile(r"(?:jobs|api)\.eu\.lever\.co/(?:v0/postings/)?([a-z0-9_-]+)", re.I),
    ),
    (
        "ashby",
        "global",
        re.compile(r"(?:jobs|api)\.ashbyhq\.com/(?:posting-api/job-board/)?([a-z0-9_-]+)", re.I),
    ),
    (
        "workable",
        "global",
        re.compile(r"apply\.workable\.com/(?:api/v[123]/accounts/)?([a-z0-9_-]+)", re.I),
    ),
    (
        "bamboohr",
        "global",
        re.compile(r"([a-z0-9-]+)\.bamboohr\.com/(?:careers|jobs)", re.I),
    ),
    (
        "smartrecruiters",
        "global",
        re.compile(r"(?:jobs|careers|api)\.smartrecruiters\.com/(?:v1/companies/)?([a-z0-9_-]+)", re.I),
    ),
]

IGNORED_TOKENS = {
    "embed", "v1", "v2", "v3", "v0", "boards", "postings", "jobs", "api",
    "for", "accounts", "posting-api", "job-board", "careers", "www", "app", "companies"
}


def load_input_firms() -> list[dict[str, str]]:
    if not INPUT_CSV.exists():
        print(f"[INFO] {INPUT_CSV} not found. Run seed_ib_firms.py first.")
        return []
    with INPUT_CSV.open("r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_scanned_domains() -> set[str]:
    if not SCANNED_CACHE.exists():
        return set()
    try:
        return set(json.loads(SCANNED_CACHE.read_text(encoding="utf-8")))
    except Exception:
        return set()


def normalize_domain(raw_domain: str) -> str:
    cleaned = raw_domain.strip().lower()
    if not cleaned:
        return ""
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    host = urlparse(cleaned).netloc
    return host.removeprefix("www.")


def generate_candidate_slugs(name: str, domain: str) -> list[str]:
    candidates: list[str] = []

    if domain:
        root_label = domain.split(".")[0]
        alnum_root = re.sub(r"[^a-z0-9]", "", root_label)
        hyphen_root = re.sub(r"[^a-z0-9]+", "-", root_label).strip("-")
        candidates.extend([alnum_root, hyphen_root])
        for suffix in ("capital", "partners", "advisors", "advisory", "research", "careers", "group"):
            if alnum_root and not alnum_root.endswith(suffix):
                candidates.append(f"{alnum_root}{suffix}")

    words = re.findall(r"[a-z0-9]+", name.lower())
    core_words = [w for w in words if w not in LEGAL_AND_FIRM_SUFFIXES]
    all_words_joined = "".join(words)
    core_joined = "".join(core_words)
    core_hyphen = "-".join(core_words)

    candidates.extend([core_joined, core_hyphen, all_words_joined])

    if core_words:
        first_word = core_words[0]
        candidates.append(first_word)
        for suffix in ("capital", "partners", "advisory", "research", "ib"):
            candidates.append(f"{first_word}{suffix}")
            if core_joined != first_word:
                candidates.append(f"{core_joined}{suffix}")

    seen: set[str] = set()
    ordered: list[str] = []
    for c in candidates:
        if c and len(c) >= 3 and c not in IGNORED_TOKENS and c not in seen:
            seen.add(c)
            ordered.append(c)
    return ordered


async def validate_ats_slug(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    ats: str,
    region: str,
    slug: str,
) -> tuple[bool, int]:
    async with semaphore:
        try:
            if ats == "greenhouse":
                host = "boards-api.eu.greenhouse.io" if region == "eu" else "boards-api.greenhouse.io"
                resp = await client.get(f"https://{host}/v1/boards/{slug}/jobs", timeout=REQUEST_TIMEOUT)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and isinstance(data.get("jobs"), list):
                        return True, len(data["jobs"])

            elif ats == "lever":
                host = "api.eu.lever.co" if region == "eu" else "api.lever.co"
                resp = await client.get(f"https://{host}/v0/postings/{slug}?mode=json", timeout=REQUEST_TIMEOUT)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, list):
                        return True, len(data)

            elif ats == "ashby":
                resp = await client.get(
                    f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
                    timeout=REQUEST_TIMEOUT,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and isinstance(data.get("jobs"), list):
                        return True, len(data["jobs"])

            elif ats == "workable":
                resp = await client.post(
                    f"https://apply.workable.com/api/v3/accounts/{slug}/jobs",
                    json={"query": "", "location": [], "department": [], "worktype": [], "remote": []},
                    timeout=REQUEST_TIMEOUT,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and isinstance(data.get("results"), list):
                        return True, int(data.get("total", len(data["results"])))

            elif ats == "bamboohr":
                resp = await client.get(
                    f"https://{slug}.bamboohr.com/careers/list",
                    headers={"Accept": "application/json"},
                    timeout=REQUEST_TIMEOUT,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and isinstance(data.get("result"), list):
                        return True, len(data["result"])

            elif ats == "smartrecruiters":
                resp = await client.get(
                    f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
                    params={"limit": 1},
                    timeout=REQUEST_TIMEOUT,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and isinstance(data.get("content"), list):
                        return True, int(data.get("totalFound", len(data["content"])))

        except (httpx.HTTPError, ValueError):
            return False, 0

    return False, 0


async def scrape_site_for_ats_tokens(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    domain: str,
) -> list[tuple[str, str, str]]:
    if not domain:
        return []

    found: list[tuple[str, str, str]] = []
    for path in CAREER_PATHS:
        target_url = f"https://{domain}{path}"
        async with semaphore:
            try:
                resp = await client.get(target_url, timeout=REQUEST_TIMEOUT)
                if resp.status_code >= 400:
                    continue
                haystack = f"{resp.url}\n{resp.text}"
            except httpx.HTTPError:
                continue

        for ats, region, pattern in ATS_REGEXES:
            for match in pattern.findall(haystack):
                token = match.lower().strip("-_")
                if token and token not in IGNORED_TOKENS:
                    found.append((ats, region, token))

        if found:
            break

    return list(dict.fromkeys(found))


async def discover_for_firm(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    firm: dict[str, str],
) -> tuple[str, list[dict[str, Any]]]:
    name = firm.get("name", "").strip()
    domain = normalize_domain(firm.get("domain", ""))
    jurisdiction = firm.get("jurisdiction", "US").strip().upper() or "US"

    discovered_entries: list[dict[str, Any]] = []
    checked_pairs: set[tuple[str, str, str]] = set()

    site_hits = await scrape_site_for_ats_tokens(client, semaphore, domain)
    for ats, region, slug in site_hits:
        checked_pairs.add((ats, region, slug))
        is_valid, job_count = await validate_ats_slug(client, semaphore, ats, region, slug)
        if is_valid:
            discovered_entries.append({
                "name": name,
                "domain": domain,
                "ats": ats,
                "slug": slug,
                "jurisdiction": jurisdiction,
                "region": region,
                "active_jobs": job_count,
                "discovery_method": "careers_page_scrape",
            })

    if discovered_entries:
        return domain, discovered_entries

    candidate_slugs = generate_candidate_slugs(name, domain)
    preferred_regions = ["eu", "global"] if jurisdiction == "UK" else ["global", "eu"]

    probe_targets: list[tuple[str, str, str]] = []
    for slug in candidate_slugs:
        for ats in ("greenhouse", "lever"):
            for region in preferred_regions:
                key = (ats, region, slug)
                if key not in checked_pairs:
                    checked_pairs.add(key)
                    probe_targets.append(key)

        for ats in ("ashby", "workable", "bamboohr", "smartrecruiters"):
            key = (ats, "global", slug)
            if key not in checked_pairs:
                checked_pairs.add(key)
                probe_targets.append(key)

    probe_tasks = [
        validate_ats_slug(client, semaphore, ats, region, slug)
        for ats, region, slug in probe_targets
    ]
    probe_results = await asyncio.gather(*probe_tasks)

    for (ats, region, slug), (is_valid, job_count) in zip(probe_targets, probe_results):
        if is_valid:
            discovered_entries.append({
                "name": name,
                "domain": domain,
                "ats": ats,
                "slug": slug,
                "jurisdiction": jurisdiction,
                "region": region,
                "active_jobs": job_count,
                "discovery_method": "slug_permutation",
            })

    return domain, discovered_entries


async def run_discovery() -> None:
    firms = load_input_firms()
    if not firms:
        return

    scanned_domains = load_scanned_domains()
    pending_firms = [
        f for f in firms
        if normalize_domain(f.get("domain", "")) not in scanned_domains
    ]

    if not pending_firms:
        print(f"All {len(firms)} domains in {INPUT_CSV} have already been scanned.")
        return

    print(f"Probing {len(pending_firms)} un-scanned firms (skipping {len(firms) - len(pending_firms)} cached)...")

    semaphore = asyncio.Semaphore(MAX_CONCURRENT_PROBES)
    limits = httpx.Limits(max_connections=MAX_CONCURRENT_PROBES, max_keepalive_connections=25)
    headers = {"User-Agent": "Mozilla/5.0 (compatible; IBCFAAtsDiscoveryBot/2.0)"}

    async with httpx.AsyncClient(headers=headers, limits=limits, follow_redirects=True) as client:
        tasks = [discover_for_firm(client, semaphore, firm) for firm in pending_firms]
        results_nested = await asyncio.gather(*tasks)

    existing: list[dict[str, Any]] = []
    if WATCHLIST_OUT.exists():
        existing = json.loads(WATCHLIST_OUT.read_text(encoding="utf-8"))

    merged: dict[tuple[str, str, str], dict[str, Any]] = {
        (item["ats"], item.get("region", "global"), item["slug"]): item
        for item in existing
    }

    newly_found = 0
    for domain, firm_matches in results_nested:
        if domain:
            scanned_domains.add(domain)
        for entry in firm_matches:
            key = (entry["ats"], entry["region"], entry["slug"])
            if key not in merged:
                newly_found += 1
            merged[key] = entry
            print(
                f"[MATCH] {entry['name']} -> {entry['ats']} ({entry['region']}) "
                f"slug='{entry['slug']}' | open_jobs={entry['active_jobs']} via {entry['discovery_method']}"
            )

    WATCHLIST_OUT.write_text(json.dumps(list(merged.values()), indent=2), encoding="utf-8")
    SCANNED_CACHE.write_text(json.dumps(sorted(scanned_domains), indent=2), encoding="utf-8")
    print(f"\nDone. Added {newly_found} new ATS boards. Total watchlist: {len(merged)}.")


if __name__ == "__main__":
    asyncio.run(run_discovery())
