from loguru import logger

from app.config import settings
from app.models.market import Market
from app.models.orderbook import OrderBookData
from app.models.spread import SpreadResult
from app.services.fees import calculate_net_profit


def calculate_cross_spread(yes_price: float, no_price: float) -> float:
    return yes_price + no_price


def is_arbitrage(spread: float) -> bool:
    return spread < settings.spread_threshold


def has_sufficient_shares(shares: float) -> bool:
    return shares >= settings.min_ask_shares


def find_spreads(
    poly_market: Market,
    pred_market: Market,
    poly_ob: OrderBookData,
    pred_ob: OrderBookData,
    match_type: str = "conditionId",
) -> list[SpreadResult]:
    results: list[SpreadResult] = []

    # Skip if any ask is 0 (empty orderbook)
    if poly_ob.best_yes_ask == 0 or pred_ob.best_yes_ask == 0:
        logger.debug(f"Skipping '{poly_market.title}' — empty orderbook")
        return results

    category = poly_market.category

    # Direction 1: BUY YES on Polymarket + BUY NO on Predict.fun
    if (poly_ob.best_yes_ask > 0 and pred_ob.best_no_ask > 0
            and has_sufficient_shares(poly_ob.yes_ask_shares)
            and has_sufficient_shares(pred_ob.no_ask_shares)):
        spread_1 = calculate_cross_spread(poly_ob.best_yes_ask, pred_ob.best_no_ask)
        if is_arbitrage(spread_1):
            poly_fee, pred_fee, net_profit, tradeable = calculate_net_profit(
                yes_price=poly_ob.best_yes_ask,
                no_price=pred_ob.best_no_ask,
                yes_shares=poly_ob.yes_ask_shares,
                no_shares=pred_ob.no_ask_shares,
                yes_platform="Polymarket",
                no_platform="Predict.fun",
                category=category,
            )
            if net_profit >= settings.min_net_profit:
                results.append(
                    SpreadResult(
                        market_title=poly_market.title,
                        yes_price=poly_ob.best_yes_ask,
                        no_price=pred_ob.best_no_ask,
                        spread=spread_1,
                        edge=round(100 - spread_1, 2),
                        platform_yes="Polymarket",
                        platform_no="Predict.fun",
                        yes_shares=poly_ob.yes_ask_shares,
                        no_shares=pred_ob.no_ask_shares,
                        url_yes=poly_market.url,
                        url_no=pred_market.url,
                        category=category,
                        poly_fee=round(poly_fee, 4),
                        pred_fee=round(pred_fee, 4),
                        net_profit=round(net_profit, 4),
                        tradeable_shares=tradeable,
                        match_type=match_type,
                        is_neg_risk=poly_market.is_neg_risk,
                    )
                )

    # Direction 2: BUY YES on Predict.fun + BUY NO on Polymarket
    if (pred_ob.best_yes_ask > 0 and poly_ob.best_no_ask > 0
            and has_sufficient_shares(pred_ob.yes_ask_shares)
            and has_sufficient_shares(poly_ob.no_ask_shares)):
        spread_2 = calculate_cross_spread(pred_ob.best_yes_ask, poly_ob.best_no_ask)
        if is_arbitrage(spread_2):
            poly_fee, pred_fee, net_profit, tradeable = calculate_net_profit(
                yes_price=pred_ob.best_yes_ask,
                no_price=poly_ob.best_no_ask,
                yes_shares=pred_ob.yes_ask_shares,
                no_shares=poly_ob.no_ask_shares,
                yes_platform="Predict.fun",
                no_platform="Polymarket",
                category=category,
            )
            if net_profit >= settings.min_net_profit:
                results.append(
                    SpreadResult(
                        market_title=poly_market.title,
                        yes_price=pred_ob.best_yes_ask,
                        no_price=poly_ob.best_no_ask,
                        spread=spread_2,
                        edge=round(100 - spread_2, 2),
                        platform_yes="Predict.fun",
                        platform_no="Polymarket",
                        yes_shares=pred_ob.yes_ask_shares,
                        no_shares=poly_ob.no_ask_shares,
                        url_yes=pred_market.url,
                        url_no=poly_market.url,
                        category=category,
                        poly_fee=round(poly_fee, 4),
                        pred_fee=round(pred_fee, 4),
                        net_profit=round(net_profit, 4),
                        tradeable_shares=tradeable,
                        match_type=match_type,
                        is_neg_risk=poly_market.is_neg_risk,
                    )
                )

    return results
