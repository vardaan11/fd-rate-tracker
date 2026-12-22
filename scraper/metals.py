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
    # Priority 1: Today's live vertical table (Purity | AM | PM)
    for table in soup.find_all("table"):
        grid = extract_table_grid(table)
        if len(grid) < 4:
            continue
        header = [c.lower() for c in grid[0]]
        am_idx = next((i for i, h in enumerate(header) if h == "am" or "am" in h.split()), None)
        pm_idx = next((i for i, h in enumerate(header) if h == "pm" or "pm" in h.split()), None)
        if am_idx is None and pm_idx is None:
            continue

        g24 = g22 = g18 = s999 = None
        used_pm = False

        def pick_am_pm(row: list[str], normalizer) -> float | None:
            nonlocal used_pm
            if pm_idx is not None and pm_idx < len(row):
                v = normalizer(parse_number(row[pm_idx]))
                if v:
                    used_pm = True
                    return v
            if am_idx is not None and am_idx < len(row):
                v = normalizer(parse_number(row[am_idx]))
                if v:
                    return v
            return None

        for row in grid[1:]:
            label = (row[0] if row else "").lower()
            if "gold" in label and "999" in label:
                g24 = pick_am_pm(row, normalize_gold_per_gram)
            elif "gold" in label and "916" in label:
                g22 = pick_am_pm(row, normalize_gold_per_gram)
            elif "gold" in label and "750" in label:
                g18 = pick_am_pm(row, normalize_gold_per_gram)
            elif "silver" in label and "999" in label:
                s999 = pick_am_pm(row, normalize_silver_per_gram)

        if g24 and s999:
            session = "PM" if used_pm else "AM"
            return {
                "asOf": datetime.now(timezone.utc).isoformat(),
                "rateDate": datetime.now(timezone.utc).strftime("%d/%m/%Y"),
                "source": f"IBJA Official {session} Benchmark (excl. GST)",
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

    # Priority 2: Known ASP.NET span/label IDs (PM preferred, AM fallback)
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
            "rateDate": "",
            "source": "IBJA Official Live Benchmark (excl. GST)",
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

    # Priority 3: Horizontal "Previous Dates Rate" table (weekend/holiday fallback)
    for table in soup.find_all("table"):
        grid = extract_table_grid(table)
        if len(grid) < 2:
            continue
        header_rows = []
        data_start = 0
        for idx, row in enumerate(grid[:4]):
            if any((n := parse_number(c)) and n >= 10_000 for c in row):
                data_start = idx
                break
            header_rows.append(row)
            data_start = idx + 1
        if not header_rows or data_start >= len(grid):
            continue
        max_cols = max(len(r) for r in header_rows)
        col_headers = [" ".join(r[c] for r in header_rows if c < len(r)).lower() for c in range(max_cols)]
        g24_cols = [c for c, h in enumerate(col_headers) if "999" in h and "silver" not in h and "platinum" not in h]
        g22_cols = [c for c, h in enumerate(col_headers) if "916" in h]
        g18_cols = [c for c, h in enumerate(col_headers) if "750" in h]
        s999_cols = [c for c, h in enumerate(col_headers) if "silver" in h]
        if not (g24_cols and s999_cols):
            continue
        for row in grid[data_start:]:
            g24 = next((normalize_gold_per_gram(parse_number(row[c])) for c in g24_cols if c < len(row) and normalize_gold_per_gram(parse_number(row[c]))), None)
            s999 = next((normalize_silver_per_gram(parse_number(row[c])) for c in s999_cols if c < len(row) and normalize_silver_per_gram(parse_number(row[c]))), None)
            if g24 and s999:
                g22 = next((normalize_gold_per_gram(parse_number(row[c])) for c in g22_cols if c < len(row) and normalize_gold_per_gram(parse_number(row[c]))), None)
                g18 = next((normalize_gold_per_gram(parse_number(row[c])) for c in g18_cols if c < len(row) and normalize_gold_per_gram(parse_number(row[c]))), None)
                rate_date = row[0] if row and re.search(r"\d{1,2}[-/]\w{2,3}[-/]\d{2,4}", row[0]) else ""
                return {
                    "asOf": datetime.now(timezone.utc).isoformat(),
                    "rateDate": rate_date,
                    "source": "IBJA Previous Close (excl. GST)",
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
    for url in urls:
        try:
            with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=20.0) as client:
                resp = client.get(url)
                resp.raise_for_status()
            parsed = parse_ibja_soup(BeautifulSoup(resp.text, "html.parser"))
            if parsed:
                return parsed
        except Exception as exc:
            print(f"[METALS] IBJA httpx failed ({url}): {exc}", flush=True)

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
        return parse_ibja_soup(BeautifulSoup(html, "html.parser"))
    except Exception as exc:
        print(f"[METALS] IBJA Playwright fallback failed: {exc}", flush=True)
    return None


def fetch_yahoo_spot_fallback() -> dict | None:
    def get_price(symbol: str) -> float:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=5d&interval=1d"
        with httpx.Client(headers=HEADERS, timeout=20.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            return float(resp.json()["chart"]["result"][0]["meta"]["regularMarketPrice"])

    try:
        g_oz, s_oz, fx = get_price("GC=F"), get_price("SI=F"), get_price("INR=X")
        g24 = normalize_gold_per_gram((g_oz / TROY_OZ_GRAMS) * fx * INDIA_LANDED_FACTOR)
        s999 = normalize_silver_per_gram((s_oz / TROY_OZ_GRAMS) * fx * INDIA_LANDED_FACTOR)
        if not (g24 and s999):
            return None
        return {
            "asOf": datetime.now(timezone.utc).isoformat(),
            "rateDate": "",
            "source": "Spot + FX Fallback",
            "goldPerGram": {"24K": g24, "22K": round(g24 * 0.916, 2), "18K": round(g24 * 0.75, 2)},
            "silverPerGram": {"999": s999, "925": round(s999 * 0.925, 2)},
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
