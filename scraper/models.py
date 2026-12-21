from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, computed_field, model_validator

class TenureRate(BaseModel):
    raw_tenure: str = Field(..., description="Exact tenure label as shown on bank website")
    min_days: int = Field(..., ge=7, le=3650, description="Minimum tenure normalized to days")
    max_days: int = Field(..., ge=7, le=3650, description="Maximum tenure normalized to days")
    general_rate: float = Field(..., ge=2.0, le=10.5)
    senior_rate: float = Field(..., ge=2.0, le=11.0)
    super_senior_rate: Optional[float] = Field(None, ge=2.0, le=11.5)
    is_special_scheme: bool = Field(False, description="True for exact-day special FDs like 444d, 555d, 680d")
    scheme_name: Optional[str] = None

    @model_validator(mode="after")
    def validate_logic(self):
        if self.min_days > self.max_days:
            raise ValueError(f"min_days ({self.min_days}) > max_days ({self.max_days}) for {self.raw_tenure}")
        if self.senior_rate < self.general_rate:
            raise ValueError(f"senior_rate ({self.senior_rate}) < general_rate ({self.general_rate})")
        if self.super_senior_rate is not None and self.super_senior_rate < self.senior_rate:
            raise ValueError("super_senior_rate cannot be lower than senior_rate")
        return self
    
    # Inside TenureRate:
    @computed_field
    @property
    def effective_yield_general(self) -> float:
        r = self.general_rate / 100.0
        if self.min_days < 180:
            return round(self.general_rate, 2)
        return round((((1 + r / 4) ** 4) - 1) * 100, 2)

    @computed_field
    @property
    def effective_yield_senior(self) -> float:
        r = self.senior_rate / 100.0
        if self.min_days < 180:
            return round(self.senior_rate, 2)
        return round((((1 + r / 4) ** 4) - 1) * 100, 2)

class BankRateSnapshot(BaseModel):
    bank_code: str
    bank_name: str
    source_url: str
    slab: str = "Below 3 Cr (Callable)"
    effective_date: Optional[str] = Field(None, description="ISO YYYY-MM-DD w.e.f. date found on page")
    scraped_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")
    rates: list[TenureRate] = Field(..., min_length=6)
