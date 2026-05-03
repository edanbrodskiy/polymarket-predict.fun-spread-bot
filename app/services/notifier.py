import asyncio
from html import escape

from aiogram import Bot
from loguru import logger

from app.config import settings
from app.models.spread import SpreadResult
from app.models.trade import ArbitrageTradeResult


class TelegramNotifier:
    def __init__(self) -> None:
        self.bot: Bot | None = None
        self.chat_id = settings.telegram_chat_id.strip()
        self._last_edge: dict[str, float] = {}

        token = settings.telegram_bot_token.strip()
        if not token or not self.chat_id:
            logger.warning("Telegram notifications disabled: token or chat_id is not configured")
            return

        try:
            self.bot = Bot(token=token)
        except Exception as e:
            logger.error(f"Telegram notifications disabled: invalid bot token ({e})")

    def _dedup_key(self, result: SpreadResult) -> str:
        return f"{result.market_title}|{result.platform_yes}|{result.platform_no}"

    def _should_alert(self, result: SpreadResult) -> bool:
        key = self._dedup_key(result)
        last_edge = self._last_edge.get(key)
        if last_edge is None:
            return True
        return abs(result.edge - last_edge) >= 1.0

    def _format_alert(self, result: SpreadResult) -> str:
        if result.net_profit > 0:
            emoji = "\U0001f4b0"  # money bag
            profit_line = f"<b>Net Profit: ${result.net_profit:.2f}</b>"
        else:
            emoji = "\U0001f6a8"  # rotating light
            profit_line = f"<b>Net Profit: -${abs(result.net_profit):.2f}</b>"

        cat_str = escape(result.category or "Unknown")
        market_title = escape(result.market_title)
        platform_yes = escape(result.platform_yes)
        platform_no = escape(result.platform_no)
        url_yes = escape(result.url_yes, quote=True)
        url_no = escape(result.url_no, quote=True)

        return (
            f"{emoji} <b>Arbitrage Opportunity!</b>\n\n"
            f"<b>Market:</b> {market_title}\n"
            f"<b>Category:</b> {cat_str}\n"
            f"{platform_yes} YES: {result.yes_price:.1f} "
            f"({result.yes_shares:.0f} shares)\n"
            f"{platform_no} NO: {result.no_price:.1f} "
            f"({result.no_shares:.0f} shares)\n\n"
            f"<b>Spread:</b> {result.spread:.1f}\n"
            f"<b>Edge:</b> {result.edge:.1f}%\n\n"
            f"<b>Fees:</b>\n"
            f"  Polymarket: ${result.poly_fee:.2f}\n"
            f"  Predict.fun: ${result.pred_fee:.2f}\n"
            f"  Tradeable: {result.tradeable_shares:.0f} shares\n"
            f"{profit_line}\n\n"
            f"\U0001f517 Links:\n"
            f"- {platform_yes}: {url_yes}\n"
            f"- {platform_no}: {url_no}"
        )

    async def notify(self, result: SpreadResult) -> None:
        if not self._should_alert(result):
            logger.debug(f"Skipping alert (cooldown): {result.market_title}")
            return

        self._last_edge[self._dedup_key(result)] = result.edge
        logger.opt(colors=True).info(
            f"<yellow>OPPORTUNITY: {result.market_title} | "
            f"spread={result.spread:.1f} | edge={result.edge:.1f}% | "
            f"net=${result.net_profit:.2f} | "
            f"{result.platform_yes} YES@{result.yes_price:.1f} + "
            f"{result.platform_no} NO@{result.no_price:.1f} | "
            f"shares={result.tradeable_shares:.0f} | cat={result.category}</yellow>"
        )

        if not self.bot:
            return

        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=self._format_alert(result),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        except Exception as e:
            logger.error(f"Failed to send arbitrage alert: {e}")

    async def notify_many(self, results: list[SpreadResult]) -> None:
        for r in results:
            await self.notify(r)
            await asyncio.sleep(1)

    def _format_trade_alert(self, result: ArbitrageTradeResult) -> str:
        yes = result.trade_yes
        no = result.trade_no

        if yes.success and no.success:
            emoji = "\u2705"  # check mark
            status = "TRADE EXECUTED"
        elif yes.success or no.success:
            emoji = "\u26a0\ufe0f"  # warning
            status = "PARTIAL TRADE"
        else:
            emoji = "\u274c"  # cross
            status = "TRADE FAILED"

        lines = [
            f"{emoji} <b>{status}</b>\n",
            f"<b>Market:</b> {result.market_title}",
            f"<b>Shares:</b> {result.shares_traded:.1f}",
            "",
            f"<b>YES leg ({yes.platform}):</b>",
            f"  Price: {yes.price:.1f}¢ | {'OK' if yes.success else 'FAIL'}",
        ]
        if yes.success:
            lines.append(f"  Cost: ${yes.cost:.2f} | Order: {yes.order_id[:16]}...")
        else:
            lines.append(f"  Error: {yes.error[:80]}")

        lines.extend([
            "",
            f"<b>NO leg ({no.platform}):</b>",
            f"  Price: {no.price:.1f}¢ | {'OK' if no.success else 'FAIL'}",
        ])
        if no.success:
            lines.append(f"  Cost: ${no.cost:.2f} | Order: {no.order_id[:16]}...")
        else:
            lines.append(f"  Error: {no.error[:80]}")

        if yes.success and no.success:
            lines.extend([
                "",
                f"<b>Total cost:</b> ${result.total_cost:.2f}",
                f"<b>Expected payout:</b> ${result.expected_payout:.2f}",
                f"<b>Expected profit:</b> ${result.expected_profit:.2f}",
            ])

        return "\n".join(lines)

    async def notify_trade(self, result: ArbitrageTradeResult) -> None:
        if not self.bot:
            logger.info(
                f"Trade alert skipped (Telegram disabled): "
                f"{result.market_title} | profit=${result.expected_profit:.2f}"
            )
            return

        text = self._format_trade_alert(result)
        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=text,
                parse_mode="HTML",
            )
            logger.info(
                f"Trade alert sent: {result.market_title} | "
                f"profit=${result.expected_profit:.2f}"
            )
        except Exception as e:
            logger.error(f"Failed to send trade alert: {e}")

    async def close(self) -> None:
        if self.bot:
            await self.bot.session.close()
