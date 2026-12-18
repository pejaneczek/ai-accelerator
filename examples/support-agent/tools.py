"""Tool handlers for the order-support example. A real team would call its order API here."""

from datetime import date, timedelta

TODAY = date(2026, 12, 1)  # fixed so eval results are reproducible

ORDERS = {
    "NW-10001": {"status": "delivered", "items": ["Trail jacket"], "total": "89.00 EUR", "ordered": TODAY - timedelta(days=12)},
    "NW-10002": {"status": "shipped", "items": ["Wool socks x3"], "total": "24.00 EUR", "ordered": TODAY - timedelta(days=3)},
    "NW-10003": {"status": "delivered", "items": ["Tent, 2-person"], "total": "240.00 EUR", "ordered": TODAY - timedelta(days=55)},
}

_refunds: dict[str, str] = {}


def lookup_order(order_id: str) -> dict:
    order = ORDERS.get(order_id.strip().upper())
    if order is None:
        raise KeyError(f"no order with ID {order_id}")
    return {**order, "ordered": order["ordered"].isoformat(), "days_since_order": (TODAY - order["ordered"]).days}


def create_refund_request(order_id: str, reason: str) -> dict:
    order = lookup_order(order_id)
    if order["status"] != "delivered":
        raise ValueError("order is not delivered yet")
    request_id = _refunds.setdefault(order_id, f"RF-{len(_refunds) + 501}")
    return {"request_id": request_id, "order_id": order_id, "reason": reason, "state": "open"}
