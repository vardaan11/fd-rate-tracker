import os
import time
from google import genai
from google.genai import errors, types
from scraper.models import BankRateSnapshot

FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
]


def parse_rates_with_llm(bank_code: str, bank_cfg: dict, markdown_text: str) -> BankRateSnapshot:
    client = genai.Client(
        api_key=os.environ["GEMINI_API_KEY"],
        http_options=types.HttpOptions(
            timeout=45_000,  # 45s hard cap per request (milliseconds)
            retry_options=types.HttpRetryOptions(
                attempts=2,
                initial_delay=2.0,
                max_delay=10.0,
            ),
        ),
    )
    primary = os.environ.get("GEMINI_MODEL", FALLBACK_MODELS[0])
    models_to_try = [primary] + [m for m in FALLBACK_MODELS if m != primary]

    prompt = f"""
    Extract the retail Domestic Fixed Deposit (FD) interest rate table for {bank_cfg['name']} ({bank_code}).
    Source URL: {bank_cfg['url']}

    CRITICAL ACCURACY RULES:
    - Extract ONLY numbers explicitly visible in the Page Markdown below.
    - NEVER use prior knowledge, training data, or memory to fill in missing rows or rates.
    - If a complete FD interest rate table is NOT visible in the Page Markdown, return an empty "rates": [] list.
    - Skip any row whose callable rate is blank, "N/A", or "NO Slab".

    Bank-specific rules:
    {bank_cfg['hints']}

    Normalization rules:
    - Convert tenures to exact integer days (1 year = 365 days; "less than 1 year" = 364 days; "1 year 1 day" = 366 days).
    - Keep numeric percentages as floats (e.g., 6.75, not "6.75%").
    - Extract the 'effective_date' (w.e.f.) as YYYY-MM-DD if present.
    - Set is_special_scheme=true for exact-day special tenures (e.g., 400 days, 444 days, 555 days, 680 days, 777 days).

    Page Markdown:
    {markdown_text[:60000]}
    """

    last_err = None
    response = None
    used_model = None

    for model_name in models_to_try:
        try:
            print(f"[{bank_code}] Parsing with {model_name} ({len(markdown_text):,} chars)...", flush=True)
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=BankRateSnapshot,
                ),
            )
            used_model = model_name
            break
        except errors.APIError as exc:
            last_err = exc
            if exc.code in (404, 429, 500, 503, 504):
                print(f"[{bank_code}] {model_name} failed ({exc.code}); switching model...", flush=True)
                time.sleep(2)
                continue
            raise
        except Exception as exc:
            last_err = exc
            print(f"[{bank_code}] {model_name} timed out / errored ({exc}); switching model...", flush=True)
            time.sleep(2)

    if response is None:
        raise last_err

    print(f"[{bank_code}] Received response from {used_model}", flush=True)
    snapshot = BankRateSnapshot.model_validate_json(response.text)

    if len(snapshot.rates) < 6:
        raise ValueError(
            f"Only {len(snapshot.rates)} tenure rows found in page markdown — "
            "rate table likely missing, hidden behind a tab, or clipped."
        )

    return snapshot


def passes_diff_guardrail(old_snapshot: dict | None, new_snapshot: BankRateSnapshot) -> tuple[bool, str]:
    if not old_snapshot:
        return True, "Initial baseline snapshot"

    old_count = len(old_snapshot.get("rates", []))
    new_count = len(new_snapshot.rates)
    if old_count > 0 and new_count < old_count * 0.6:
        return False, f"Row count dropped suspiciously: {old_count} -> {new_count}"

    old_max = max(r["general_rate"] for r in old_snapshot["rates"])
    new_max = max(r.general_rate for r in new_snapshot.rates)
    if abs(new_max - old_max) > 1.25:
        return False, f"Peak rate jumped >1.25% overnight: {old_max}% -> {new_max}%"

    return True, "OK"
