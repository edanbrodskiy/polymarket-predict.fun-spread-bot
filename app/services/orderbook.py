import asyncio

from loguru import logger

from app.clients.polymarket import PolymarketClient
from app.clients.predictfun import PredictFunClient
from app.models.market import Market
from app.models.orderbook import OrderBookData


async def fetch_orderbooks(
    poly_market: Market,
    pred_market: Market,
    poly_client: PolymarketClient,
    pred_client: PredictFunClient,
) -> tuple[OrderBookData | None, OrderBookData | None]:
    poly_ob, pred_ob = await asyncio.gather(
        poly_client.fetch_orderbook(poly_market),
        pred_client.fetch_orderbook(pred_market),
    )

    if poly_ob:
        logger.debug(
            f"Polymarket OB for '{poly_market.title}': "
            f"YES ask={poly_ob.best_yes_ask:.1f} ({poly_ob.yes_ask_shares:.0f}sh), "
            f"NO ask={poly_ob.best_no_ask:.1f} ({poly_ob.no_ask_shares:.0f}sh)"
        )
    if pred_ob:
        logger.debug(
            f"Predict.fun OB for '{pred_market.title}': "
            f"YES ask={pred_ob.best_yes_ask:.1f} ({pred_ob.yes_ask_shares:.0f}sh), "
            f"NO ask={pred_ob.best_no_ask:.1f} ({pred_ob.no_ask_shares:.0f}sh)"
        )

    return poly_ob, pred_ob
