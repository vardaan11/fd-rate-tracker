def fetch_page_markdown(url: str, mode: str) -> str:
    if mode == "httpx":
        with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=25.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            return clean_html_to_markdown(resp.text)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        try:
            context = browser.new_context(user_agent=HEADERS["User-Agent"], locale="en-IN")
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_selector("table", timeout=12000)
            except PlaywrightTimeout:
                try:
                    page.wait_for_load_state("networkidle", timeout=8000)
                except PlaywrightTimeout:
                    pass
            page.wait_for_timeout(2000)
            html = page.content()
        finally:
            browser.close()
        return clean_html_to_markdown(html)
