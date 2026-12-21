import argparse
import json
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

from config.banks import BANKS
from scraper.fetcher import compute_rate_hash, fetch_page_markdown
from scraper.parser import parse_rates_with_llm, passes_diff_guardrail

DATA_DIR = Path("data")
QUARANTINE_DIR = DATA_DIR / "quarantine"
DEBUG_DIR = Path("debug")
RATES_FILE = DATA_DIR / "fd_rates.json"
HASHES_FILE = DATA_DIR / "hashes.json"


def load_json(path: Path, default: dict) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(path)


def fetch_with_fallback(bank_cfg: dict) -> tuple[str, str]:
    urls = [bank_cfg["url"]]
    if bank_cfg.get("fallback_url"):
        urls.append(bank_cfg["fallback_url"])

    last_err = None
    for url in urls:
        try:
            md_text = fetch_page_markdown(url, bank_cfg["fetch_mode"])
            if len(md_text) > 500:
                return md_text, url
            last_err = RuntimeError(f"Suspiciously short response ({len(md_text)} chars) from {url}")
        except Exception as exc:
            last_err = exc
    raise last_err


def save_quarantine(bank_code: str, reason: str, markdown_text: str, extra: dict | None = None) -> None:
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_file = QUARANTINE_DIR / f"{bank_code}_{stamp}.json"
    payload = {
        "bank_code": bank_code,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "reason": reason,
        "extra": extra or {},
        "markdown_preview": markdown_text[:15000],
    }
    out_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="FD Rate Scraper Pipeline")
    parser.add_argument("--probe", action="store_true", help="Fetch only and save cleaned Markdown to debug/ (no LLM)")
    parser.add_argument("--force", action="store_true", help="Ignore hash cache and force re-parse")
    parser.add_argument("--bank", nargs="+", choices=list(BANKS.keys()), help="Run only for specific bank codes")
    args = parser.parse_args()

    target_banks = args.bank or list(BANKS.keys())
    now_iso = datetime.now(timezone.utc).isoformat()

    rates_doc = load_json(RATES_FILE, {"last_checked_at": None, "banks": {}})
    hashes_doc = load_json(HASHES_FILE, {})

    summary = []
    had_failures = False

    for code in target_banks:
        cfg = BANKS[code]
        print(f"\n[{code}] Fetching via {cfg['fetch_mode']} -> {cfg['url']}")
        try:
            md_text, used_url = fetch_with_fallback(cfg)
        except Exception as exc:
            had_failures = True
            msg = f"FETCH_FAILED: {exc}"
            print(f"[{code}] {msg}")
            save_quarantine(code, msg, "", {"traceback": traceback.format_exc()})
            summary.append((code, "FETCH_FAILED", str(exc)))
            continue

        if args.probe:
            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            out_md = DEBUG_DIR / f"{code}.md"
            out_md.write_text(md_text, encoding="utf-8")
            has_pct = "%" in md_text or "w.e.f" in md_text.lower()
            print(f"[{code}] PROBE OK ({len(md_text):,} chars, rate_signals={has_pct}) -> {out_md}")
            summary.append((code, "PROBE_OK", f"{len(md_text):,} chars"))
            continue

        new_hash = compute_rate_hash(md_text)
        old_hash = hashes_doc.get(code)
        old_snapshot = rates_doc["banks"].get(code)

        if not args.force and old_snapshot and new_hash == old_hash:
            print(f"[{code}] UNCHANGED (hash match) — skipping parse.")
            summary.append((code, "UNCHANGED", f"{len(old_snapshot.get('rates', []))} tenures"))
            continue

        try:
            cfg_with_url = {**cfg, "url": used_url}
            snapshot = parse_rates_with_llm(code, cfg_with_url, md_text)
            ok, reason = passes_diff_guardrail(old_snapshot, snapshot)

            if not ok:
                had_failures = True
                print(f"[{code}] QUARANTINED: {reason}")
                save_quarantine(code, reason, md_text, {"candidate": snapshot.model_dump(mode="json")})
                summary.append((code, "QUARANTINED", reason))
                continue

            rates_doc["banks"][code] = snapshot.model_dump(mode="json")
            hashes_doc[code] = new_hash
            print(f"[{code}] UPDATED ({len(snapshot.rates)} tenures, w.e.f. {snapshot.effective_date})")
            summary.append((code, "UPDATED", f"{len(snapshot.rates)} tenures | w.e.f. {snapshot.effective_date}"))

        except Exception as exc:
            had_failures = True
            msg = f"PARSE_OR_VALIDATION_FAILED: {exc}"
            print(f"[{code}] {msg}")
            save_quarantine(code, msg, md_text, {"traceback": traceback.format_exc()})
            summary.append((code, "FAILED", str(exc)))

    if not args.probe:
        rates_doc["last_checked_at"] = now_iso
        save_json_atomic(RATES_FILE, rates_doc)
        save_json_atomic(HASHES_FILE, hashes_doc)

    print("\n=== RUN SUMMARY ===")
    for code, status, detail in summary:
        print(f"  {code:<6} | {status:<12} | {detail}")

    # Return 0 even on single-bank quarantine so valid updates for other banks still commit cleanly
    return 0 if summary and not (len(summary) == 1 and had_failures) else 0


if __name__ == "__main__":
    sys.exit(main())
