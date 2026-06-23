"""
Pydantic models for validating incoming TradingView webhook payloads
and structuring data passed to the Tradovate client.
"""

from pydantic import BaseModel, field_validator
from typing import Literal


class TradingViewAlert(BaseModel):
    """
    Matches the JSON payload built in the Pine Script alert() calls:
    {"action":"buy","symbol":"ESU2026","sl":"...","tp":"...","time":"..."}
    """
    action: Literal["buy", "sell"]
    symbol: str
    sl: float
    tp: float
    time: str

    @field_validator("sl", "tp", mode="before")
    @classmethod
    def parse_price_string(cls, v):
        # Pine sends prices as strings inside the JSON; coerce to float
        return float(v)


class OrderResult(BaseModel):
    success: bool
    entry_order_id: int | None = None
    sl_order_id: int | None = None
    tp_order_id: int | None = None
    message: str
