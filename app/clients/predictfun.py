from loguru import logger

from app.clients.base import BaseClient
from app.config import settings
from app.models.market import Market
from app.models.orderbook import OrderBookData


class PredictFunClient:
    PLATFORM = "predictfun"

    def __init__(self) -> None:
        headers = {}
        if settings.predictfun_api_key:
            headers["x-api-key"] = settings.predictfun_api_key
        self.client = BaseClient(settings.predictfun_api_url, headers=headers)

    async def fetch_markets(self, page_size: int = 50) -> list[Market]:
        markets: list[Market] = []
        cursor: str | None = None

        while True:
            params: dict = {"first": str(page_size), "status": "OPEN"}
            if cursor:
                params["after"] = cursor

            data = await self.client.get("/v1/markets", params=params)

            items = data.get("data", [])
            if not items:
                break

            for item in items:
                # Only accept binary YES/NO markets
                outcomes = item.get("outcomes", [])
                outcome_names = {o.get("name", "").lower() for o in outcomes}
                if outcome_names != {"yes", "no"}:
                    continue

                market_id = str(item.get("id", ""))
                slug = item.get("categorySlug", "")
                url = f"https://predict.fun/market/{slug}" if slug else ""

                title = item.get("question", "") or item.get("title", "")

                poly_cond_ids = item.get("polymarketConditionIds") or []

                # Extract on-chain token IDs for trading
                token_yes = ""
                token_no = ""
                for o in outcomes:
                    name = o.get("name", "").lower()
                    on_chain_id = o.get("onChainId", "")
                    if name == "yes":
                        token_yes = on_chain_id
                    elif name == "no":
                        token_no = on_chain_id

                markets.append(
                    Market(
                        id=market_id,
                        title=title,
                        platform=self.PLATFORM,
                        url=url,
                        condition_id=item.get("conditionId", ""),
                        polymarket_condition_ids=poly_cond_ids,
                        predictfun_token_id_yes=token_yes,
                        predictfun_token_id_no=token_no,
                        fee_rate_bps=item.get("feeRateBps", 0),
                        is_neg_risk=item.get("isNegRisk", False),
                        is_yield_bearing=item.get("isYieldBearing", False),
                    )
                )

            cursor = data.get("cursor")
            if not cursor or len(items) < page_size:
                break

        neg_risk_count = sum(1 for m in markets if m.is_neg_risk)
        logger.info(
            f"Predict.fun: fetched {len(markets)} active markets "
            f"({neg_risk_count} multi, {len(markets) - neg_risk_count} single)"
        )
        return markets

    async def fetch_orderbook(self, market: Market) -> OrderBookData | None:
        try:
            data = await self.client.get(f"/v1/markets/{market.id}/orderbook")
        except Exception as e:
            logger.error(f"Predict.fun orderbook error for {market.title}: {e}")
            return None

        if data is None:
            return None

        ob = data.get("data", {})
        bids = ob.get("bids", [])
        asks = ob.get("asks", [])

        # predict.fun prices are 0-1 range, convert to 0-100
        # YES ask = lowest ask in the YES orderbook (price to buy YES)
        best_yes_ask = 0.0
        yes_ask_shares = 0.0
        if asks:
            best = min(asks, key=lambda a: float(a[0]))
            best_yes_ask = float(best[0]) * 100
            yes_ask_shares = float(best[1])

        # NO ask = 100 - best YES bid (buying NO = selling YES at bid)
        # Shares for NO = shares at the best YES bid
        best_no_ask = 0.0
        no_ask_shares = 0.0
        if bids:
            best = max(bids, key=lambda b: float(b[0]))
            best_no_ask = (1 - float(best[0])) * 100
            no_ask_shares = float(best[1])

        return OrderBookData(
            best_yes_ask=best_yes_ask,
            best_no_ask=best_no_ask,
            yes_ask_shares=yes_ask_shares,
            no_ask_shares=no_ask_shares,
            market_id=market.id,
            platform=self.PLATFORM,
        )

    async def close(self) -> None:
        await self.client.close()
