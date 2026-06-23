"""
ORB Bot Webhook Bridge — FastAPI app.

Receives TradingView alert() webhooks (JSON), validates them, and
executes the corresponding trade on Tradovate (demo account by default).

Flow:
  1. Webhook arrives -> validate secret + payload shape
  2. Place market entry order
  3. Wait for fill confirmation
  4. Place SL + TP exit orders (OCO if it works, else fallback)
  5. Log everything
"""

import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Header, Request

import config
from models import TradingViewAlert, OrderResult
from tradovate_client import TradovateClient

# ----------------------------------------------------------------------
# LOGGING SETUP
# ----------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(config.LOG_FILE),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger("orb_bridge")

# ----------------------------------------------------------------------
# APP + CLIENT LIFECYCLE
# ----------------------------------------------------------------------
tradovate_client: TradovateClient | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global tradovate_client
    tradovate_client = TradovateClient()
    await tradovate_client.authenticate()
    logger.info("ORB Bridge started, Tradovate client authenticated.")
    yield
    await tradovate_client.close()
    logger.info("ORB Bridge shutting down.")


app = FastAPI(title="ORB Fractal Bot Bridge", lifespan=lifespan)

# Simple in-memory daily trade tracker as a safety net.
# (The Pine script already enforces 1 trade/day, but the bridge double-checks
# in case of duplicate webhook deliveries, which TradingView can occasionally send.)
_daily_state = {"date": None, "trade_taken": False}


def _check_and_set_daily_guard():
    import datetime
    today = datetime.date.today().isoformat()
    if _daily_state["date"] != today:
        _daily_state["date"] = today
        _daily_state["trade_taken"] = False

    if _daily_state["trade_taken"]:
        return False  # already traded today, reject

    _daily_state["trade_taken"] = True
    return True


# ----------------------------------------------------------------------
# WEBHOOK ENDPOINT
# ----------------------------------------------------------------------
@app.post("/webhook", response_model=OrderResult)
async def receive_webhook(request: Request, x_webhook_secret: str | None = Header(default=None)):
    # --- Security check ---
    if config.WEBHOOK_SECRET:
        if x_webhook_secret != config.WEBHOOK_SECRET:
            logger.warning("Rejected webhook: invalid or missing secret header")
            raise HTTPException(status_code=401, detail="Invalid webhook secret")

    raw_body = await request.json()
    logger.info("Webhook received: %s", raw_body)

    try:
        alert = TradingViewAlert(**raw_body)
    except Exception as e:
        logger.error("Invalid webhook payload: %s", e)
        raise HTTPException(status_code=400, detail=f"Invalid payload: {e}")

    # --- Daily trade guard (defense in depth, Pine script also enforces this) ---
    if not _check_and_set_daily_guard():
        msg = "Trade already taken today — rejecting duplicate/late signal."
        logger.warning(msg)
        return OrderResult(success=False, message=msg)

    # --- Execute trade ---
    try:
        result = await execute_trade(alert)
        return result
    except Exception as e:
        logger.exception("Trade execution failed")
        return OrderResult(success=False, message=str(e))


async def execute_trade(alert: TradingViewAlert) -> OrderResult:
    entry_action = "Buy" if alert.action == "buy" else "Sell"
    exit_action = "Sell" if alert.action == "buy" else "Buy"

    # 1. Place market entry
    entry_resp = await tradovate_client.place_market_entry(
        symbol=alert.symbol, action=entry_action, qty=config.DEFAULT_QTY
    )
    entry_order_id = entry_resp.get("orderId")

    # 2. Wait for fill
    fill = await tradovate_client.wait_for_fill(entry_order_id)
    if fill is None:
        msg = f"Entry order {entry_order_id} did not fill — no exit orders placed."
        logger.warning(msg)
        return OrderResult(success=False, entry_order_id=entry_order_id, message=msg)

    # 3. Place SL/TP. Try OCO first; fall back to separate orders if it errors.
    try:
        exit_resp = await tradovate_client.place_oco_exit(
            symbol=alert.symbol,
            action=exit_action,
            qty=config.DEFAULT_QTY,
            sl_price=alert.sl,
            tp_price=alert.tp,
        )
        sl_id = exit_resp.get("orderId")
        tp_id = exit_resp.get("orderId")  # OCO response shape may differ — verify on demo
    except Exception as e:
        logger.warning("OCO placement failed (%s), falling back to separate SL/TP orders", e)
        exit_resp = await tradovate_client.place_separate_sl_and_tp(
            symbol=alert.symbol,
            action=exit_action,
            qty=config.DEFAULT_QTY,
            sl_price=alert.sl,
            tp_price=alert.tp,
        )
        sl_id = exit_resp["sl_order"].get("orderId")
        tp_id = exit_resp["tp_order"].get("orderId")

    logger.info(
        "Trade fully executed: %s %s entry=%s sl=%s tp=%s",
        entry_action, alert.symbol, entry_order_id, sl_id, tp_id
    )

    return OrderResult(
        success=True,
        entry_order_id=entry_order_id,
        sl_order_id=sl_id,
        tp_order_id=tp_id,
        message="Trade executed successfully",
    )


@app.get("/health")
async def health_check():
    return {"status": "ok", "authenticated": tradovate_client.access_token is not None}
