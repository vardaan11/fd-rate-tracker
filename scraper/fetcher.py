import hashlib
import re
import httpx
from bs4 import BeautifulSoup
from markdownify import markdownify as md
from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
}


def clean_html_to_markdown(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    # Do NOT strip <form> — Indian bank portals wrap rate tables inside <form>
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "svg", "iframe"]):
        tag.decompose()
    text_md = md(str(soup), heading_style="ATX", strip=["a", "img"])
    return re.sub(r"\n{3,}", "\n\n", text_md).strip()


def fetch_page_markdown(url: str, mode: str, click_steps: list[str] | None = None) -> str:
    if mode == "httpx":
        with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=25.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            return clean_html_to_markdown(resp.text)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        try:
            context = browser.new_context(
                user_agent=HEADERS["User-Agent"],
                locale="en-IN",
                viewport={"width": 1366, "height": 900},
            )
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_selector("table", timeout=12000)
            except PlaywrightTimeout:
                try:
                    page.wait_for_load_state("networkidle", timeout=8000)
                except PlaywrightTimeout:
                    pass
            page.wait_for_timeout(1500)

            for label in (click_steps or []):
                try:
                    target = page.get_by_text(label, exact=False).first
                    target.wait_for(state="visible", timeout=8000)
                    target.scroll_into_view_if_needed()
                    try:
                        target.click(timeout=5000)
                    except Exception:
                        target.click(force=True, timeout=5000)
                    print(f"  -> Clicked '{label}'", flush=True)
                    page.wait_for_timeout(2500)
                except Exception as exc:
                    print(f"  -> [warn] Could not click '{label}': {exc}", flush=True)

            html = page.content()
        finally:
            browser.close()
        return clean_html_to_markdown(html)


def compute_rate_hash(markdown_text: str) -> str:
    rate_lines = [
        line.strip()
        for line in markdown_text.splitlines()
        if re.search(r"(\d+\.\d{1,2}|w\.e\.f|days|year|month|crore)", line, re.IGNORECASE)
    ]
    return hashlib.sha256("\n".join(rate_lines).encode("utf-8")).hexdigest()
