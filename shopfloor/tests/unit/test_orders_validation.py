import pytest
from pydantic import ValidationError

from shopfloor_api.models import CreateOrderRequest, OrderItemIn
from shopfloor_api.pricing import UnknownProductsError, price_order


def _req(**overrides):
    body = {"customer_id": "c-1", "items": [{"sku": "A", "quantity": 2}]}
    body.update(overrides)
    return CreateOrderRequest.model_validate(body)


def test_valid_request():
    assert _req().items == [OrderItemIn(sku="A", quantity=2)]


@pytest.mark.parametrize(
    "overrides",
    [
        {"items": []},
        {"items": [{"sku": "A", "quantity": 0}]},
        {"items": [{"sku": "A", "quantity": 1001}]},
        {"items": [{"sku": "", "quantity": 1}]},
        {"items": [{"sku": "A", "quantity": 1}, {"sku": "A", "quantity": 2}]},
        {"customer_id": ""},
        {"items": [{"sku": f"S{i}", "quantity": 1} for i in range(51)]},
        {"unexpected": "field"},
    ],
)
def test_invalid_requests(overrides):
    with pytest.raises(ValidationError):
        _req(**overrides)


def test_total_is_sum_of_quantity_times_price():
    items = [OrderItemIn(sku="A", quantity=3), OrderItemIn(sku="B", quantity=1)]
    priced, total = price_order(items, {"A": 1250, "B": 99, "C": 1})
    assert total == 3 * 1250 + 99
    assert [(p.sku, p.quantity, p.unit_price_cents) for p in priced] == [
        ("A", 3, 1250),
        ("B", 1, 99),
    ]


def test_all_unknown_skus_are_reported_together():
    items = [
        OrderItemIn(sku="Z", quantity=1),
        OrderItemIn(sku="A", quantity=1),
        OrderItemIn(sku="Y", quantity=1),
    ]
    with pytest.raises(UnknownProductsError) as exc_info:
        price_order(items, {"A": 100})
    assert exc_info.value.skus == ["Y", "Z"]
