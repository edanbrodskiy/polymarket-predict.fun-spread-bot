import time

from loguru import logger

from app.config import settings
from app.models.market import Market
from app.models.spread import SpreadResult
from app.models.trade import ArbitrageTradeResult, TradeResult
from app.services.fees import (
    calculate_balanced_shares,
    calculate_polymarket_fee,
    calculate_predictfun_fee,
    polymarket_net_factor,
    predictfun_net_factor,
)
from app.trading.balance_tracker import BalanceTracker
from app.trading.polymarket_trader import PolymarketTrader
from app.trading.predictfun_trader import PredictFunTrader

# Cooldown after any trade (successful or partial) on a market
TRADE_COOLDOWN_SECONDS = 60


class TradeExecutor:
    def __init__(
        self,
        poly_trader: PolymarketTrader,
        pred_trader: PredictFunTrader,
        balance_tracker: BalanceTracker,
    ) -> None:
        self.poly_trader = poly_trader
        self.pred_trader = pred_trader
        self.balance_tracker = balance_tracker
        # condition_id -> timestamp of last trade attempt
        self._traded_markets: dict[str, float] = {}
        # market_title -> last skip reason (suppress repeated identical skips)
        self._last_skip: dict[str, str] = {}

    def _skip_once(self, title: str, reason: str, *, level: str = "debug") -> None:
        """Log a skip message only if it changed since last time for this market."""
        key = f"{title}:{reason}"
        if self._last_skip.get(title) == key:
            return
        self._last_skip[title] = key
        if level == "info":
            logger.opt(colors=True).info(f"<yellow>{reason}: {title}</yellow>")
        elif level == "warning":
            logger.warning(f"{reason}: {title}")
        else:
            logger.debug(f"{reason}: {title}")

    def _clear_skip(self, title: str) -> None:
        """Clear skip dedup when a market proceeds to trade."""
        self._last_skip.pop(title, None)

    def _is_on_cooldown(self, condition_id: str) -> bool:
        last_trade = self._traded_markets.get(condition_id)
        if last_trade is None:
            return False
        return (time.monotonic() - last_trade) < TRADE_COOLDOWN_SECONDS

    def _mark_traded(self, condition_id: str) -> None:
        self._traded_markets[condition_id] = time.monotonic()

    async def execute(
        self,
        spread: SpreadResult,
        poly_market: Market,
        pred_market: Market,
    ) -> ArbitrageTradeResult | None:
        # Safety: only conditionId matches
        if spread.match_type != "conditionId":
            self._skip_once(spread.market_title, "Skip trade (fuzzy match)")
            return None

        if spread.net_profit < settings.auto_trade_min_net_profit:
            self._skip_once(
                spread.market_title,
                f"Skip trade (low profit ${spread.net_profit:.2f} "
                f"< ${settings.auto_trade_min_net_profit})",
            )
            return None

        # Cooldown: skip if we recently traded this market
        condition_id = poly_market.condition_id or pred_market.condition_id
        if self._is_on_cooldown(condition_id):
            self._skip_once(spread.market_title, "Skip trade (cooldown)")
            return None

        # Force fresh balances before every trade (never use stale cache)
        await self.balance_tracker.refresh()

        # Determine which side goes to which platform
        poly_price, pred_price = self._get_platform_prices(spread)
        poly_token, pred_token, pred_side = self._get_tokens(
            spread, poly_market, pred_market
        )

        if not poly_token or not pred_token:
            self._skip_once(
                spread.market_title, "Skip trade (missing token IDs)",
                level="warning",
            )
            return None

        # Calculate shares to trade (balanced for equal net shares)
        poly_shares, pred_shares, target_net = self._calculate_shares(
            spread, poly_price, pred_price,
        )
        if target_net <= 0:
            # BLOCKED message already logged by _calculate_shares
            return None

        # Pre-check: verify BOTH platforms have sufficient balance
        poly_cost_est = (poly_price / 100) * poly_shares
        pred_cost_est = (pred_price / 100) * pred_shares
        if self.balance_tracker.poly_balance < poly_cost_est:
            self._skip_once(
                spread.market_title,
                f"Skip trade (Polymarket balance "
                f"${self.balance_tracker.poly_balance:.2f} < "
                f"${poly_cost_est:.2f} needed)",
                level="info",
            )
            return None
        if self.balance_tracker.pred_balance < pred_cost_est:
            self._skip_once(
                spread.market_title,
                f"Skip trade (Predict.fun balance "
                f"${self.balance_tracker.pred_balance:.2f} < "
                f"${pred_cost_est:.2f} needed)",
                level="info",
            )
            return None

        # Determine execution order: tighter balance goes FIRST.
        # If it fails, we haven't committed the other side yet.
        poly_margin = self.balance_tracker.poly_balance - poly_cost_est
        pred_margin = self.balance_tracker.pred_balance - pred_cost_est

        if poly_margin <= pred_margin:
            # Polymarket has tighter balance — execute it first
            first_side, second_side = self._order_legs_poly_first(spread)
        else:
            # Predict.fun has tighter balance — execute it first
            first_side, second_side = self._order_legs_pred_first(spread)

        self._clear_skip(spread.market_title)
        logger.opt(colors=True).info(
            f"<green>EXECUTING TRADE: {spread.market_title} | "
            f"net={target_net:.1f} shares "
            f"(poly_gross={poly_shares:.1f}, pred_gross={pred_shares:.1f}) | "
            f"YES@{spread.yes_price:.1f} ({spread.platform_yes}) + "
            f"NO@{spread.no_price:.1f} ({spread.platform_no}) | "
            f"order: {first_side} then {second_side}</green>"
        )

        # Mark this market as traded (cooldown starts now)
        self._mark_traded(condition_id)

        # Execute FIRST leg (tighter balance side)
        first_shares = self._shares_for_side(
            first_side, spread, poly_shares, pred_shares,
        )
        trade_first = await self._execute_leg(
            spread, poly_market, pred_market,
            poly_token, pred_token,
            first_side, first_shares,
        )

        if not trade_first.success:
            is_dangling = "DANGLING" in trade_first.error

            if is_dangling:
                # Cancel failed — order may still be live on the exchange.
                # Execute the hedge leg to avoid unhedged exposure.
                logger.opt(colors=True).error(
                    f"<red>DANGLING ORDER: {first_side} leg for "
                    f"{spread.market_title}: {trade_first.error}. "
                    f"Executing hedge ({second_side}) anyway.</red>"
                )
                second_shares = self._shares_for_side(
                    second_side, spread, poly_shares, pred_shares,
                )
                trade_second = await self._execute_leg(
                    spread, poly_market, pred_market,
                    poly_token, pred_token,
                    second_side, second_shares,
                )
                trade_yes = (trade_first if first_side == "YES"
                             else trade_second)
                trade_no = (trade_first if first_side == "NO"
                            else trade_second)

                if trade_second.success:
                    logger.opt(colors=True).warning(
                        f"<yellow>Hedge {second_side} leg OK for "
                        f"{spread.market_title}. First leg dangling — "
                        f"check manually.</yellow>"
                    )
                else:
                    logger.opt(colors=True).error(
                        f"<red>CRITICAL: Both legs problematic for "
                        f"{spread.market_title}. {first_side}: dangling, "
                        f"{second_side}: {trade_second.error}</red>"
                    )

                return ArbitrageTradeResult(
                    market_title=spread.market_title,
                    spread=spread,
                    trade_yes=trade_yes,
                    trade_no=trade_no,
                    shares_traded=0,
                    total_cost=trade_second.cost if trade_second.success else 0,
                    expected_payout=0,
                    expected_profit=0,
                )

            # Normal failure — no harm done, nothing was bought
            second_shares = self._shares_for_side(
                second_side, spread, poly_shares, pred_shares,
            )
            logger.opt(colors=True).error(
                f"<red>{first_side} leg failed for {spread.market_title}: "
                f"{trade_first.error}. No position opened.</red>"
            )
            trade_second = TradeResult(
                success=False,
                platform=(spread.platform_yes
                          if second_side == "YES"
                          else spread.platform_no),
                side=second_side,
                token_id="",
                price=(spread.yes_price
                       if second_side == "YES"
                       else spread.no_price),
                shares=second_shares,
                error=f"Aborted: {first_side} leg failed",
                timestamp=trade_first.timestamp,
            )
            # Assign to YES/NO slots
            trade_yes = (trade_first if first_side == "YES"
                         else trade_second)
            trade_no = (trade_first if first_side == "NO"
                        else trade_second)
            return ArbitrageTradeResult(
                market_title=spread.market_title,
                spread=spread,
                trade_yes=trade_yes,
                trade_no=trade_no,
                shares_traded=0,
                total_cost=0,
                expected_payout=0,
                expected_profit=0,
            )

        # Execute SECOND leg
        second_shares = self._shares_for_side(
            second_side, spread, poly_shares, pred_shares,
        )
        trade_second = await self._execute_leg(
            spread, poly_market, pred_market,
            poly_token, pred_token,
            second_side, second_shares,
        )

        # Assign to YES/NO slots
        trade_yes = trade_first if first_side == "YES" else trade_second
        trade_no = trade_first if first_side == "NO" else trade_second

        if not trade_second.success:
            # CRITICAL: first leg succeeded, second failed — IMBALANCE
            # Force refresh, halt trading on this market
            logger.opt(colors=True).error(
                f"<red>CRITICAL IMBALANCE: {spread.market_title} | "
                f"{first_side} leg ({first_shares:.1f}sh) filled but "
                f"{second_side} leg ({second_shares:.1f}sh) failed: "
                f"{trade_second.error} | "
                f"Manual intervention required!</red>"
            )
            await self.balance_tracker.refresh()

            return ArbitrageTradeResult(
                market_title=spread.market_title,
                spread=spread,
                trade_yes=trade_yes,
                trade_no=trade_no,
                shares_traded=0,
                total_cost=trade_first.cost,
                expected_payout=0,
                expected_profit=-trade_first.cost,
            )

        # Both legs OK
        total_cost = trade_yes.cost + trade_no.cost
        expected_payout = target_net  # net shares after fees = $1/share
        expected_profit = expected_payout - total_cost

        poly_cost = (
            trade_yes.cost
            if spread.platform_yes == "Polymarket"
            else trade_no.cost
        )
        pred_cost = (
            trade_yes.cost
            if spread.platform_yes == "Predict.fun"
            else trade_no.cost
        )
        self.balance_tracker.deduct(poly_cost, pred_cost)

        result = ArbitrageTradeResult(
            market_title=spread.market_title,
            spread=spread,
            trade_yes=trade_yes,
            trade_no=trade_no,
            shares_traded=target_net,
            total_cost=total_cost,
            expected_payout=expected_payout,
            expected_profit=expected_profit,
        )

        logger.opt(colors=True).info(
            f"<green>TRADE COMPLETE: {spread.market_title} | "
            f"net={target_net:.1f} shares "
            f"(poly={poly_shares:.1f}, pred={pred_shares:.1f}) | "
            f"cost=${total_cost:.2f} | "
            f"expected_profit=${expected_profit:.2f}</green>"
        )

        return result

    @staticmethod
    def _shares_for_side(
        side: str,
        spread: SpreadResult,
        poly_shares: float,
        pred_shares: float,
    ) -> float:
        """Return the gross shares for a given side (YES/NO)."""
        if side == "YES":
            platform = spread.platform_yes
        else:
            platform = spread.platform_no
        return poly_shares if platform == "Polymarket" else pred_shares

    @staticmethod
    def _order_legs_poly_first(
        spread: SpreadResult,
    ) -> tuple[str, str]:
        """Polymarket goes first. Return (first_side, second_side)."""
        if spread.platform_yes == "Polymarket":
            return "YES", "NO"
        else:
            return "NO", "YES"

    @staticmethod
    def _order_legs_pred_first(
        spread: SpreadResult,
    ) -> tuple[str, str]:
        """Predict.fun goes first. Return (first_side, second_side)."""
        if spread.platform_yes == "Predict.fun":
            return "YES", "NO"
        else:
            return "NO", "YES"

    def _get_platform_prices(
        self, spread: SpreadResult
    ) -> tuple[float, float]:
        """Return (polymarket_price, predictfun_price)."""
        if spread.platform_yes == "Polymarket":
            return spread.yes_price, spread.no_price
        else:
            return spread.no_price, spread.yes_price

    def _get_tokens(
        self,
        spread: SpreadResult,
        poly_market: Market,
        pred_market: Market,
    ) -> tuple[str, str, str]:
        """Return (poly_token_id, pred_token_id, pred_side).

        poly_token_id: Polymarket token to buy (YES or NO)
        pred_token_id: Predict.fun token to buy (YES or NO)
        pred_side: which side predict.fun is buying
        """
        if spread.platform_yes == "Polymarket":
            # Poly buys YES, Pred buys NO
            poly_token = poly_market.token_id_yes
            pred_token = pred_market.predictfun_token_id_no
            pred_side = "NO"
        else:
            # Pred buys YES, Poly buys NO
            poly_token = poly_market.token_id_no
            pred_token = pred_market.predictfun_token_id_yes
            pred_side = "YES"
        return poly_token, pred_token, pred_side

    def _calculate_shares(
        self,
        spread: SpreadResult,
        poly_price: float,
        pred_price: float,
    ) -> tuple[float, float, float]:
        """Calculate per-platform gross shares so net shares are equal.

        Returns:
            (poly_gross, pred_gross, target_net) or (0, 0, 0) if blocked.
        """
        # Max by orderbook liquidity
        max_liquidity = spread.tradeable_shares

        # Max by balance
        max_balance = self.balance_tracker.max_shares_affordable(
            poly_price, pred_price
        )

        # Max by settings
        max_by_setting = settings.max_trade_size / (
            max(poly_price, pred_price) / 100
        )

        raw_shares = min(max_liquidity, max_balance, max_by_setting)

        # Identify the binding constraint
        if raw_shares == max_balance and max_balance < max_liquidity:
            limiter = (
                f"balance (poly=${self.balance_tracker.poly_balance:.2f} "
                f"pred=${self.balance_tracker.pred_balance:.2f})"
            )
        elif raw_shares == max_by_setting:
            limiter = f"max_trade_size=${settings.max_trade_size}"
        else:
            limiter = "liquidity"

        # Convert raw_shares (gross) to net, taking the lower of the two
        pf = polymarket_net_factor(poly_price, spread.category)
        rf = predictfun_net_factor(pred_price)
        target_net = raw_shares * min(pf, rf)

        # Calculate balanced gross shares for each platform
        poly_is_yes = spread.platform_yes == "Polymarket"
        poly_gross, pred_gross, actual_net = calculate_balanced_shares(
            target_net, poly_price, pred_price,
            spread.category, poly_is_yes,
        )

        # Check profitability with ACTUAL fees for these shares
        poly_fee = calculate_polymarket_fee(poly_price, poly_gross, spread.category)
        pred_fee = calculate_predictfun_fee(pred_price, pred_gross)
        total_cost = (poly_price / 100) * poly_gross + (pred_price / 100) * pred_gross
        total_fees = poly_fee + pred_fee
        est_profit = actual_net - total_cost - total_fees

        if est_profit < settings.min_trade_size:
            self._skip_once(
                spread.market_title,
                f"[BLOCKED] {spread.market_title} | "
                f"net={actual_net:.1f}sh, cost=${total_cost:.2f}, "
                f"fees=${total_fees:.2f}, "
                f"est_profit=${est_profit:.2f} "
                f"< min ${settings.min_trade_size} | "
                f"limited by {limiter}",
                level="info",
            )
            return 0.0, 0.0, 0.0

        logger.debug(
            f"Shares: raw={raw_shares:.1f} → net={actual_net:.1f} | "
            f"poly_gross={poly_gross:.1f} pred_gross={pred_gross:.1f} | "
            f"cost=${total_cost:.2f} fees=${total_fees:.2f} "
            f"est_profit=${est_profit:.2f} | "
            f"limited by {limiter}"
        )

        return poly_gross, pred_gross, actual_net

    async def _execute_leg(
        self,
        spread: SpreadResult,
        poly_market: Market,
        pred_market: Market,
        poly_token: str,
        pred_token: str,
        side: str,
        shares: float,
    ) -> TradeResult:
        """Execute one leg of the arbitrage trade."""
        if side == "YES":
            platform = spread.platform_yes
            price = spread.yes_price
        else:
            platform = spread.platform_no
            price = spread.no_price

        if platform == "Polymarket":
            token = (
                poly_market.token_id_yes
                if side == "YES"
                else poly_market.token_id_no
            )
            result = await self.poly_trader.buy(token, price, shares)
            result.side = side
            if result.success:
                fee = calculate_polymarket_fee(price, shares, spread.category)
                result.cost += fee
            return result
        else:
            token = (
                pred_market.predictfun_token_id_yes
                if side == "YES"
                else pred_market.predictfun_token_id_no
            )
            result = await self.pred_trader.buy(
                token,
                price,
                shares,
                fee_rate_bps=pred_market.fee_rate_bps,
                is_neg_risk=pred_market.is_neg_risk,
                is_yield_bearing=pred_market.is_yield_bearing,
            )
            result.side = side
            if result.success:
                fee = calculate_predictfun_fee(price, shares)
                result.cost += fee
            return result
