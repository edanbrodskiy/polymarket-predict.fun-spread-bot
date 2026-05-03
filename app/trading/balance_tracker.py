from datetime import datetime, timezone

from loguru import logger

from app.trading.polymarket_trader import PolymarketTrader
from app.trading.predictfun_trader import PredictFunTrader


class BalanceTracker:
    REFRESH_INTERVAL_SECONDS = 60

    def __init__(
        self,
        poly_trader: PolymarketTrader,
        pred_trader: PredictFunTrader,
    ) -> None:
        self.poly_trader = poly_trader
        self.pred_trader = pred_trader
        self._poly_balance: float = 0.0
        self._pred_balance: float = 0.0
        self._last_refresh: datetime = datetime.min.replace(tzinfo=timezone.utc)

    @property
    def poly_balance(self) -> float:
        return self._poly_balance

    @property
    def pred_balance(self) -> float:
        return self._pred_balance

    def _needs_refresh(self) -> bool:
        now = datetime.now(timezone.utc)
        elapsed = (now - self._last_refresh).total_seconds()
        return elapsed >= self.REFRESH_INTERVAL_SECONDS

    async def refresh(self) -> None:
        try:
            self._poly_balance = self.poly_trader.get_balance()
        except Exception as e:
            logger.opt(colors=True).error(f"<red>Failed to get Polymarket balance: {e}</red>")

        try:
            self._pred_balance = await self.pred_trader.get_balance()
        except Exception as e:
            logger.opt(colors=True).error(f"<red>Failed to get Predict.fun balance: {e}</red>")

        self._last_refresh = datetime.now(timezone.utc)
        logger.opt(colors=True).info(
            f"<green>Balances: Polymarket=${self._poly_balance:.2f} USDC, "
            f"Predict.fun=${self._pred_balance:.2f} USDT</green>"
        )

    async def ensure_fresh(self) -> None:
        if self._needs_refresh():
            await self.refresh()

    def max_shares_affordable(
        self,
        poly_price: float,
        pred_price: float,
    ) -> float:
        """Calculate max gross shares buyable given current balances.

        This returns raw gross shares (before fee adjustment).
        Fee-based balancing is handled by the executor.

        Args:
            poly_price: price on Polymarket side (0-100)
            pred_price: price on Predict.fun side (0-100)

        Returns:
            max gross shares affordable on the tighter side
        """
        if poly_price <= 0 or pred_price <= 0:
            return 0.0

        poly_max = self._poly_balance / (poly_price / 100)
        pred_max = self._pred_balance / (pred_price / 100)
        return min(poly_max, pred_max)

    def deduct(self, poly_cost: float, pred_cost: float) -> None:
        """Deduct costs from cached balances after a trade."""
        self._poly_balance = max(0, self._poly_balance - poly_cost)
        self._pred_balance = max(0, self._pred_balance - pred_cost)
