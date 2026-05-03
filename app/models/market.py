from datetime import datetime

from pydantic import BaseModel, Field


class Market(BaseModel):
    id: str
    title: str
    platform: str  # "polymarket" or "predictfun"
    url: str = ""
    token_id_yes: str = ""
    token_id_no: str = ""
    condition_id: str = ""
    polymarket_condition_ids: list[str] = Field(default_factory=list)
    end_date: datetime | None = None
    category: str = ""
    active: bool = True
    closed: bool = False
    # predict.fun trading fields
    predictfun_token_id_yes: str = ""
    predictfun_token_id_no: str = ""
    fee_rate_bps: int = 0
    is_neg_risk: bool = False
    is_yield_bearing: bool = False
