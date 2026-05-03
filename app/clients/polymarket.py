import json
import re
from datetime import datetime, timedelta, timezone

from loguru import logger

from app.clients.base import BaseClient
from app.config import settings
from app.models.market import Market
from app.models.orderbook import OrderBookData


# Keyword patterns to detect Polymarket fee categories
_CATEGORY_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("Crypto", re.compile(
        r'\b(bitcoin|btc|ethereum|eth|crypto|token|solana|sol|dogecoin|doge|'
        r'xrp|defi|nft|blockchain|altcoin|airdrop|stablecoin|memecoin|'
        r'coinbase|binance|uniswap|opensea|base chain|arbitrum|'
        r'bnb|cardano|polkadot|avalanche|polygon|chainlink|'
        r'tether|usdc|usdt|litecoin|ripple|mana|shib|pepe|'
        r'bybit|kraken|okx|grt|apt|sui|sei|op |arb |'
        r'market cap|satoshi|halving|mining)\b',
        re.IGNORECASE,
    )),
    ("Sports", re.compile(
        r'\b(win on 20\d\d|fifa|nba|nfl|mlb|nhl|ufc|mma|'
        r'champions league|premier league|world cup|super bowl|'
        r'la liga|serie a|bundesliga|ligue 1|'
        r'match winner|end in a draw|grand slam|wimbledon|'
        r'f1 |formula 1|olympics|olympic|grand prix|'
        r'touchdown|slam dunk|home run|stanley cup|'
        r'ballon d.or|mvp award|playoff|world series|'
        r'epl|copa america|euros 20|medal|'
        r'masters tournament|pga|lpga|golf|'
        r'vs\.|o/u \d|over/under|spread \d|moneyline|'
        r'sabres|capitals|lakers|celtics|warriors|'
        r'yankees|dodgers|chiefs|eagles|'
        r'manchester|barcelona|real madrid|juventus|'
        r'bayern|liverpool|chelsea|arsenal|inter milan|'
        r'red sox|cubs|mets|braves)\b',
        re.IGNORECASE,
    )),
    ("Politics", re.compile(
        r'\b(president|election|congress|senate|governor|'
        r'democrat|republican|gop|vote|poll|cabinet|'
        r'impeach|nominee|primary|caucus|electoral|'
        r'parliament|prime minister|chancellor|'
        r'trump|biden|desantis|rfk|'
        r'midterm|ballot|legislation)\b',
        re.IGNORECASE,
    )),
    ("Geopolitics", re.compile(
        r'\b(nato|ceasefire|war |invasion|sanction|'
        r'territorial|sovereignty|troops|military|'
        r'nuclear weapon|missile|peace deal|treaty|'
        r'annex|blockade|embargo|coup d.etat)\b',
        re.IGNORECASE,
    )),
    ("Finance", re.compile(
        r'\b(s&p 500|nasdaq|dow jones|stock market|'
        r'fed |federal reserve|interest rate|'
        r'ipo|earnings|revenue|market cap|'
        r'close above|close below|share price)\b',
        re.IGNORECASE,
    )),
    ("Tech", re.compile(
        r'\b(apple inc|google|microsoft|meta |amazon|nvidia|'
        r'tsmc|openai|chatgpt|ai model|'
        r'iphone|android|starlink)\b',
        re.IGNORECASE,
    )),
    ("Weather", re.compile(
        r'\b(hurricane|tornado|earthquake|flood|'
        r'temperature|weather|wildfire|drought|'
        r'category [1-5]|storm|cyclone)\b',
        re.IGNORECASE,
    )),
    ("Culture", re.compile(
        r'\b(oscar|grammy|emmy|album|movie|film|'
        r'box office|billboard|streaming|spotify|'
        r'tiktok|youtube|instagram|twitter/x|'
        r'celebrity|kardashian|taylor swift)\b',
        re.IGNORECASE,
    )),
    ("Economics", re.compile(
        r'\b(gdp|inflation|unemployment|cpi|'
        r'recession|tariff|trade deficit|'
        r'jobs report|payroll|consumer price)\b',
        re.IGNORECASE,
    )),
]


def _detect_category(title: str, event_title: str = "") -> str:
    """Detect fee category from market/event title using keyword matching."""
    combined = f"{title} {event_title}"
    for category, pattern in _CATEGORY_PATTERNS:
        if pattern.search(combined):
            return category
    return ""


class PolymarketClient:
    PLATFORM = "polymarket"

    def __init__(self) -> None:
        self.gamma = BaseClient(settings.polymarket_gamma_url)
        self.clob = BaseClient(settings.polymarket_clob_url)

    async def fetch_markets(self, limit: int = 500) -> list[Market]:
        markets: list[Market] = []
        offset = 0
        now = datetime.now(timezone.utc)
        max_end = now + timedelta(days=settings.max_end_date_days)
        skipped = 0
        skipped_category = 0

        excluded = {c.lower() for c in settings.excluded_categories}

        while True:
            data = await self.gamma.get(
                "/markets",
                params={
                    "limit": limit,
                    "offset": offset,
                    "closed": "false",
                    "active": "true",
                },
            )

            if not data:
                break

            for item in data:
                if not item.get("enableOrderBook"):
                    continue

                # Parse end date and filter by max_end_date_days
                end_date: datetime | None = None
                end_date_str = item.get("endDate")
                if end_date_str:
                    try:
                        end_date = datetime.fromisoformat(
                            end_date_str.replace("Z", "+00:00")
                        )
                    except (ValueError, TypeError):
                        pass

                if not end_date or end_date > max_end:
                    skipped += 1
                    continue

                question = item.get("question", "")

                # Detect fee category from title + event title
                event_title = ""
                events = item.get("events", [])
                if events:
                    event_title = events[0].get("title", "")
                category = _detect_category(question, event_title)

                # Skip excluded categories
                if category and category.lower() in excluded:
                    skipped_category += 1
                    continue

                clob_token_ids = item.get("clobTokenIds", "")
                if isinstance(clob_token_ids, str):
                    try:
                        token_ids = json.loads(clob_token_ids)
                    except (json.JSONDecodeError, TypeError):
                        token_ids = [t.strip() for t in clob_token_ids.split(",") if t.strip()]
                elif isinstance(clob_token_ids, list):
                    token_ids = clob_token_ids
                else:
                    token_ids = []

                token_yes = token_ids[0] if len(token_ids) > 0 else ""
                token_no = token_ids[1] if len(token_ids) > 1 else ""

                slug = item.get("slug", "")
                url = f"https://polymarket.com/event/{slug}" if slug else ""

                markets.append(
                    Market(
                        id=str(item.get("id", "")),
                        title=question,
                        platform=self.PLATFORM,
                        url=url,
                        token_id_yes=token_yes,
                        token_id_no=token_no,
                        condition_id=item.get("conditionId", ""),
                        category=category,
                        end_date=end_date,
                        is_neg_risk=item.get("negRisk", False),
                    )
                )

            if len(data) < limit:
                break
            offset += limit

        neg_risk_count = sum(1 for m in markets if m.is_neg_risk)
        logger.info(
            f"Polymarket: fetched {len(markets)} active markets "
            f"({neg_risk_count} multi, {len(markets) - neg_risk_count} single, "
            f"skipped {skipped} end date, {skipped_category} excluded cat)"
        )
        return markets

    async def _fetch_book(self, token_id: str) -> dict | None:
        try:
            data = await self.clob.get("/book", params={"token_id": token_id})
            return data
        except Exception:
            return None

    async def fetch_orderbook(self, market: Market) -> OrderBookData | None:
        if not market.token_id_yes:
            return None

        # Fetch YES orderbook
        yes_data = await self._fetch_book(market.token_id_yes)
        if not yes_data:
            logger.debug(f"Polymarket: no YES orderbook for {market.title}")
            return None

        yes_asks = yes_data.get("asks", [])
        best_yes_ask = 0.0
        yes_ask_shares = 0.0
        if yes_asks:
            best = min(yes_asks, key=lambda a: float(a["price"]))
            best_yes_ask = float(best["price"]) * 100
            yes_ask_shares = float(best.get("size", 0))

        # Fetch NO orderbook (separate token)
        best_no_ask = 0.0
        no_ask_shares = 0.0
        if market.token_id_no:
            no_data = await self._fetch_book(market.token_id_no)
            if no_data:
                no_asks = no_data.get("asks", [])
                if no_asks:
                    best = min(no_asks, key=lambda a: float(a["price"]))
                    best_no_ask = float(best["price"]) * 100
                    no_ask_shares = float(best.get("size", 0))

        return OrderBookData(
            best_yes_ask=best_yes_ask,
            best_no_ask=best_no_ask,
            yes_ask_shares=yes_ask_shares,
            no_ask_shares=no_ask_shares,
            market_id=market.id,
            platform=self.PLATFORM,
        )

    async def close(self) -> None:
        await self.gamma.close()
        await self.clob.close()
