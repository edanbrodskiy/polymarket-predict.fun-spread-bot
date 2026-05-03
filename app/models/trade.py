from datetime import datetime

from pydantic import BaseModel

from app.models.spread import SpreadResult


class TradeResult(BaseModel):
    success: bool
    platform: str  # "Polymarket" or "Predict.fun"
    side: str  # "YES" or "NO"
    token_id: str
    price: float  # 0-100
    shares: float
    cost: float = 0.0  # dollars spent
    order_id: str = ""
    error: str = ""
    timestamp: datetime


class ArbitrageTradeResult(BaseModel):
    market_title: str
    spread: SpreadResult
    trade_yes: TradeResult
    trade_no: TradeResult
    shares_traded: float
    total_cost: float  # YES cost + NO cost
    expected_payout: float  # shares * $1
    expected_profit: float  # payout - cost - fees
