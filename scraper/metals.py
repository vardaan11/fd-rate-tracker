import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

DATA_FILE = Path("data/metals.json")
TROY_OZ_GRAMS = 31.1034768
# Approximate India landed factor over international spot (~6% customs + 3% GST)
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
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def normalize_gold_per_gram(val: float | None) -> float | None:
    if not val or val <= 0:
        return None
    # IBJA quotes Gold per 10 grams (e.g. 123540 -> 12354.0 / g)
    if 40_000 <= val <= 350_000:
        val = val / 10.0
    if 4_000 <= val <= 35_000:
        return round(val, 2)
    return None


def normalize_silver_per_gram(val: float | None) -> float | None:
    if not val or val <= 0:
        return None
    # IBJA quotes Silver per 1 kg (e.g. 145000 -> 145.0 / g)
    if 40_000 <= val <= 600_000:
        val = val / 1000.0
    elif 400 <= val <= 6_000:
        val = val / 10.0
    if 40 <= val <= 600:
        return round(val, 2)
    return None


def fetch_ibja_rates() -> dict | None:
    urls = ["https://ibjarates.com/", "https://www.ibjarates.com/"]
    for url in urls:
        try:
            with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=20.0) as client:
                resp = client.get(url)
                resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")

            # Strategy A: Known IBJA ASP.NET label IDs (prefer PM, fallback to AM)
            def pick_by_ids(ids: list[str]) -> float | None:
                for el_id in ids:
                    el = soup.find(id=re.compile(el_id, re.IGNORECASE))
                    if el:
                        n = parse_number(el.get_text(strip=True))
                        if n and n > 0:
                            return n
                return None

            g24 = normalize_gold_per_gram(pick_by_ids(["lblGold999_PM", "lblGold999_AM", "GoldRatesCompare999"]))
            g22 = normalize_gold_per_gram(pick_by_ids(["lblGold916_PM", "lblGold916_AM", "GoldRatesCompare916"]))
            g18 = normalize_gold_per_gram(pick_by_ids(["lblGold750_PM", "lblGold750_AM", "GoldRatesCompare750"]))
            s999 = normalize_silver_per_gram(pick_by_ids(["lblSilver999_PM", "lblSilver999_AM", "SilverRatesCompare999"]))

            # Strategy B: Scan table rows if IDs changed
            if not (g24 and s999):
                for tr in soup.find_all("tr"):
                    cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
                    row_txt = " ".join(cells).lower()
                    nums = [parse_number(c) for c in cells[1:]]
                    nums = [n for n in nums if n and n > 0]
                    if not nums:
                        continue
                    latest = nums[-1]
                    if "999" in row_txt and "silver" in row_txt and not s999:
                        s999 = normalize_silver_per_gram(latest)
                    elif "999" in row_txt and "gold" in row_txt and not g24:
                        g24 = normalize_gold_per_gram(latest)
                    elif "916" in row_txt and not g22:
                        g22 = normalize_gold_per_gram(latest)
                    elif "750" in row_txt and not g18:
                        g18 = normalize_gold_per_gram(latest)

            if g24 and s999:
                return {
                    "asOf": datetime.now(timezone.utc).isoformat(),
                    "source": "IBJA Benchmark (Indicative INR/g, excl. GST)",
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
        except Exception as exc:
            print(f"[METALS] IBJA fetch attempt failed ({url}): {exc}", flush=True)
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
            "source": "International Spot + FX + Est. Indian Duty/GST (Fallback)",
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
        f"Gold 24K: ₹{payload['goldPerGram']['24K']}/g | Silver 999: ₹{payload['silverPerGram']['999']}/g",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
