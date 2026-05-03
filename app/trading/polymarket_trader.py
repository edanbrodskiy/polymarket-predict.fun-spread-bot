import asyncio
from datetime import datetime, timezone

from loguru import logger

from app.config import settings
from app.models.trade import TradeResult


class PolymarketTrader:
    POLY_PROXY = 1

    def __init__(self, private_key: str, proxy_address: str = "") -> None:
        from py_clob_client.client import ClobClient

        kwargs = {
            "host": "https://clob.polymarket.com",
            "key": private_key,
            "chain_id": 137,
        }
        if proxy_address:
            kwargs["funder"] = proxy_address
            kwargs["signature_type"] = self.POLY_PROXY

        self.client = ClobClient(**kwargs)
        creds = self.client.create_or_derive_api_creds()
        self.client.set_api_creds(creds)
        logger.info("Polymarket trader initialized")

    def set_allowances(self) -> None:
        from py_clob_client.clob_types import AssetType, BalanceAllowanceParams

        self.client.update_balance_allowance(
            BalanceAllowanceParams(asset_type=AssetType.COLLATERAL)
        )
        logger.info("Polymarket allowances updated")

    def get_balance(self) -> float:
        """Get USDC.e balance on the Polymarket proxy wallet."""
        from web3 import Web3

        proxy = settings.polymarket_proxy_address
        if not proxy:
            logger.warning("POLYMARKET_PROXY_ADDRESS not set, balance unknown")
            return 0.0

        w3 = Web3(Web3.HTTPProvider("https://polygon-bor-rpc.publicnode.com"))
        usdc_e = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
        erc20_abi = [
            {
                "constant": True,
                "inputs": [{"name": "_owner", "type": "address"}],
                "name": "balanceOf",
                "outputs": [{"name": "balance", "type": "uint256"}],
                "type": "function",
            }
        ]
        contract = w3.eth.contract(
            address=Web3.to_checksum_address(usdc_e), abi=erc20_abi
        )
        raw = contract.functions.balanceOf(
            Web3.to_checksum_address(proxy)
        ).call()
        return raw / 1e6

    def _buy_sync(self, token_id: str, price: float, shares: float) -> TradeResult:
        """Synchronous buy — run via run_in_executor to avoid blocking."""
        from py_clob_client.clob_types import OrderArgs
        from py_clob_client.order_builder.constants import BUY

        try:
            resp = self.client.create_and_post_order(
                OrderArgs(
                    token_id=token_id,
                    price=round(price / 100, 4),  # 0-100 -> 0-1
                    size=round(shares, 2),
                    side=BUY,
                ),
            )

            order_id = ""
            if isinstance(resp, dict):
                order_id = resp.get("orderID", "") or resp.get("id", "")

            if isinstance(resp, dict) and not order_id:
                return TradeResult(
                    success=False,
                    platform="Polymarket",
                    side="",
                    token_id=token_id,
                    price=price,
                    shares=shares,
                    error="Order not filled (no order ID returned)",
                    timestamp=datetime.now(timezone.utc),
                )

            cost = (price / 100) * shares

            logger.opt(colors=True).info(
                f"<green>Polymarket BUY: {shares:.2f} shares @ {price:.1f}¢ "
                f"(${cost:.2f}) order_id={order_id}</green>"
            )

            return TradeResult(
                success=True,
                platform="Polymarket",
                side="",
                token_id=token_id,
                price=price,
                shares=shares,
                cost=cost,
                order_id=order_id,
                timestamp=datetime.now(timezone.utc),
            )

        except Exception as e:
            logger.opt(colors=True).error(f"<red>Polymarket BUY failed: {e}</red>")
            return TradeResult(
                success=False,
                platform="Polymarket",
                side="",
                token_id=token_id,
                price=price,
                shares=shares,
                error=str(e),
                timestamp=datetime.now(timezone.utc),
            )

    async def buy(self, token_id: str, price: float, shares: float) -> TradeResult:
        """Async wrapper — runs the sync CLOB call in a thread executor."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None, self._buy_sync, token_id, price, shares
        )
