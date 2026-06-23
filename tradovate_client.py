"""
Tradovate REST API client.

Handles:
- Authentication (access token request + renewal)
- Placing market entry orders
- Placing OCO stop-loss / take-profit orders after entry fill
- Basic error handling and logging

Design choice: rather than using Tradovate's bracket/OSO order types
(which multiple forum threads report as unreliable / inconsistent),
this client places the entry as a plain market order, waits for fill
confirmation, then places SL + TP as a linked OCO pair. More API calls,
but far more predictable behavior.
"""

import time
import logging
import httpx
from datetime import datetime, timedelta, timezone

import config

logger = logging.getLogger("tradovate_client")


class TradovateClient:
    def __init__(self):
        self.base_url = config.TRADOVATE_BASE_URL
        self.access_token: str | None = None
        self.token_expires_at: datetime | None = None
        self.account_id: int | None = (
            int(config.TRADOVATE_ACCOUNT_ID) if config.TRADOVATE_ACCOUNT_ID else None
        )
        self.account_spec: str = config.TRADOVATE_ACCOUNT_SPEC
        self._client = httpx.AsyncClient(base_url=self.base_url, timeout=10.0)

    # ------------------------------------------------------------------
    # AUTH
    # ------------------------------------------------------------------
    async def authenticate(self):
        """Obtain a fresh access token using stored credentials."""
        payload = {
            "name": config.TRADOVATE_USERNAME,
            "password": config.TRADOVATE_PASSWORD,
            "appId": config.TRADOVATE_APP_ID,
            "appVersion": config.TRADOVATE_APP_VERSION,
            "cid": config.TRADOVATE_CID,
            "sec": config.TRADOVATE_SEC,
            "deviceId": config.TRADOVATE_DEVICE_ID,
        }
        resp = await self._client.post("/auth/accesstokenrequest", json=payload)
        resp.raise_for_status()
        data = resp.json()

        if "errorText" in data:
            raise RuntimeError(f"Tradovate auth failed: {data['errorText']}")

        self.access_token = data["accessToken"]
        # Tradovate tokens are typically valid ~80 min; renew proactively at 60 min.
        self.token_expires_at = datetime.now(timezone.utc) + timedelta(minutes=60)
        self._client.headers["Authorization"] = f"Bearer {self.access_token}"

        logger.info("Authenticated with Tradovate (%s)", self.base_url)

        if self.account_id is None:
            await self._resolve_account_id()

    async def _ensure_token(self):
        if self.access_token is None or datetime.now(timezone.utc) >= self.token_expires_at:
            await self.authenticate()

    async def _resolve_account_id(self):
        """Fetch the numeric account ID matching the configured account name."""
        resp = await self._client.get("/account/list")
        resp.raise_for_status()
        accounts = resp.json()
        for acct in accounts:
            if acct.get("name") == self.account_spec:
                self.account_id = acct["id"]
                logger.info("Resolved account ID %s for %s", self.account_id, self.account_spec)
                return
        raise RuntimeError(
            f"Could not find account matching '{self.account_spec}' in account list"
        )

    # ------------------------------------------------------------------
    # ORDERS
    # ------------------------------------------------------------------
    async def place_market_entry(self, symbol: str, action: str, qty: int) -> dict:
        """Places a market order. action = 'Buy' or 'Sell'."""
        await self._ensure_token()

        payload = {
            "accountSpec": self.account_spec,
            "accountId": self.account_id,
            "action": action,  # "Buy" or "Sell"
            "symbol": symbol,
            "orderQty": qty,
            "orderType": "Market",
            "isAutomated": True,
        }
        resp = await self._client.post("/order/placeorder", json=payload)
        resp.raise_for_status()
        data = resp.json()

        if "errorText" in data:
            raise RuntimeError(f"Entry order failed: {data['errorText']}")

        logger.info("Entry order placed: %s %s x%s -> orderId %s", action, symbol, qty, data.get("orderId"))
        return data

    async def wait_for_fill(self, order_id: int, timeout_seconds: int = 15) -> dict | None:
        """Poll order status until filled or timeout. Returns fill info or None."""
        await self._ensure_token()
        deadline = time.monotonic() + timeout_seconds

        while time.monotonic() < deadline:
            resp = await self._client.get(f"/order/item", params={"id": order_id})
            resp.raise_for_status()
            order = resp.json()

            if order.get("ordStatus") == "Filled":
                logger.info("Order %s filled", order_id)
                return order
            elif order.get("ordStatus") in ("Canceled", "Rejected"):
                logger.warning("Order %s ended with status %s", order_id, order.get("ordStatus"))
                return None

            await self._async_sleep(1)

        logger.warning("Order %s did not fill within %ss", order_id, timeout_seconds)
        return None

    async def place_oco_exit(
        self, symbol: str, action: str, qty: int, sl_price: float, tp_price: float
    ) -> dict:
        """
        Places a linked OCO pair: a Stop order (SL) and a Limit order (TP).
        action here is the EXIT direction (opposite of entry).
        e.g. if entry was Buy, exit action = "Sell"

        IMPORTANT: Tradovate's exact OCO payload shape is not 100% consistently
        documented — their own community forum has multiple threads of developers
        getting this wrong. The shape below follows the closest confirmed working
        pattern found, but TEST THIS THOROUGHLY on the demo account before trusting
        it with real money. If place_oco_exit fails, fall back to
        place_separate_sl_and_tp() below, which uses two plain orders instead
        (less elegant, but each one individually is a well-documented order type).
        """
        await self._ensure_token()

        payload = {
            "accountSpec": self.account_spec,
            "accountId": self.account_id,
            "action": action,
            "symbol": symbol,
            "orderQty": qty,
            "orderType": "Stop",
            "stopPrice": sl_price,
            "isAutomated": True,
            "other": {
                "action": action,
                "orderType": "Limit",
                "price": tp_price,
            },
        }

        resp = await self._client.post("/order/placeOCO", json=payload)
        resp.raise_for_status()
        data = resp.json()

        if "errorText" in data:
            raise RuntimeError(f"OCO exit order failed: {data['errorText']}")

        logger.info(
            "OCO exit placed: %s %s x%s | SL=%s TP=%s",
            action, symbol, qty, sl_price, tp_price
        )
        return data

    async def place_separate_sl_and_tp(
        self, symbol: str, action: str, qty: int, sl_price: float, tp_price: float
    ) -> dict:
        """
        FALLBACK if place_oco_exit's payload shape doesn't work on your account.
        Places SL and TP as two independent orders (NOT linked — you must manually
        cancel the other one yourself when either fills, e.g. via a webhook/poll
        loop checking order status). Less clean, but each order type here
        (plain Stop, plain Limit) is unambiguous and well-documented.
        """
        await self._ensure_token()

        sl_payload = {
            "accountSpec": self.account_spec,
            "accountId": self.account_id,
            "action": action,
            "symbol": symbol,
            "orderQty": qty,
            "orderType": "Stop",
            "stopPrice": sl_price,
            "isAutomated": True,
        }
        tp_payload = {
            "accountSpec": self.account_spec,
            "accountId": self.account_id,
            "action": action,
            "symbol": symbol,
            "orderQty": qty,
            "orderType": "Limit",
            "price": tp_price,
            "isAutomated": True,
        }

        sl_resp = await self._client.post("/order/placeorder", json=sl_payload)
        sl_resp.raise_for_status()
        sl_data = sl_resp.json()

        tp_resp = await self._client.post("/order/placeorder", json=tp_payload)
        tp_resp.raise_for_status()
        tp_data = tp_resp.json()

        logger.info(
            "Separate SL/TP placed (NOT auto-linked): SL orderId=%s TP orderId=%s",
            sl_data.get("orderId"), tp_data.get("orderId")
        )
        logger.warning(
            "These two orders are independent — you must implement cancel-the-other-on-fill logic yourself."
        )
        return {"sl_order": sl_data, "tp_order": tp_data}

    @staticmethod
    async def _async_sleep(seconds: float):
        import asyncio
        await asyncio.sleep(seconds)

    async def close(self):
        await self._client.aclose()
