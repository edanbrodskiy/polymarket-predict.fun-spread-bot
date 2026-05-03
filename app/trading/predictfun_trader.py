import asyncio
from datetime import datetime, timezone

import aiohttp
from loguru import logger

from app.config import settings
from app.models.trade import TradeResult


class PredictFunTrader:
    def __init__(self, private_key: str, predict_account: str = "") -> None:
        from predict_sdk import ChainId, OrderBuilder, OrderBuilderOptions

        self._predict_account = predict_account
        opts = None
        if predict_account:
            opts = OrderBuilderOptions(predict_account=predict_account)

        self.builder = OrderBuilder.make(ChainId.BNB_MAINNET, private_key, opts)
        self.api_key = settings.predictfun_api_key
        self.api_url = settings.predictfun_api_url
        self._session: aiohttp.ClientSession | None = None
        self._jwt_token: str | None = None
        logger.info("Predict.fun trader initialized")

    async def _authenticate(self) -> str:
        """Obtain JWT token via predict.fun auth flow."""
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["x-api-key"] = self.api_key

        async with aiohttp.ClientSession() as session:
            # Step 1: Get signing message
            async with session.get(
                f"{self.api_url}/v1/auth/message", headers=headers
            ) as resp:
                resp.raise_for_status()
                data = await resp.json()
                message = data["data"]["message"]

            # Step 2: Sign the message
            if self._predict_account:
                signature = self.builder.sign_predict_account_message(message)
                signer = self._predict_account
            else:
                from eth_account.messages import encode_defunct

                acct = self.builder._signer
                signable = encode_defunct(text=message)
                signed = acct.sign_message(signable)
                signature = signed.signature.hex()
                signer = acct.address

            # Step 3: Exchange for JWT
            body = {
                "signer": signer,
                "message": message,
                "signature": signature,
            }
            async with session.post(
                f"{self.api_url}/v1/auth",
                headers=headers,
                json=body,
            ) as resp:
                resp.raise_for_status()
                data = await resp.json()
                token = data["data"]["token"]

        logger.info("Predict.fun JWT token obtained")
        return token

    async def _ensure_authenticated(self) -> None:
        """Ensure we have a valid JWT token."""
        if self._jwt_token is None:
            self._jwt_token = await self._authenticate()

    async def _refresh_session(self) -> None:
        """Close current session and re-authenticate."""
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None
        self._jwt_token = await self._authenticate()

    async def _get_session(self) -> aiohttp.ClientSession:
        await self._ensure_authenticated()
        if self._session is None or self._session.closed:
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["x-api-key"] = self.api_key
            if self._jwt_token:
                headers["Authorization"] = f"Bearer {self._jwt_token}"
            self._session = aiohttp.ClientSession(headers=headers)
        return self._session

    async def set_approvals(self) -> None:
        result = await self.builder.set_approvals_async(is_yield_bearing=False)
        if not result.success:
            # May already be approved (via UI) or insufficient BNB for gas
            causes = [str(t.cause) for t in result.transactions if not t.success]
            logger.warning(
                f"Predict.fun approvals failed (may already be set): "
                f"{causes[:2]}"
            )
            return
        # Also set yield-bearing approvals
        result_yb = await self.builder.set_approvals_async(is_yield_bearing=True)
        if not result_yb.success:
            logger.warning("Predict.fun yield-bearing approvals failed")
        logger.info("Predict.fun approvals set")

    async def get_balance(self) -> float:
        balance_wei = await self.builder.balance_of_async("USDT")
        return int(balance_wei) / 1e18

    async def buy(
        self,
        token_id: str,
        price: float,
        shares: float,
        fee_rate_bps: int,
        is_neg_risk: bool,
        is_yield_bearing: bool = False,
    ) -> TradeResult:
        from predict_sdk import BuildOrderInput, LimitHelperInput, Side

        try:
            # Convert from bot convention (0-100, whole shares) to wei
            price_wei = int(price / 100 * 1e18)
            qty_wei = int(shares * 1e18)

            amounts = self.builder.get_limit_order_amounts(
                LimitHelperInput(
                    side=Side.BUY,
                    price_per_share_wei=price_wei,
                    quantity_wei=qty_wei,
                )
            )

            order = self.builder.build_order(
                "LIMIT",
                BuildOrderInput(
                    side=Side.BUY,
                    token_id=token_id,
                    maker_amount=str(amounts.maker_amount),
                    taker_amount=str(amounts.taker_amount),
                    fee_rate_bps=fee_rate_bps,
                ),
            )

            typed_data = self.builder.build_typed_data(
                order,
                is_neg_risk=is_neg_risk,
                is_yield_bearing=is_yield_bearing,
            )

            signed = self.builder.sign_typed_data_order(typed_data)
            order_hash = self.builder.build_typed_data_hash(typed_data)

            # Submit via REST API
            body = {
                "data": {
                    "strategy": "LIMIT",
                    "pricePerShare": str(amounts.price_per_share),
                    "order": {
                        "salt": signed.salt,
                        "maker": signed.maker,
                        "signer": signed.signer,
                        "taker": signed.taker,
                        "tokenId": signed.token_id,
                        "makerAmount": signed.maker_amount,
                        "takerAmount": signed.taker_amount,
                        "expiration": signed.expiration,
                        "nonce": signed.nonce,
                        "feeRateBps": signed.fee_rate_bps,
                        "side": signed.side,
                        "signatureType": signed.signature_type,
                        "signature": signed.signature,
                        "hash": order_hash,
                    },
                }
            }

            session = await self._get_session()
            async with session.post(
                f"{self.api_url}/v1/orders", json=body
            ) as resp:
                # Refresh JWT on 401 and retry once
                if resp.status == 401:
                    logger.warning("Predict.fun JWT expired, re-authenticating...")
                    await self._refresh_session()
                    session = await self._get_session()
                    async with session.post(
                        f"{self.api_url}/v1/orders", json=body
                    ) as retry_resp:
                        result = await retry_resp.json()
                        resp = retry_resp
                else:
                    result = await resp.json()

            success = result.get("success", False)
            order_id = ""
            if success:
                data = result.get("data", {})
                order_id = data.get("orderHash", "") or order_hash

            cost = (price / 100) * shares

            if success:
                logger.opt(colors=True).info(
                    f"<green>Predict.fun BUY: {shares:.2f} shares @ {price:.1f}¢ "
                    f"(${cost:.2f}) order_id={order_id}</green>"
                )

                # Poll for fill status — limit order may sit unfilled
                filled = await self._wait_for_fill(order_id)
                if not filled:
                    cancelled = await self._cancel_order(order_id)
                    if not cancelled:
                        # Cancel failed — order is still live on the book.
                        # Poll longer: it may get matched by a taker.
                        logger.warning(
                            f"Predict.fun cancel failed for {order_id[:16]}..., "
                            f"extended poll (25s)"
                        )
                        filled = await self._wait_for_fill(
                            order_id, timeout_seconds=25, poll_interval=2.0,
                        )
                        if filled:
                            logger.info(
                                f"Predict.fun order {order_id[:16]}... "
                                f"filled during extended poll"
                            )
                        else:
                            # Order may STILL be live — caller must know
                            return TradeResult(
                                success=False,
                                platform="Predict.fun",
                                side="",
                                token_id=token_id,
                                price=price,
                                shares=shares,
                                error=(
                                    "DANGLING ORDER: not filled and cancel "
                                    "failed — order may still be live"
                                ),
                                timestamp=datetime.now(timezone.utc),
                            )
                    else:
                        return TradeResult(
                            success=False,
                            platform="Predict.fun",
                            side="",
                            token_id=token_id,
                            price=price,
                            shares=shares,
                            error="Order not filled within timeout, cancelled",
                            timestamp=datetime.now(timezone.utc),
                        )
            else:
                error_msg = result.get("message", str(result))
                logger.opt(colors=True).error(
                    f"<red>Predict.fun BUY failed: {error_msg} | "
                    f"status={resp.status} | full={result} | "
                    f"maker={signed.maker} signer={signed.signer} "
                    f"token={token_id[:20]}... is_yb={is_yield_bearing} is_nr={is_neg_risk}</red>"
                )
                return TradeResult(
                    success=False,
                    platform="Predict.fun",
                    side="",
                    token_id=token_id,
                    price=price,
                    shares=shares,
                    error=error_msg,
                    timestamp=datetime.now(timezone.utc),
                )

            return TradeResult(
                success=True,
                platform="Predict.fun",
                side="YES" if "YES" in token_id else "NO",
                token_id=token_id,
                price=price,
                shares=shares,
                cost=cost,
                order_id=order_id,
                timestamp=datetime.now(timezone.utc),
            )

        except Exception as e:
            logger.opt(colors=True).error(f"<red>Predict.fun BUY failed: {e}</red>")
            return TradeResult(
                success=False,
                platform="Predict.fun",
                side="",
                token_id=token_id,
                price=price,
                shares=shares,
                error=str(e),
                timestamp=datetime.now(timezone.utc),
            )

    async def _wait_for_fill(
        self, order_id: str, timeout_seconds: int = 5, poll_interval: float = 1.0,
    ) -> bool:
        """Poll order status until filled or timeout."""
        import time

        deadline = time.monotonic() + timeout_seconds
        session = await self._get_session()

        while time.monotonic() < deadline:
            try:
                async with session.get(
                    f"{self.api_url}/v1/orders/{order_id}"
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        order_data = data.get("data", data)
                        status = order_data.get("status", "").upper()
                        if status in ("FILLED", "MATCHED"):
                            logger.debug(f"Predict.fun order {order_id[:16]}... filled")
                            return True
                        if status in ("CANCELLED", "EXPIRED", "REJECTED"):
                            logger.warning(
                                f"Predict.fun order {order_id[:16]}... {status}"
                            )
                            return False
            except Exception as e:
                logger.debug(f"Fill check failed: {e}")

            await asyncio.sleep(poll_interval)

        logger.warning(
            f"Predict.fun order {order_id[:16]}... not filled after {timeout_seconds}s"
        )
        return False

    async def _cancel_order(self, order_id: str) -> bool:
        """Cancel an unfilled order. Returns True if cancelled successfully."""
        session = await self._get_session()

        # Try POST /v1/orders/cancel (most common predict.fun pattern)
        try:
            async with session.post(
                f"{self.api_url}/v1/orders/cancel",
                json={"orderHash": order_id},
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data.get("success", False):
                        logger.info(
                            f"Predict.fun order {order_id[:16]}... cancelled "
                            f"(POST /cancel)"
                        )
                        return True
        except Exception as e:
            logger.debug(f"POST /cancel failed: {e}")

        # Fallback: DELETE /v1/orders/{id}
        try:
            async with session.delete(
                f"{self.api_url}/v1/orders/{order_id}"
            ) as resp:
                if resp.status == 200:
                    logger.info(
                        f"Predict.fun order {order_id[:16]}... cancelled "
                        f"(DELETE)"
                    )
                    return True
                body = await resp.text()
                logger.warning(
                    f"Predict.fun cancel failed: status={resp.status} "
                    f"{body[:100]}"
                )
        except Exception as e:
            logger.error(f"Predict.fun cancel error: {e}")

        return False

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
