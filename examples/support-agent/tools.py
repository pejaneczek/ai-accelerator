"""Tool handlers for the order-support example.

Handlers declare a `context` parameter to receive the deployment's scope and
credentials (never read from config or the environment directly) and call
context.touch(...) to record the data they read or wrote for the audit trail.
"""

import json
from datetime import date

TODAY = date(2026, 12, 1)  # fixed so eval results are reproducible; use date.today() in a real deployment

_refunds: dict[str, str] = {}


def _orders(context) -> dict:
    return json.loads(context.path("orders").read_text(encoding="utf-8"))


def lookup_order(order_id: str, context) -> dict:
    order_id = order_id.strip().upper()
    context.touch(f"orders.json#{order_id}")
    order = _orders(context).get(order_id)
    if order is None:
        raise KeyError(f"no order with ID {order_id}")
    days = (TODAY - date.fromisoformat(order["ordered"])).days
    window = context.params["refund_window_days"]
    return {
        **order,
        "order_id": order_id,
        "days_since_order": days,
        "refund_window_days": window,
        "refund_eligible": order["status"] == "delivered" and days <= window,
    }


def create_refund_request(order_id: str, reason: str, context) -> dict:
    order = lookup_order(order_id, context)
    if not order["refund_eligible"]:
        raise ValueError(
            f"order {order['order_id']} is not eligible: status {order['status']}, "
            f"{order['days_since_order']} days old, window {order['refund_window_days']} days"
        )
    token = context.credential("refund_api_token")  # a real deployment sends this to its refund API
    assert token, "refund_api_token is empty"
    context.touch(f"refund-api:POST /refunds ({order['order_id']})")
    request_id = _refunds.setdefault(order["order_id"], f"RF-{len(_refunds) + 501}")
    return {"request_id": request_id, "order_id": order["order_id"], "reason": reason, "state": "open"}
