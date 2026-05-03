import json
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    predictfun_api_key: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    spread_threshold: float = Field(default=100.0, gt=0)
    min_ask_shares: float = Field(default=100.0, ge=0)
    min_net_profit: float = Field(default=0.0, ge=0)  # minimum $ profit after fees to alert
    predictfun_fee_discount: bool = True  # predict.fun 10% fee discount
    excluded_categories: Annotated[list[str], NoDecode] = Field(default_factory=list)  # skip these Polymarket categories
    poll_interval_seconds: int = Field(default=60, gt=0)
    market_cache_ttl_seconds: int = Field(default=300, ge=0)  # re-fetch market lists every N seconds
    max_end_date_days: int = Field(default=30, gt=0)  # only markets closing within N days
    max_concurrent_fetches: int = Field(default=10, gt=0)  # concurrent orderbook API requests

    # Trading
    trading_enabled: bool = False
    polymarket_private_key: str = ""
    polymarket_proxy_address: str = ""  # proxy wallet where USDC sits
    predictfun_private_key: str = ""
    predictfun_predict_account: str = ""  # predict.fun smart wallet address
    max_trade_size: float = Field(default=50.0, gt=0)  # max $ per side per trade
    min_trade_size: float = Field(default=5.0, ge=0)  # min $ profit to bother trading
    auto_trade_min_net_profit: float = Field(default=0.5, ge=0)  # min net profit to trigger trade
    trade_slippage_bps: int = Field(default=200, ge=0)  # 2% slippage tolerance

    # API base URLs
    polymarket_gamma_url: str = "https://gamma-api.polymarket.com"
    polymarket_clob_url: str = "https://clob.polymarket.com"
    predictfun_api_url: str = "https://api.predict.fun"

    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parent.parent / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("excluded_categories", mode="before")
    @classmethod
    def parse_excluded_categories(cls, value: Any) -> list[str]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            if value.lstrip().startswith("["):
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


settings = Settings()
