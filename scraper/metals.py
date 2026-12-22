import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

DATA_FILE = Path("data/metals.json")
TROY_OZ_GRAMS = 31.1034768
INDIA_LANDED_FACTOR = 1.0918

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
}


def parse_number(text: str) -> float | None:
    cleaned = re.sub(r"[^\d.]", "", text or "")
    if not cleaned or cleaned.count(".") > 1:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def normalize_gold_per_gram(val: float | None) -> float | None:
    if not val or val <= 0:
        return None
    if 30_000 <= val <= 400_000:
        val = val / 10.0  # IBJA quotes Gold per 10g
    if 3_000 <= val <= 40_000:
        return round(val, 2)
    return None


def normalize_silver_per_gram(val: float | None) -> float | None:
    if not val or val <= 0:
        return None
    if 30_000 <= val <= 800_000:
        val = val / 1000.0  # IBJA quotes Silver per 1kg
    elif 300 <= val <= 8_000:
        val = val / 10.0
    if 30 <= val <= 800:
        return round(val, 2)
    return None


def extract_table_grid(table) -> list[list[str]]:
    grid = []
    for tr in table.find_all("tr"):
        row = []
        for cell in tr.find_all(["th", "td"]):
            txt = cell.get_text(" ", strip=True)
            try:
                colspan = max(1, int(cell.get("colspan", 1) or 1))
            except ValueError:
                colspan = 1
            row.extend([txt] * colspan)
        if any(row):
            grid.append(row)
    return grid


def parse_ibja_soup(soup: BeautifulSoup) -> dict | None:
    # Strategy A: Column-based table (Date | 999 | 995 | 916 | 750 | 585 | Silver 999 | Platinum 999)
    for table in soup.find_all("table"):
        grid = extract_table_grid(table)
        if len(grid) < 2:
            continue

        # Header rows sit at the top before numeric rate rows (>= 10,000) begin
        header_rows = []
        data_start = 0
        for idx, row in enumerate(grid[:4]):
            big_nums = [n for c in row if (n := parse_number(c)) and n >= 10_000]
            if big_nums:
                data_start = idx
                break
            header_rows.append(row)
            data_start = idx + 1

        if not header_rows or data_start >= len(grid):
            continue

        max_cols = max(len(r) for r in header_rows)
        col_headers = [
            " ".join(r[c] for r in header_rows if c < len(r)).lower()
            for c in range(max_cols)
        ]

        g24_cols = [c for c, h in enumerate(col_headers) if "999" in h and "silver" not in h and "platinum" not in h]
        g22_cols = [c for c, h in enumerate(col_headers) if "916" in h or "22k" in h or "22 kt" in h]
        g18_cols = [c for c, h in enumerate(col_headers) if "750" in h or "18k" in h or "18 kt" in h]
        s999_cols = [c for c, h in enumerate(col_headers) if "silver" in h]

        if not (g24_cols and s999_cols):
            continue

        def pick_col(row: list[str], cols: list[int], normalizer) -> float | None:
            # Prefer PM column if both AM & PM exist, else scan left-to-right
            ordered = sorted(cols, key=lambda c: (0 if "pm" in col_headers[c] else 1, c))
            for c in ordered:
                if c < len(row):
                    val = normalizer(parse_number(row[c]))
                    if val:
                        return val
            return None

        for row in grid[data_start:]:
            g24 = pick_col(row, g24_cols, normalize_gold_per_gram)
            s999 = pick_col(row, s999_cols, normalize_silver_per_gram)
            if g24 and s999:
                g22 = pick_col(row, g22_cols, normalize_gold_per_gram)
                g18 = pick_col(row, g18_cols, normalize_gold_per_gram)
                rate_date = row[0] if row and re.search(r"\d{1,2}[-/]\w{2,3}[-/]\d{2,4}", row[0]) else ""
                return {
                    "asOf": datetime.now(timezone.utc).isoformat(),
                    "rateDate": rate_date,
                    "source": "IBJA Official Benchmark (excl. GST)",
                    "goldPerGram": {
                        "24K": g24,
                        "22K": g22 or round(g24 * 0.916, 2),
                        "18K": g18 or round(g24 * 0.75, 2),
                    },
                    "silverPerGram": {
                        "999": s999,
                        "925": round(s999 * 0.925, 2),
                    },
                }

    # Strategy B: Known ASP.NET span/label IDs (PM preferred, AM fallback)
    def pick_by_ids(ids: list[str], normalizer) -> float | None:
        for el_id in ids:
            el = soup.find(id=re.compile(el_id, re.IGNORECASE))
            if el:
                val = normalizer(parse_number(el.get_text(strip=True)))
                if val:
                    return val
        return None

    g24 = pick_by_ids(["lblGold999_PM", "lblGold999_AM", "GoldRatesCompare999"], normalize_gold_per_gram)
    s999 = pick_by_ids(["lblSilver999_PM", "lblSilver999_AM", "SilverRatesCompare999"], normalize_silver_per_gram)
    if g24 and s999:
        g22 = pick_by_ids(["lblGold916_PM", "lblGold916_AM", "GoldRatesCompare916"], normalize_gold_per_gram)
        g18 = pick_by_ids(["lblGold750_PM", "lblGold750_AM", "GoldRatesCompare750"], normalize_gold_per_gram)
        return {
            "asOf": datetime.now(timezone.utc).isoformat(),
            "source": "IBJA Official Benchmark (excl. GST)",
            "goldPerGram": {
                "24K": g24,
                "22K": g22 or round(g24 * 0.916, 2),
                "18K": g18 or round(g24 * 0.75, 2),
            },
            "silverPerGram": {
                "999": s999,
                "925": round(s999 * 0.925, 2),
            },
        }

    return None


def fetch_ibja_rates() -> dict | None:
    urls = ["https://ibjarates.com/", "https://www.ibjarates.com/"]

    # 1. Fast httpx attempt
    for url in urls:
        try:
            with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=20.0) as client:
                resp = client.get(url)
                resp.raise_for_status()
            parsed = parse_ibja_soup(BeautifulSoup(resp.text, "html.parser"))
            if parsed:
                return parsed
            print(f"[METALS] IBJA httpx loaded ({len(resp.text)} chars) but no rate table matched.", flush=True)
        except Exception as exc:
            print(f"[METALS] IBJA httpx failed ({url}): {exc}", flush=True)

    # 2. Playwright fallback (handles JS-rendered tables or strict TLS/WAF)
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
            try:
                context = browser.new_context(user_agent=HEADERS["User-Agent"], locale="en-IN")
                page = context.new_page()
                page.goto(urls[0], wait_until="domcontentloaded", timeout=30000)
                try:
                    page.wait_for_selector("table", timeout=10000)
                except Exception:
                    pass
                page.wait_for_timeout(2000)
                html = page.content()
            finally:
                browser.close()

        parsed = parse_ibja_soup(BeautifulSoup(html, "html.parser"))
        if parsed:
            return parsed
        print(f"[METALS] IBJA Playwright loaded ({len(html)} chars) but no rate table matched.", flush=True)
    except Exception as exc:
        print(f"[METALS] IBJA Playwright fallback failed: {exc}", flush=True)

    return None


def fetch_yahoo_spot_fallback() -> dict | None:
    def get_price(symbol: str) -> float:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=5d&interval=1d"
        with httpx.Client(headers=HEADERS, timeout=20.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            meta = resp.json()["chart"]["result"][0]["meta"]
            return float(meta["regularMarketPrice"])

    try:
        gold_usd_oz = get_price("GC=F")
        silver_usd_oz = get_price("SI=F")
        usd_inr = get_price("INR=X")

        g24 = normalize_gold_per_gram((gold_usd_oz / TROY_OZ_GRAMS) * usd_inr * INDIA_LANDED_FACTOR)
        s999 = normalize_silver_per_gram((silver_usd_oz / TROY_OZ_GRAMS) * usd_inr * INDIA_LANDED_FACTOR)
        if not (g24 and s999):
            return None

        return {
            "asOf": datetime.now(timezone.utc).isoformat(),
            "source": "Spot + FX + Est. Indian Duty/GST (Fallback)",
            "goldPerGram": {
                "24K": g24,
                "22K": round(g24 * 0.916, 2),
                "18K": round(g24 * 0.75, 2),
            },
            "silverPerGram": {
                "999": s999,
                "925": round(s999 * 0.925, 2),
            },
        }
    except Exception as exc:
        print(f"[METALS] Yahoo fallback failed: {exc}", flush=True)
        return None


def main() -> int:
    print("\n[METALS] Fetching Gold & Silver INR/g rates...", flush=True)
    payload = fetch_ibja_rates() or fetch_yahoo_spot_fallback()
    if not payload:
        print("[METALS] All sources failed; keeping previous data/metals.json intact.", flush=True)
        return 0

    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)
    print(
        f"[METALS] UPDATED ({payload['source']}) -> "
        f"Gold 24K: ₹{payload['goldPerGram']['24K']}/g | "
        f"Gold 22K: ₹{payload['goldPerGram']['22K']}/g | "
        f"Silver 999: ₹{payload['silverPerGram']['999']}/g",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
