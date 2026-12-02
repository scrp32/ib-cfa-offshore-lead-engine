import asyncio
import csv
import re
from pathlib import Path
from urllib.parse import urlparse

import httpx

OUTPUT_CSV = Path("ib_firms_input.csv")

CURATED_IB_VALUATION_ER_FIRMS = [
    # Independent Valuation & Transaction Advisory Firms (High 409A / ASC 805 / Fairness Opinion volume)
    {"name": "Houlihan Lokey", "domain": "hl.com", "jurisdiction": "US"},
    {"name": "Stout", "domain": "stout.com", "jurisdiction": "US"},
    {"name": "VRC (Valuation Research Corp)", "domain": "valuationresearch.com", "jurisdiction": "US"},
    {"name": "Lincoln International", "domain": "lincolninternational.com", "jurisdiction": "US"},
    {"name": "Kroll", "domain": "kroll.com", "jurisdiction": "US"},
    {"name": "Alvarez & Marsal", "domain": "alvarezandmarsal.com", "jurisdiction": "US"},
    {"name": "Ankura", "domain": "ankura.com", "jurisdiction": "US"},
    {"name": "Riveron", "domain": "riveron.com", "jurisdiction": "US"},
    {"name": "Accordion", "domain": "accordion.com", "jurisdiction": "US"},
    {"name": "CFGI", "domain": "cfgi.com", "jurisdiction": "US"},
    {"name": "Connor Group", "domain": "connorgrp.com", "jurisdiction": "US"},
    {"name": "Embark", "domain": "embarkwithus.com", "jurisdiction": "US"},
    {"name": "crossCountry Consulting", "domain": "crosscountry-consulting.com", "jurisdiction": "US"},
    {"name": "MorganFranklin Consulting", "domain": "morganfranklin.com", "jurisdiction": "US"},
    {"name": "Scalar", "domain": "scalar.io", "jurisdiction": "US"},
    {"name": "Aranca", "domain": "aranca.com", "jurisdiction": "US"},
    {"name": "Evalueserve", "domain": "evalueserve.com", "jurisdiction": "US"},
    {"name": "Acuity Knowledge Partners", "domain": "acuitykp.com", "jurisdiction": "UK"},
    {"name": "TresVista", "domain": "tresvista.com", "jurisdiction": "US"},

    # Mid-Market & Boutique Investment Banks (US / UK / AU / SG)
    {"name": "Piper Sandler", "domain": "pipersandler.com", "jurisdiction": "US"},
    {"name": "William Blair", "domain": "williamblair.com", "jurisdiction": "US"},
    {"name": "Baird", "domain": "rwbaird.com", "jurisdiction": "US"},
    {"name": "Stifel", "domain": "stifel.com", "jurisdiction": "US"},
    {"name": "Raymond James", "domain": "raymondjames.com", "jurisdiction": "US"},
    {"name": "Jefferies", "domain": "jefferies.com", "jurisdiction": "US"},
    {"name": "Guggenheim Partners", "domain": "guggenheimpartners.com", "jurisdiction": "US"},
    {"name": "Moelis & Company", "domain": "moelis.com", "jurisdiction": "US"},
    {"name": "Evercore", "domain": "evercore.com", "jurisdiction": "US"},
    {"name": "Lazard", "domain": "lazard.com", "jurisdiction": "US"},
    {"name": "PJT Partners", "domain": "pjtpartners.com", "jurisdiction": "US"},
    {"name": "Perella Weinberg Partners", "domain": "pwpartners.com", "jurisdiction": "US"},
    {"name": "Centerview Partners", "domain": "centerviewpartners.com", "jurisdiction": "US"},
    {"name": "Qatalyst Partners", "domain": "qatalyst.com", "jurisdiction": "US"},
    {"name": "Allen & Company", "domain": "allenco.com", "jurisdiction": "US"},
    {"name": "Needham & Company", "domain": "needhamco.com", "jurisdiction": "US"},
    {"name": "Oppenheimer & Co", "domain": "oppenheimer.com", "jurisdiction": "US"},
    {"name": "Canaccord Genuity", "domain": "canaccordgenuity.com", "jurisdiction": "UK"},
    {"name": "Rothschild & Co", "domain": "rothschildandco.com", "jurisdiction": "UK"},
    {"name": "DC Advisory", "domain": "dcadvisory.com", "jurisdiction": "UK"},
    {"name": "Clearwater International", "domain": "clearwatercf.com", "jurisdiction": "UK"},
    {"name": "Cavendish", "domain": "cavendish.com", "jurisdiction": "UK"},
    {"name": "Peel Hunt", "domain": "peelhunt.com", "jurisdiction": "UK"},
    {"name": "Numis / Deutsche Numis", "domain": "numis.com", "jurisdiction": "UK"},
    {"name": "Shore Capital", "domain": "shorecap.co.uk", "jurisdiction": "UK"},
    {"name": "Liberum / Panmure Liberum", "domain": "panmureliberum.com", "jurisdiction": "UK"},
    {"name": "Berenberg", "domain": "berenberg.de", "jurisdiction": "UK"},
    {"name": "Alantra", "domain": "alantra.com", "jurisdiction": "UK"},
    {"name": "GP Bullhound", "domain": "gpbullhound.com", "jurisdiction": "UK"},
    {"name": "Drake Star", "domain": "drakestar.com", "jurisdiction": "US"},
    {"name": "AGC Partners", "domain": "agcpartners.com", "jurisdiction": "US"},
    {"name": "Capstone Partners", "domain": "capstonepartners.com", "jurisdiction": "US"},
    {"name": "Cascadia Capital", "domain": "cascadiacapital.com", "jurisdiction": "US"},
    {"name": "Harris Williams", "domain": "harriswilliams.com", "jurisdiction": "US"},
    {"name": "Brown Gibbons Lang", "domain": "bglco.com", "jurisdiction": "US"},
    {"name": "Citizens M&A Advisory", "domain": "citizensbank.com", "jurisdiction": "US"},
    {"name": "KeyBanc Capital Markets", "domain": "key.com", "jurisdiction": "US"},
    {"name": "Stephens Inc", "domain": "stephens.com", "jurisdiction": "US"},
    {"name": "D.A. Davidson", "domain": "dadavidson.com", "jurisdiction": "US"},
    {"name": "Craig-Hallum", "domain": "craig-hallum.com", "jurisdiction": "US"},
    {"name": "Lake Street Capital Markets", "domain": "lakestreetcapitalmarkets.com", "jurisdiction": "US"},
    {"name": "Roth Capital Partners", "domain": "roth.com", "jurisdiction": "US"},
    {"name": "Maxim Group", "domain": "maximgrp.com", "jurisdiction": "US"},
    {"name": "H.C. Wainwright", "domain": "hcwco.com", "jurisdiction": "US"},
    {"name": "Benchmark Company", "domain": "benchmarkcompany.com", "jurisdiction": "US"},
    {"name": "BTIG", "domain": "btig.com", "jurisdiction": "US"},
    {"name": "TD Cowen", "domain": "cowen.com", "jurisdiction": "US"},
    {"name": "Leerink Partners", "domain": "leerink.com", "jurisdiction": "US"},
    {"name": "SVB Securities / Leerink", "domain": "svb.com", "jurisdiction": "US"},
    {"name": "Solomon Partners", "domain": "solomonpartners.com", "jurisdiction": "US"},
    {"name": "Greenhill", "domain": "greenhill.com", "jurisdiction": "US"},
    {"name": "LionTree", "domain": "liontree.com", "jurisdiction": "US"},
    {"name": "Raine Group", "domain": "raine.com", "jurisdiction": "US"},
    {"name": "M. Klein and Company", "domain": "mkleinandcompany.com", "jurisdiction": "US"},
    {"name": "FT Partners", "domain": "ftpartners.com", "jurisdiction": "US"},
    {"name": "Vista Point Advisors", "domain": "vistapointadvisors.com", "jurisdiction": "US"},
    {"name": "Software Equity Group", "domain": "softwareequity.com", "jurisdiction": "US"},
    {"name": "7 Mile Advisors", "domain": "7mileadvisors.com", "jurisdiction": "US"},
    {"name": "meridian Capital", "domain": "meridianib.com", "jurisdiction": "US"},
    {"name": "Generational Equity", "domain": "genequityco.com", "jurisdiction": "US"},
    {"name": "Benchmark International", "domain": "benchmarkintl.com", "jurisdiction": "US"},

    # Independent Equity Research, Alternative Data & Buy-Side Research Platforms
    {"name": "Third Bridge", "domain": "thirdbridge.com", "jurisdiction": "UK"},
    {"name": "AlphaSights", "domain": "alphasights.com", "jurisdiction": "UK"},
    {"name": "GLG (Gerson Lehrman Group)", "domain": "glginsights.com", "jurisdiction": "US"},
    {"name": "Guidepoint", "domain": "guidepoint.com", "jurisdiction": "US"},
    {"name": "Tegus / AlphaSense", "domain": "alpha-sense.com", "jurisdiction": "US"},
    {"name": "Visible Alpha", "domain": "visiblealpha.com", "jurisdiction": "US"},
    {"name": "Canalyst", "domain": "canalyst.com", "jurisdiction": "US"},
    {"name": "FactSet", "domain": "factset.com", "jurisdiction": "US"},
    {"name": "Morningstar", "domain": "morningstar.com", "jurisdiction": "US"},
    {"name": "PitchBook", "domain": "pitchbook.com", "jurisdiction": "US"},
    {"name": "CB Insights", "domain": "cbinsights.com", "jurisdiction": "US"},
    {"name": "Preqin", "domain": "preqin.com", "jurisdiction": "UK"},
    {"name": "Dealroom", "domain": "dealroom.co", "jurisdiction": "UK"},
    {"name": "Valens Research", "domain": "valens-research.com", "jurisdiction": "US"},
    {"name": "CFRA Research", "domain": "cfraresearch.com", "jurisdiction": "US"},
    {"name": "Zacks Investment Research", "domain": "zacks.com", "jurisdiction": "US"},
    {"name": "Ned Davis Research", "domain": "ndr.com", "jurisdiction": "US"},
    {"name": "BCA Research", "domain": "bcaresearch.com", "jurisdiction": "US"},
    {"name": "Gavekal", "domain": "gavekal.com", "jurisdiction": "SG"},
    {"name": "Smartkarma", "domain": "smartkarma.com", "jurisdiction": "SG"},
    {"name": "Redburn Atlantic", "domain": "redburn.com", "jurisdiction": "UK"},
    {"name": "Autonomous Research", "domain": "autonomous.com", "jurisdiction": "UK"},
    {"name": "New Street Research", "domain": "newstreetresearch.com", "jurisdiction": "UK"},
    {"name": "MoffettNathanson", "domain": "moffettnathanson.com", "jurisdiction": "US"},
    {"name": "Wolfe Research", "domain": "wolferesearch.com", "jurisdiction": "US"},
    {"name": "Evercore ISI", "domain": "evercoreisi.com", "jurisdiction": "US"},
    {"name": "Bernstein", "domain": "bernstein.com", "jurisdiction": "US"},

    # Australia & APAC Boutique IB / Advisory
    {"name": "Macquarie Group", "domain": "macquarie.com", "jurisdiction": "AU"},
    {"name": "Barrenjoey", "domain": "barrenjoey.com", "jurisdiction": "AU"},
    {"name": "Jarden", "domain": "jardengroup.com.au", "jurisdiction": "AU"},
    {"name": "Evans & Partners", "domain": "eandp.com.au", "jurisdiction": "AU"},
    {"name": "Ord Minnett", "domain": "ords.com.au", "jurisdiction": "AU"},
    {"name": "Morgans Financial", "domain": "morgans.com.au", "jurisdiction": "AU"},
    {"name": "Bell Potter", "domain": "bellpotter.com.au", "jurisdiction": "AU"},
    {"name": "Wilsons Advisory", "domain": "wilsonsadvisory.com.au", "jurisdiction": "AU"},
    {"name": "Shaw and Partners", "domain": "shawandpartners.com.au", "jurisdiction": "AU"},
    {"name": "Luminis Partners", "domain": "luminispartners.com", "jurisdiction": "AU"},
    {"name": "Gresham Partners", "domain": "gresham.com.au", "jurisdiction": "AU"},
    {"name": "Highbury Partnership", "domain": "highburypartnership.com.au", "jurisdiction": "AU"},
]

BLOCKED_DOMAINS = (
    "wikipedia.org", "wikidata.org", "linkedin.com", "facebook.com",
    "twitter.com", "x.com", "youtube.com", "instagram.com"
)


def normalize_domain(raw_url: str) -> str:
    cleaned = raw_url.strip().lower()
    if not cleaned:
        return ""
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    host = urlparse(cleaned).netloc.removeprefix("www.")
    if any(b in host for b in BLOCKED_DOMAINS) or "." not in host:
        return ""
    return host


async def fetch_wikidata_ib_firms(client: httpx.AsyncClient) -> list[dict[str, str]]:
    """Queries Wikidata SPARQL for investment banks, PE firms, and financial research firms."""
    sparql = """
    SELECT DISTINCT ?firmLabel ?website ?countryCode WHERE {
      VALUES ?industry { wd:Q837171 wd:Q476068 wd:Q1145523 } # investment banking, private equity, venture capital
      VALUES (?country ?countryCode) {
        (wd:Q30 "US")
        (wd:Q145 "UK")
        (wd:Q408 "AU")
        (wd:Q334 "SG")
        (wd:Q878 "UAE")
      }
      ?firm wdt:P31/wdt:P279* wd:Q4830453 .
      ?firm wdt:P452 ?industry .
      ?firm wdt:P17 ?country .
      ?firm wdt:P856 ?website .
      SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
    }
    LIMIT 600
    """
    url = "https://query.wikidata.org/sparql"
    headers = {
        "Accept": "application/sparql-results+json",
        "User-Agent": "IBCFADirectorySeederBot/1.0",
    }
    try:
        resp = await client.get(url, params={"query": sparql}, headers=headers, timeout=30.0)
        resp.raise_for_status()
        bindings = resp.json().get("results", {}).get("bindings", [])
    except Exception as exc:
        print(f"[WARN] Wikidata query skipped: {exc}")
        return []

    results: list[dict[str, str]] = []
    for b in bindings:
        name = b.get("firmLabel", {}).get("value", "").strip()
        domain = normalize_domain(b.get("website", {}).get("value", ""))
        jur = b.get("countryCode", {}).get("value", "US").strip().upper()
        if name and domain and not re.match(r"^Q\d+$", name):
            results.append({"name": name, "domain": domain, "jurisdiction": jur})
    print(f"[INFO] Fetched {len(results)} IB/PE/Advisory firms from Wikidata SPARQL.")
    return results


async def run_seeder() -> None:
    existing_by_domain: dict[str, dict[str, str]] = {}
    if OUTPUT_CSV.exists():
        with OUTPUT_CSV.open("r", newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                dom = normalize_domain(row.get("domain", ""))
                if dom:
                    existing_by_domain[dom] = {
                        "name": row.get("name", "").strip(),
                        "domain": dom,
                        "jurisdiction": (row.get("jurisdiction", "US") or "US").strip().upper(),
                    }

    initial_count = len(existing_by_domain)

    async with httpx.AsyncClient(follow_redirects=True) as client:
        wikidata_rows = await fetch_wikidata_ib_firms(client)

    for item in CURATED_IB_VALUATION_ER_FIRMS + wikidata_rows:
        dom = normalize_domain(item.get("domain", ""))
        name = item.get("name", "").strip()
        jur = (item.get("jurisdiction", "US") or "US").strip().upper()
        if dom and name and dom not in existing_by_domain:
            existing_by_domain[dom] = {
                "name": name,
                "domain": dom,
                "jurisdiction": jur if jur in {"US", "UK", "AU", "SG", "UAE"} else "US",
            }

    sorted_rows = sorted(existing_by_domain.values(), key=lambda r: (r["jurisdiction"], r["name"].lower()))
    with OUTPUT_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["name", "domain", "jurisdiction"])
        writer.writeheader()
        writer.writerows(sorted_rows)

    added = len(sorted_rows) - initial_count
    print(f"Seeded {added} new firms. Total unique IB/Valuation/ER firms in {OUTPUT_CSV}: {len(sorted_rows)}.")


if __name__ == "__main__":
    asyncio.run(run_seeder())
