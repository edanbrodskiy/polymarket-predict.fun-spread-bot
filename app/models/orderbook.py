from pydantic import BaseModel


class OrderBookData(BaseModel):
    best_yes_ask: float = 0.0      # price to BUY YES
    best_no_ask: float = 0.0       # price to BUY NO
    yes_ask_shares: float = 0.0    # shares at best YES ask
    no_ask_shares: float = 0.0     # shares at best NO ask
    market_id: str = ""
    platform: str = ""
