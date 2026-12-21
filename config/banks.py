BANKS = {
    "SBI": {
        "name": "State Bank of India",
        "url": "https://sbi.bank.in/web/interest-rates/deposit-rates/retail-domestic-term-deposits",
        "fallback_url": "https://sbi.bank.in/web/interest-rates/deposit-rates/retail-domestic-term-deposits",
        "fetch_mode": "playwright",
        "hints": (
            "Extract ONLY Domestic Retail Term Deposits (below Rs 3 Crore) callable rates. "
            "Include special tenure schemes explicitly stated in footnotes/notes (e.g., 444 days Amrit Vrishti, 777 days Sapta Nidhi) "
            "and check footnotes for SBI WeCare (senior 5-10 yr) or SBI Patrons (super senior +0.10%) if mentioned. "
            "Ignore Bulk Deposits (>= 3 Cr), NRE/NRO, and FCNR."
        ),
    },
    "HDFC": {
        "name": "HDFC Bank",
        "url": "https://www.hdfc.bank.in/fixed-deposit/fd-interest-rate",
        "fetch_mode": "playwright",
        "stop_before": ">=3 Crore",
        "hints": (
            "Extract ONLY Regular Domestic FD rates for deposits below Rs 3 Crore (callable). "
            "Ignore Non-Withdrawable FDs and slabs >= 3 Crore."
        ),
    },
    "ICICI": {
        "name": "ICICI Bank",
        "url": "https://www.icici.bank.in/personal-banking/deposits/fixed-deposit/fd-interest-rates",
        "fetch_mode": "playwright",
        "click_steps": ["Less than ₹3 Cr."],
        "stop_before": "## Fixed Deposit Calculator",
        "hints": (
            "Extract ONLY the 'Less than 3Cr' / 'Less than ₹3 Cr.' columns for General Citizen and Senior Citizen. "
            "Ignore '3Cr to less than 5Cr' and all bulk deposit columns."
        ),
    },
    "UBI": {
        "name": "Union Bank of India",
        "url": "https://www.unionbankofindia.bank.in/en/details/rate-of-interest",
        "fetch_mode": "httpx",
        "hints": (
            "Extract the 'Interest Rates - Domestic/NRO Term Deposit' table for Callable Deposits (< Rs. 3 Cr). "
            "IMPORTANT: This table only shows general rates; check the text below the table for the "
            "additional Senior Citizen (+0.50%) and Super Senior Citizen (+0.75%) spread and compute them explicitly. "
            "Skip any tenure row where the Callable rate says 'NO Slab' or is blank. "
            "Ignore Savings Bank rates and Non-Callable (>1 Cr) columns."
        ),
    },
    "PNB": {
        "name": "Punjab National Bank",
        "url": "https://pnb.bank.in/Interest-Rates-Deposit.html",
        "fetch_mode": "httpx",
        "hints": (
            "Extract ONLY the 'Domestic term deposits (Below Rs. 3 crore)' callable table. "
            "Do NOT mix it with 'PNB Uttam (Non-Callable)', Savings Account, or Bulk Deposit tables. "
            "Capture Public, Senior Citizen, and Super Senior Citizen rates."
        ),
    },
}
