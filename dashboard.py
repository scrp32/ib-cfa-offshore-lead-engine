import base64
import io
import json
from datetime import datetime, timezone
from typing import Any

import httpx
import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="IB, Valuation & Equity Research Lead Feed",
    page_icon="📈",
    layout="wide",
)


def get_config() -> tuple[str, str, str, str]:
    default_owner = st.secrets.get("GITHUB_OWNER", "") if hasattr(st, "secrets") else ""
    default_repo = st.secrets.get("GITHUB_REPO", "ib-cfa-offshore-lead-engine") if hasattr(st, "secrets") else "ib-cfa-offshore-lead-engine"
    default_branch = st.secrets.get("GITHUB_BRANCH", "main") if hasattr(st, "secrets") else "main"
    default_token = st.secrets.get("GITHUB_TOKEN", "") if hasattr(st, "secrets") else ""

    with st.sidebar:
        st.header("GitHub Connection")
        owner = st.text_input("GitHub Username / Org", value=default_owner, placeholder="e.g., scrp32")
        repo = st.text_input("Private Repository Name", value=default_repo)
        branch = st.text_input("Branch", value=default_branch)
        token = st.text_input("Personal Access Token (PAT)", value=default_token, type="password")

        if st.button("🔄 Sync Latest from GitHub", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    return owner.strip(), repo.strip(), branch.strip(), token.strip()


@st.cache_data(ttl=300, show_spinner=False)
def fetch_github_file(owner: str, repo: str, path: str, branch: str, token: str) -> str | None:
    url = f"https://api.github.com/repos/{owner}/{repo}/contents/{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    params = {"ref": branch}

    with httpx.Client(timeout=15.0) as client:
        resp = client.get(url, headers=headers, params=params)

    if resp.status_code == 404:
        return None
    if resp.status_code in (401, 403):
        raise PermissionError("GitHub authentication failed. Verify your PAT has 'Contents: Read' permission on this repo.")
    resp.raise_for_status()

    payload: dict[str, Any] = resp.json()
    if payload.get("encoding") == "base64" and "content" in payload:
        return base64.b64decode(payload["content"]).decode("utf-8")

    if payload.get("download_url"):
        with httpx.Client(timeout=15.0) as client:
            raw_resp = client.get(payload["download_url"], headers={"Authorization": f"Bearer {token}"})
            raw_resp.raise_for_status()
            return raw_resp.text

    return None


def classify_jurisdiction(signals: str) -> str:
    s = str(signals).lower()
    if any(k in s for k in ["watchlist:us", "sec", "10-k", "us gaap", "wall street", "nyse", "nasdaq", "usd"]):
        return "US"
    if any(k in s for k in ["watchlist:uk", "fca", "lse", "uk gaap", "city of london", "gbp"]):
        return "UK"
    if any(k in s for k in ["watchlist:au", "asx", "asic", "aud"]):
        return "AU"
    if any(k in s for k in ["watchlist:sg", "mas", "sgx", "sgd"]):
        return "SG"
    if any(k in s for k in ["watchlist:uae", "difc", "adgm", "aed"]):
        return "UAE"
    return "Global / Unspecified"


def classify_track(title: str, signals: str) -> str:
    combined = f"{title} {signals}".lower()
    if any(k in combined for k in ["valuation", "409a", "asc 805", "fairness opinion", "purchase price allocation", "ppa", "qoe", "due diligence"]):
        return "Valuation & Transaction Advisory"
    if any(k in combined for k in ["equity research", "initiation report", "coverage universe", "sell-side", "buy-side", "research analyst", "research associate"]):
        return "Equity Research"
    if any(k in combined for k in ["investment banking", "m&a", "mergers", "pitchbook", "cim", "ib analyst", "ib associate"]):
        return "Investment Banking & M&A"
    return "PE / Credit / Financial Modeling"


def enrich_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    if "lead_tier" not in df.columns:
        df["lead_tier"] = "Tier 1: Explicit Offshore"
    else:
        df["lead_tier"] = df["lead_tier"].fillna("Tier 1: Explicit Offshore")

    def map_channel(src: str) -> str:
        s = str(src)
        if s.startswith(("Greenhouse", "Lever", "Ashby", "Workable", "BambooHR", "SmartRecruiters")):
            return "Direct Firm ATS"
        if s.startswith("LinkedIn"):
            return "LinkedIn"
        if s.startswith("Reddit"):
            return "Reddit Deal Community"
        return "Remote Job Board"

    df["Jurisdiction"] = df["matched_signals"].apply(classify_jurisdiction)
    df["Practice Track"] = df.apply(lambda r: classify_track(r["title"], r["matched_signals"]), axis=1)
    df["Channel"] = df["source"].apply(map_channel)

    df["first_seen_dt"] = pd.to_datetime(df["first_seen_utc"], errors="coerce", utc=True)
    df["Seen (IST)"] = df["first_seen_dt"].dt.tz_convert("Asia/Kolkata").dt.strftime("%d %b %Y, %I:%M %p")
    df = df.sort_values("first_seen_dt", ascending=False).reset_index(drop=True)
    return df


def build_md_pitch(row: pd.Series) -> str:
    company = row["company"]
    title = row["title"]
    track = row["Practice Track"]
    tier = str(row["lead_tier"])
    channel = str(row["Channel"])

    capability_hook = {
        "Valuation & Transaction Advisory": "409A valuations, ASC 805 purchase price allocations, DCF/option-pricing models, and QoE databooks",
        "Equity Research": "three-statement earnings models, quarterly update notes, initiation drafts, and CapIQ/FactSet comp sheets",
        "Investment Banking & M&A": "buyer/target screening lists, trading & precedent transaction comps, CIM sections, and live deal models",
        "PE / Credit / Financial Modeling": "LBO sensitivities, portfolio company KPI monitoring, credit memos, and IC decks",
    }.get(track, "institutional-grade financial modeling, valuation, and research deliverables")

    if channel == "Reddit Deal Community":
        return f"""Reddit Reply / DM Angle for {company}:

Hey — saw your post regarding {title}. We run a Chartered Accountant and CFA-qualified offshore deal & modeling pod out of Gurugram, India supporting US/UK boutique advisory, valuation (409A/ASC 805), and research teams.

If you're looking for dedicated white-label analyst capacity without the 6–8 week hiring and training lag, happy to share a couple of anonymized sample models and walk through how we structure NDA/VDR workflows."""

    if tier.startswith("Tier 2"):
        opening = (
            f"I noticed {company} is currently recruiting for a {title}. "
            f"Boutique advisory and research teams we support often find domestic analyst searches take 6–10 weeks while live deal and modeling work piles up on senior staff."
        )
        offer = (
            f"While you run your local search—or as a dedicated long-term extension—we deploy CFA/CA-qualified offshore analysts in India "
            f"experienced in {capability_hook}, plugging directly into your team's templates within 7 days at ~50–60% lower cost."
        )
    else:
        opening = (
            f"I saw {company} recently opened an offshore/remote requisition for a {title}. "
            f"Firms hiring individual remote analysts in India often spend 6–8 weeks on screening, compliance setup, and training before seeing reliable output."
        )
        offer = (
            f"Instead of single-hire management overhead, we provide pre-trained, CFA/CA-led research and deal pods in India "
            f"specializing in {capability_hook}—ready to execute under strict NDA/VDR protocols within 7 days."
        )

    return f"""Subject: Dedicated CFA/CA analyst pod for {company}'s {title} bandwidth

Hi [Managing Director / Head of Research / Partner Name],

{opening}

{offer}

Would you be open to a brief 10-minute call on Thursday or Friday to review sample anonymized models and compare a dedicated pod against direct hiring?

Best regards,
Karan Tyagi, CA
Belay Finance India | Gurugram"""


def main() -> None:
    st.title("📈 IB, Valuation & Equity Research Lead Feed")
    st.caption("Live CFA-track deal & research requisition feed synced from your private GitHub repository.")

    owner, repo, branch, token = get_config()

    if not owner or not repo or not token:
        st.info("Enter your **GitHub Username**, **Repository Name**, and **Personal Access Token** in the left sidebar to load leads.")
        st.stop()

    try:
        with st.spinner("Fetching leads from GitHub..."):
            csv_raw = fetch_github_file(owner, repo, "new_ib_leads.csv", branch, token)
            watchlist_raw = fetch_github_file(owner, repo, "ib_watchlist.json", branch, token)
    except Exception as exc:
        st.error(f"Failed to load data from GitHub: {exc}")
        st.stop()

    watchlist_count = len(json.loads(watchlist_raw)) if watchlist_raw else 0

    if not csv_raw:
        st.warning(
            "`new_ib_leads.csv` was not found yet. "
            "Run **Seed IB & Valuation Firm Directory** → **Discover IB ATS Slugs** → **Scrape Offshore IB & CFA Leads** in GitHub Actions first."
        )
        st.metric("Monitored ATS Boards", watchlist_count)
        st.stop()

    raw_df = pd.read_csv(io.StringIO(csv_raw))
    if raw_df.empty:
        st.info("`new_ib_leads.csv` exists but currently has 0 rows.")
        st.stop()

    df = enrich_dataframe(raw_df)

    now_utc = datetime.now(timezone.utc)
    last_24h = int((df["first_seen_dt"] >= (now_utc - pd.Timedelta(hours=24))).sum())
    t1_count = int(df["lead_tier"].str.startswith("Tier 1").sum())
    t2_count = int(df["lead_tier"].str.startswith("Tier 2").sum())

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Total Qualified Leads", len(df), delta=f"{last_24h} in last 24h")
    k2.metric("Tier 1 (Explicit Offshore)", t1_count)
    k3.metric("Tier 2 (Boutique Remote)", t2_count)
    k4.metric("Valuation & ER Roles", int(df["Practice Track"].isin(["Valuation & Transaction Advisory", "Equity Research"]).sum()))
    k5.metric("Monitored ATS Boards", watchlist_count)

    st.divider()

    f1, f2, f3, f4, f5 = st.columns([1.3, 1.0, 1.4, 1.3, 1.7])
    with f1:
        selected_tiers = st.multiselect("Lead Tier", options=sorted(df["lead_tier"].unique()), placeholder="All Tiers")
    with f2:
        selected_jur = st.multiselect("Jurisdiction", options=["US", "UK", "AU", "SG", "UAE", "Global / Unspecified"], placeholder="All Regions")
    with f3:
        selected_track = st.multiselect("Practice Track", options=sorted(df["Practice Track"].unique()), placeholder="All Tracks")
    with f4:
        all_channels = ["Direct Firm ATS", "LinkedIn", "Reddit Deal Community", "Remote Job Board"]
        selected_channel = st.multiselect("Source Channel", options=all_channels, placeholder="All Sources")
    with f5:
        search_q = st.text_input("Search Firm, Role, or Keyword", placeholder="e.g., 409A, Equity Research, DCF, Kroll")

    filtered = df.copy()
    if selected_tiers:
        filtered = filtered[filtered["lead_tier"].isin(selected_tiers)]
    if selected_jur:
        filtered = filtered[filtered["Jurisdiction"].isin(selected_jur)]
    if selected_track:
        filtered = filtered[filtered["Practice Track"].isin(selected_track)]
    if selected_channel:
        filtered = filtered[filtered["Channel"].isin(selected_channel)]

    if search_q.strip():
        q = search_q.strip().lower()
        mask = (
            filtered["company"].str.lower().str.contains(q, na=False)
            | filtered["title"].str.lower().str.contains(q, na=False)
            | filtered["matched_signals"].str.lower().str.contains(q, na=False)
        )
        filtered = filtered[mask]

    st.subheader(f"Filtered Openings ({len(filtered)})")

    display_cols = ["Seen (IST)", "lead_tier", "Jurisdiction", "Practice Track", "company", "title", "location", "source", "url"]
    st.dataframe(
        filtered[display_cols],
        use_container_width=True,
        hide_index=True,
        column_config={
            "lead_tier": st.column_config.TextColumn("Lead Tier"),
            "company": st.column_config.TextColumn("Bank / Research / Valuation Firm"),
            "title": st.column_config.TextColumn("Role Title"),
            "location": st.column_config.TextColumn("Location"),
            "source": st.column_config.TextColumn("Source"),
            "url": st.column_config.LinkColumn("Job Posting", display_text="Open Listing ↗"),
        },
    )

    if not filtered.empty:
        st.divider()
        st.subheader("✉️ Managing Director / Partner Outreach Draft")
        options = [f"[{r['lead_tier'].split(':')[0]}] {r['company']} — {r['title']} ({r['Jurisdiction']})" for _, r in filtered.iterrows()]
        chosen_idx = st.selectbox("Select a lead to generate a tailored pitch:", range(len(options)), format_func=lambda i: options[i])
        chosen_row = filtered.iloc[chosen_idx]

        c_left, c_right = st.columns([1, 2])
        with c_left:
            st.markdown(f"**Tier:** `{chosen_row['lead_tier']}`")
            st.markdown(f"**Firm:** {chosen_row['company']}")
            st.markdown(f"**Track:** {chosen_row['Practice Track']}")
            st.markdown(f"**Signals:** `{chosen_row['matched_signals']}`")
            st.link_button("View Original Posting ↗", chosen_row["url"], use_container_width=True)
        with c_right:
            pitch_text = build_md_pitch(chosen_row)
            st.text_area("Copy-ready outreach draft:", value=pitch_text, height=270)


if __name__ == "__main__":
    main()
