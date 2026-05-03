import asyncio
import time

from loguru import logger

from app.clients.polymarket import PolymarketClient
from app.clients.predictfun import PredictFunClient
from app.config import settings
from app.models.market import Market
from app.models.orderbook import OrderBookData
from app.services.matcher import MatchedPair, match_markets
from app.services.notifier import TelegramNotifier
from app.services.orderbook import fetch_orderbooks
from app.services.spread import find_spreads


class SkipDedup:
    """Suppress repeated identical skip messages."""

    def __init__(self) -> None:
        self._last: dict[str, str] = {}  # market_title -> last skip reason

    def should_log(self, key: str, reason: str) -> bool:
        if self._last.get(key) == reason:
            return False
        self._last[key] = reason
        return True

    def clear(self, key: str) -> None:
        self._last.pop(key, None)


_skip_dedup = SkipDedup()


class MarketCache:
    """Cache market lists and matched pairs to avoid re-fetching every cycle."""

    def __init__(self, ttl_seconds: int = 300) -> None:
        self.ttl = ttl_seconds
        self._poly_markets: list[Market] = []
        self._pred_markets: list[Market] = []
        self._matched: list[MatchedPair] = []
        self._last_refresh: float = 0.0

    @property
    def is_stale(self) -> bool:
        return (time.monotonic() - self._last_refresh) >= self.ttl

    async def get_matched(
        self,
        poly_client: PolymarketClient,
        pred_client: PredictFunClient,
    ) -> list[MatchedPair]:
        if not self.is_stale and self._matched:
            logger.debug(
                f"Using cached markets ({len(self._matched)} pairs, "
                f"{self.ttl - (time.monotonic() - self._last_refresh):.0f}s left)"
            )
            return self._matched

        logger.info("Refreshing market lists...")
        self._poly_markets, self._pred_markets = await asyncio.gather(
            poly_client.fetch_markets(),
            pred_client.fetch_markets(),
        )

        if not self._poly_markets or not self._pred_markets:
            logger.warning("No markets fetched from one or both platforms")
            return []

        self._matched = match_markets(self._poly_markets, self._pred_markets)
        self._last_refresh = time.monotonic()
        return self._matched


async def _fetch_pair(
    poly_market: Market,
    pred_market: Market,
    match_type: str,
    poly_client: PolymarketClient,
    pred_client: PredictFunClient,
    sem: asyncio.Semaphore,
) -> tuple[Market, Market, str, OrderBookData | None, OrderBookData | None]:
    async with sem:
        poly_ob, pred_ob = await fetch_orderbooks(
            poly_market, pred_market, poly_client, pred_client
        )
        return poly_market, pred_market, match_type, poly_ob, pred_ob


async def run_cycle(
    poly_client: PolymarketClient,
    pred_client: PredictFunClient,
    notifier: TelegramNotifier,
    market_cache: MarketCache,
    executor=None,
) -> None:
    # 1. Get matched markets (cached or fresh)
    matched = await market_cache.get_matched(poly_client, pred_client)
    if not matched:
        logger.opt(colors=True).info("<yellow>No matching markets found between platforms</yellow>")
        return

    # 2. Fetch all orderbooks in parallel (with concurrency limit)
    sem = asyncio.Semaphore(settings.max_concurrent_fetches)
    tasks = [
        _fetch_pair(pm, prm, mt, poly_client, pred_client, sem)
        for pm, prm, mt in matched
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    # 3. Calculate spreads from results
    all_opportunities: list[tuple] = []
    for result in results:
        if isinstance(result, Exception):
            logger.opt(colors=True).error(f"<red>Orderbook fetch failed: {result}</red>")
            continue
        poly_market, pred_market, match_type, poly_ob, pred_ob = result
        if not poly_ob or not pred_ob:
            continue
        spreads = find_spreads(
            poly_market, pred_market, poly_ob, pred_ob, match_type
        )
        for s in spreads:
            all_opportunities.append((s, poly_market, pred_market))

    # 4. Log & send notifications
    all_spreads = [s for s, _, _ in all_opportunities]
    if all_spreads:
        logger.opt(colors=True).info(f"<yellow>Found {len(all_spreads)} arbitrage opportunities!</yellow>")
        for s in all_spreads:
            skip_reasons: list[str] = []
            if s.match_type != "conditionId":
                skip_reasons.append("fuzzy")
            if s.net_profit < settings.auto_trade_min_net_profit:
                skip_reasons.append(
                    f"profit ${s.net_profit:.2f}<${settings.auto_trade_min_net_profit}"
                )

            if skip_reasons:
                tag = f"SKIP: {', '.join(skip_reasons)}"
                color = "yellow"
            else:
                tag = "READY"
                color = "green"

            mtype = "MULTI" if s.is_neg_risk else "SINGLE"
            msg = (
                f"[{tag}][{mtype}] {s.market_title} | "
                f"spread={s.spread:.1f} edge={s.edge:.1f}% | "
                f"net=${s.net_profit:.2f} | "
                f"{s.platform_yes} YES@{s.yes_price:.1f} + "
                f"{s.platform_no} NO@{s.no_price:.1f} | "
                f"shares={s.tradeable_shares:.0f} | "
                f"fees: poly=${s.poly_fee:.2f} pred=${s.pred_fee:.2f} | "
                f"match={s.match_type}"
            )

            if not _skip_dedup.should_log(s.market_title, msg):
                continue

            logger.opt(colors=True).info(f"<{color}>{msg}</{color}>")
        if not executor:
            await notifier.notify_many(all_spreads)
    else:
        logger.opt(colors=True).info("<yellow>No arbitrage opportunities found this cycle</yellow>")

    # 5. Execute trades if trading is enabled
    if executor and all_opportunities:
        for spread, poly_market, pred_market in all_opportunities:
            try:
                trade_result = await executor.execute(
                    spread, poly_market, pred_market
                )
                if trade_result:
                    await notifier.notify_trade(trade_result)
            except Exception as e:
                logger.opt(colors=True).error(
                    f"<red>Trade execution error for {spread.market_title}: {e}</red>"
                )


async def start_polling() -> None:
    poly_client = PolymarketClient()
    pred_client = PredictFunClient()
    notifier = TelegramNotifier()
    market_cache = MarketCache(ttl_seconds=settings.market_cache_ttl_seconds)

    # Initialize trading if enabled
    executor = None
    if settings.trading_enabled:
        from app.trading.balance_tracker import BalanceTracker
        from app.trading.executor import TradeExecutor
        from app.trading.polymarket_trader import PolymarketTrader
        from app.trading.predictfun_trader import PredictFunTrader

        try:
            poly_trader = PolymarketTrader(
                settings.polymarket_private_key,
                settings.polymarket_proxy_address,
            )
            pred_trader = PredictFunTrader(
                settings.predictfun_private_key,
                settings.predictfun_predict_account,
            )

            # One-time contract approvals
            poly_trader.set_allowances()
            await pred_trader.set_approvals()

            balance_tracker = BalanceTracker(poly_trader, pred_trader)
            await balance_tracker.refresh()

            executor = TradeExecutor(poly_trader, pred_trader, balance_tracker)
            logger.info(
                f"Trading ENABLED | max_trade=${settings.max_trade_size} | "
                f"min_profit=${settings.auto_trade_min_net_profit}"
            )
        except Exception as e:
            logger.opt(colors=True).error(f"<red>Failed to initialize trading: {e}</red>")
            logger.info("Continuing in alert-only mode")

    logger.info(
        f"Starting spread bot | threshold={settings.spread_threshold} | "
        f"min_net_profit=${settings.min_net_profit} | "
        f"interval={settings.poll_interval_seconds}s | "
        f"market_cache_ttl={settings.market_cache_ttl_seconds}s | "
        f"concurrent_fetches={settings.max_concurrent_fetches} | "
        f"trading={'ON' if executor else 'OFF'}"
    )

    try:
        while True:
            cycle_start = time.monotonic()
            try:
                await run_cycle(
                    poly_client, pred_client, notifier,
                    market_cache, executor,
                )
            except Exception as e:
                logger.exception(f"Error in polling cycle: {e}")

            # Sleep only the remaining time (cycle may have taken a while)
            elapsed = time.monotonic() - cycle_start
            sleep_time = max(0, settings.poll_interval_seconds - elapsed)
            if sleep_time > 0:
                await asyncio.sleep(sleep_time)
            else:
                logger.debug(
                    f"Cycle took {elapsed:.1f}s "
                    f"(> {settings.poll_interval_seconds}s interval), "
                    f"starting next immediately"
                )
    finally:
        await poly_client.close()
        await pred_client.close()
        await notifier.close()
        if executor and hasattr(executor, 'pred_trader'):
            await executor.pred_trader.close()
        logger.info("Bot stopped")
