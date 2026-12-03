"""Order validation against the catalogue and total calculation."""

from collections.abc import Mapping, Sequence

from shopfloor_api.models import OrderItem, OrderItemIn


class UnknownProductsError(Exception):
    """One or more SKUs are not in the catalogue or are no longer active."""

    def __init__(self, skus: list[str]) -> None:
        super().__init__(f"unknown or inactive skus: {', '.join(skus)}")
        self.skus = skus


def price_order(
    items: Sequence[OrderItemIn], active_prices: Mapping[str, int]
) -> tuple[list[OrderItem], int]:
    """Price each line from ``active_prices`` (sku -> unit price in cents).

    Raises UnknownProductsError listing every SKU that cannot be sold, so the
    client can fix the whole order in one round trip.
    """
    unknown = sorted({item.sku for item in items if item.sku not in active_prices})
    if unknown:
        raise UnknownProductsError(unknown)
    priced = [
        OrderItem(sku=item.sku, quantity=item.quantity, unit_price_cents=active_prices[item.sku])
        for item in items
    ]
    total = sum(line.quantity * line.unit_price_cents for line in priced)
    return priced, total
