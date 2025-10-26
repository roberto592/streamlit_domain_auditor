
# app.py — Domain Outreach Auditor (Streamlit)
import re, time, csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import StringIO
from urllib.parse import urlparse, urljoin
import requests
from bs4 import BeautifulSoup
import streamlit as st

USER_AGENT = "DomainAuditor/0.9 (+contact: your-email@example.com)"
HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}

EMAIL_REGEX = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
CONTACT_KEYWORDS = ["contact", "contact us", "about", "editor", "pitch", "media", "press", "submit", "guidelines"]
GUESTPOST_KEYWORDS = ["write for us", "guest post", "guest blogging", "submit an article", "become a contributor", "submission guidelines", "contribute"]
DEFAULT_EXCLUDES = ["facebook.com","pinterest.com","linkedin.com","instagram.com","twitter.com","t.co","youtube.com","medium.com","reddit.com","quora.com"]

def normalize_domain(d: str) -> str:
    d = (d or "").strip().lower()
    if d.startswith("http://") or d.startswith("https://"):
        netloc = urlparse(d).netloc
    else:
        netloc = d.split("/")[0]
    netloc = netloc.lstrip("www.")
    return netloc

def to_url(domain: str) -> str:
    return "https://" + domain

def fetch(url: str, timeout: float = 12.0):
    try:
        return requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
    except requests.RequestException:
        return None

def extract_emails(text: str):
    return sorted(set(m.group(0) for m in EMAIL_REGEX.finditer(text or "")))

def extract_links(soup: BeautifulSoup, base_url: str):
    links = []
    for a in soup.find_all("a", href=True):
        href = a.get("href")
        full = urljoin(base_url, href)
        text = (a.get_text() or "").strip()
        links.append((text, full))
    return links

def filter_internal_links(links, root_domain):
    out = []
    for text, url in links:
        netloc = urlparse(url).netloc.lower()
        if netloc.endswith(root_domain):
            out.append((text, url))
    return out

def looks_like_contact(text: str) -> bool:
    t = (text or "").strip().lower()
    return any(kw in t for kw in CONTACT_KEYWORDS)

def looks_like_guestpost(text: str) -> bool:
    t = (text or "").strip().lower()
    return any(kw in t for kw in GUESTPOST_KEYWORDS)

def score_signals(num_gp_terms:int, num_contact_pages:int, has_email:bool) -> int:
    score = 0
    score += num_gp_terms * 3
    score += num_contact_pages * 2
    score += 2 if has_email else 0
    return score

def process_domain(domain: str, timeout: float = 12.0, max_follow_pages: int = 5):
    domain = normalize_domain(domain)
    if not domain:
        return None
    home = to_url(domain)
    resp = fetch(home, timeout=timeout)
    if (not resp) or (resp and resp.status_code >= 400):
        http_url = "http://" + domain
        resp = fetch(http_url, timeout=timeout)
        home = http_url if (resp and resp.status_code < 400) else home

    status = resp.status_code if resp else None
    text = resp.text if (resp and resp.ok) else ""
    soup = BeautifulSoup(text, "html.parser") if text else None

    emails = extract_emails(text)
    links = extract_links(soup, home) if soup else []
    internal = filter_internal_links(links, domain)

    contact_pages = []
    gp_pages = []
    for txt, url in internal:
        low = f"{txt} {url}".lower()
        if looks_like_contact(low):
            contact_pages.append(url)
        if looks_like_guestpost(low):
            gp_pages.append(url)

    candidate_urls = list(dict.fromkeys(contact_pages + gp_pages))[:max_follow_pages]
    extra_emails = set()
    gp_terms_found = 0
    for u in candidate_urls:
        r2 = fetch(u, timeout=timeout)
        if r2 and r2.ok:
            t2 = r2.text or ""
            extra_emails.update(extract_emails(t2))
            low = t2.lower()
            for term in GUESTPOST_KEYWORDS:
                if term in low:
                    gp_terms_found += 1

    all_emails = sorted(set(emails) | extra_emails)
    score = score_signals(gp_terms_found, len(contact_pages), bool(all_emails))

    return {
        "domain": domain,
        "homepage_url": home,
        "status": status,
        "emails": ";".join(all_emails[:10]),
        "contact_pages": ";".join(list(dict.fromkeys(contact_pages))[:10]),
        "guestpost_pages": ";".join(list(dict.fromkeys(gp_pages))[:10]),
        "signals_found": gp_terms_found,
        "score": score,
    }

def parse_input_domains(text_input: str, uploaded_csv):
    domains = []
    if text_input:
        for line in text_input.splitlines():
            line = line.strip()
            if not line: 
                continue
            domains.append(line)
    if uploaded_csv is not None:
        try:
            data = uploaded_csv.read().decode("utf-8", errors="ignore")
            reader = csv.DictReader(StringIO(data))
            if "domain" in (reader.fieldnames or []):
                for row in reader:
                    d = (row.get("domain") or "").strip()
                    if d: domains.append(d)
            else:
                uploaded_csv.seek(0)
                lines = uploaded_csv.read().decode("utf-8", errors="ignore").splitlines()
                for ln in lines:
                    ln = ln.strip()
                    if ln and not ln.lower().startswith("domain"):
                        domains.append(ln.split(",")[0])
        except Exception:
            pass
    norm, seen = [], set()
    for d in domains:
        nd = normalize_domain(d)
        if nd and nd not in seen:
            seen.add(nd)
            norm.append(nd)
    return norm

st.set_page_config(page_title="Domain Outreach Auditor", page_icon="🕵️", layout="centered")
st.title("🕵️ Domain Outreach Auditor")
st.caption("Paste or upload domains. The app finds emails, contact pages, and 'write for us' signals, then scores each domain.")

with st.sidebar:
    st.subheader("Input")
    txt = st.text_area("Paste domains (one per line)", height=200, placeholder="example.com\nsite.org\nblog.example.com")
    csv_file = st.file_uploader("Or upload CSV (column: domain)", type=["csv"])
    st.subheader("Settings")
    concurrency = st.slider("Concurrency (workers)", 1, 32, 12, 1, help="Higher is faster but can hit rate limits.")
    timeout = st.slider("Request timeout (seconds)", 4.0, 30.0, 12.0, 1.0)
    max_follow = st.slider("Max pages to follow per domain", 0, 10, 5, 1)
    only_tlds = st.checkbox("Only include .com/.org", value=True)
    exclude_csv = st.text_input("Exclude domains (comma-separated)", ",".join(DEFAULT_EXCLUDES))
    run = st.button("Run audit")

def allowed_tld(d:str) -> bool:
    if not only_tlds:
        return True
    return d.endswith(".com") or d.endswith(".org")

def excluded(d:str, excludes:set[str]) -> bool:
    return any(ex in d for ex in excludes)

if run:
    domains = parse_input_domains(txt, csv_file)
    st.info(f"Loaded {len(domains)} domains.")
    if not domains:
        st.warning("Please paste domains or upload a CSV.")
    else:
        excludes = set([e.strip().lower() for e in exclude_csv.split(",") if e.strip()])
        domains = [d for d in domains if allowed_tld(d) and not excluded(d, excludes)]
        st.write(f"Auditing {len(domains)} domains after filters...")

        progress = st.progress(0)
        status = st.empty()
        rows = []
        total = len(domains)
        done = 0

        def worker(d):
            try:
                return process_domain(d, timeout=timeout, max_follow_pages=max_follow)
            except Exception:
                return {"domain": d, "homepage_url": "", "status": None, "emails": "", "contact_pages": "", "guestpost_pages": "", "signals_found": 0, "score": 0}

        with ThreadPoolExecutor(max_workers=concurrency) as ex:
            futures = {ex.submit(worker, d): d for d in domains}
            for fut in as_completed(futures):
                res = fut.result()
                if res:
                    rows.append(res)
                done += 1
                status.write(f"Processed {done}/{total}")
                progress.progress(int(done / max(1, total) * 100))

        rows.sort(key=lambda r: (-r.get("score", 0), r.get("domain", "")))
        st.success(f"Done! Audited {len(rows)} domains.")
        st.dataframe(rows, use_container_width=True)

        output = StringIO()
        writer = csv.DictWriter(output, fieldnames=["domain","homepage_url","status","emails","contact_pages","guestpost_pages","signals_found","score"])
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
        st.download_button("Download CSV", output.getvalue().encode("utf-8"), file_name="domain_audit.csv", mime="text/csv")
