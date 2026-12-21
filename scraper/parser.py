import os
from google import genai
from google.genai import types
from scraper.models import BankRateSnapshot

def parse_rates_with_llm(bank_code: str, bank_cfg: dict, markdown_text: str) -> BankRateSnapshot:
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    model_name = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")

    prompt = f"""
    Extract the retail Domestic Fixed Deposit (FD) interest rate table for {bank_cfg['name']} ({bank_code}).
    Source URL: {bank_cfg['url']}

    Bank-specific rules:
    {bank_cfg['hints']}

    Normalization rules:
    - Convert tenures to exact integer days (1 year = 365 days; "less than 1 year" = 364 days; "1 year 1 day" = 366 days).
    - Keep numeric percentages as floats (e.g., 6.75, not "6.75%").
    - Extract the 'effective_date' (w.e.f.) as YYYY-MM-DD if present.
    - Set is_special_scheme=true for exact-day special tenures (e.g., 400 days, 444 days, 555 days, 680 days, 777 days).)

    Page Markdown:
    {markdown_text[:60000]}
    """

    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=BankRateSnapshot,
        ),
    )
    return BankRateSnapshot.model_validate_json(response.text)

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
