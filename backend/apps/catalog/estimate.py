"""Estimate goods selected by the caller, never sum the entire search result."""

from .contracts import ProductDTO


def estimate_products(items: list[tuple[ProductDTO, int]]) -> dict:
    if not items:
        raise ValueError("Select at least one product")
    lines = []
    regular_total: int | None = 0
    total: int | None = 0
    uses_pay = False
    city = items[0][0].region
    for item, quantity in items:
        if type(quantity) is not int or quantity < 1 or item.region != city:
            raise ValueError("Expected positive quantities and a single city")
        if item.availability is False or item.delivery_confirmed is False:
            raise ValueError("Product unavailable")
        uses_pay |= item.price_type == "pay"
        subtotal = item.price_kopecks * quantity if item.price_kopecks is not None else None
        total = None if subtotal is None or total is None else total + subtotal
        if item.price_regular is None or regular_total is None:
            regular_total = None
        else:
            regular_total += item.price_regular * quantity
        lines.append(
            {"product": item.to_dict(), "quantity": quantity, "subtotal_kopecks": subtotal}
        )
    # Shipping is an order-level quote. No confirmed aggregate quote in this flow.
    return {
        "lines": lines,
        "label": "Итого с Яндекс Пэй" if uses_pay else "Итого",
        "total_kopecks": total,
        "total_without_pay_kopecks": regular_total,
        "delivery_kopecks": None,
        "total_with_delivery_kopecks": None,
    }
