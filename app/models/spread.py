from pydantic import BaseModel


class SpreadResult(BaseModel):
    market_title: str
    yes_price: float
    no_price: float
    spread: float
    edge: float  # 100 - spread
    platform_yes: str
    platform_no: str
    yes_shares: float = 0.0
    no_shares: float = 0.0
    url_yes: str = ""
    url_no: str = ""
    category: str = ""
    poly_fee: float = 0.0
    pred_fee: float = 0.0
    net_profit: float = 0.0
    tradeable_shares: float = 0.0
    match_type: str = ""  # "conditionId" or "fuzzy"
    is_neg_risk: bool = False
