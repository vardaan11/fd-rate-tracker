import hashlib
import re
import httpx
from bs4 import BeautifulSoup
from markdownify import markdownify as md
from playwright.sync_api import sync_playwright

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
}

def clean_html_to_markdown(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "svg", "iframe"]):
        tag.decompose()
    # Keep primarily tables + nearby headings/notes to maximize signal-to-noise
    text_md = md(str(soup), heading_style="ATX")
    # Collapse excessive whitespace for deterministic hashing
    return re.sub(r"\n{3,}", "\n\n", text_md).strip()

def fetch_page_markdown(url: str, mode: str) -> str:
    if mode == "httpx":
        with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=30.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            return clean_html_to_markdown(resp.text)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(user_agent=HEADERS["User-Agent"], locale="en-IN")
        page = context.new_page()
        page.goto(url, wait_until="networkidle", timeout=45000)
        page.wait_for_timeout(2500)  # Let AEM/Liferay tables settle
        html = page.content()
        browser.close()
        return clean_html_to_markdown(html)

def compute_rate_hash(markdown_text: str) -> str:
    # Hash only lines containing digits/% or 'w.e.f' so unrelated copy edits don't trigger re-scrapes
    rate_lines = [
        line.strip()
        for line in markdown_text.splitlines()
        if re.search(r"(\d+\.\d{1,2}|w\.e\.f|days|year|month|crore)", line, re.IGNORECASE)
    ]
    return hashlib.sha256("\n".join(rate_lines).encode("utf-8")).hexdigest()
