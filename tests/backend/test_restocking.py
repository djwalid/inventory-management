"""
Tests for restocking order API endpoints.
"""
from datetime import datetime, timedelta

import pytest

import main


@pytest.fixture(autouse=True)
def reset_restock_orders():
    """Clear the in-memory restock orders so tests don't affect each other."""
    main.restock_orders.clear()
    yield
    main.restock_orders.clear()


@pytest.fixture
def forecasts_by_sku(client):
    """Demand forecasts keyed by SKU, used to compute expected values."""
    response = client.get("/api/demand")
    return {f["item_sku"]: f for f in response.json()}


class TestRestockingEndpoints:
    """Test suite for restocking-related endpoints."""

    def test_demand_forecasts_include_cost_and_lead_time(self, client):
        """Test that demand forecasts carry the fields restocking relies on."""
        response = client.get("/api/demand")
        assert response.status_code == 200

        for forecast in response.json():
            assert isinstance(forecast["unit_cost"], (int, float))
            assert forecast["unit_cost"] > 0
            assert isinstance(forecast["lead_time_days"], int)
            assert forecast["lead_time_days"] > 0

    def test_get_restock_orders_empty(self, client):
        """Test that no restock orders exist before any are submitted."""
        response = client.get("/api/restock-orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_restock_order(self, client, forecasts_by_sku):
        """Test submitting a valid restock order."""
        payload = {"budget": 10000, "items": [{"sku": "WDG-001", "quantity": 100}]}
        response = client.post("/api/restock-orders", json=payload)
        assert response.status_code == 201

        order = response.json()
        assert order["order_number"].startswith("RST-")
        assert order["status"] == "Submitted"
        assert order["budget"] == 10000
        assert len(order["items"]) == 1

        item = order["items"][0]
        expected_cost = forecasts_by_sku["WDG-001"]["unit_cost"]
        assert item["name"] == forecasts_by_sku["WDG-001"]["item_name"]
        assert item["unit_cost"] == expected_cost
        assert abs(item["line_total"] - 100 * expected_cost) < 0.01
        assert abs(order["total_value"] - 100 * expected_cost) < 0.01

    def test_restock_order_total_calculation(self, client, forecasts_by_sku):
        """Test that the total is computed from server prices across items."""
        items = [{"sku": "GSK-203", "quantity": 50}, {"sku": "FLT-405", "quantity": 20}]
        response = client.post("/api/restock-orders", json={"budget": 5000, "items": items})
        assert response.status_code == 201

        expected = sum(i["quantity"] * forecasts_by_sku[i["sku"]]["unit_cost"] for i in items)
        assert abs(response.json()["total_value"] - expected) < 0.01

    def test_restock_order_lead_time_is_longest_item(self, client, forecasts_by_sku):
        """Test that order lead time equals the slowest item's lead time."""
        items = [{"sku": "GSK-203", "quantity": 1}, {"sku": "MTR-304", "quantity": 1}]
        response = client.post("/api/restock-orders", json={"budget": 10000, "items": items})
        assert response.status_code == 201

        order = response.json()
        expected_lead = max(forecasts_by_sku[i["sku"]]["lead_time_days"] for i in items)
        assert order["lead_time_days"] == expected_lead

        submitted = datetime.fromisoformat(order["submitted_date"])
        expected_delivery = datetime.fromisoformat(order["expected_delivery"])
        assert expected_delivery - submitted == timedelta(days=expected_lead)

    def test_get_restock_orders_newest_first(self, client):
        """Test that submitted orders are listed newest first."""
        for qty in (1, 2):
            client.post("/api/restock-orders",
                        json={"budget": 1000, "items": [{"sku": "GSK-203", "quantity": qty}]})

        response = client.get("/api/restock-orders")
        assert response.status_code == 200

        data = response.json()
        assert len(data) == 2
        assert data[0]["order_number"].endswith("0002")
        assert data[1]["order_number"].endswith("0001")

    def test_create_restock_order_unknown_sku(self, client):
        """Test that an unknown SKU is rejected."""
        payload = {"budget": 1000, "items": [{"sku": "NOPE-999", "quantity": 1}]}
        response = client.post("/api/restock-orders", json=payload)
        assert response.status_code == 400
        assert "NOPE-999" in response.json()["detail"]

    @pytest.mark.parametrize("quantity", [0, -5])
    def test_create_restock_order_non_positive_quantity(self, client, quantity):
        """Test that zero or negative quantities are rejected."""
        payload = {"budget": 1000, "items": [{"sku": "GSK-203", "quantity": quantity}]}
        response = client.post("/api/restock-orders", json=payload)
        assert response.status_code == 400

    def test_create_restock_order_empty_items(self, client):
        """Test that an order with no items is rejected."""
        response = client.post("/api/restock-orders", json={"budget": 1000, "items": []})
        assert response.status_code == 400

    def test_create_restock_order_over_budget(self, client):
        """Test that an order exceeding the budget is rejected and not stored."""
        payload = {"budget": 100, "items": [{"sku": "MTR-304", "quantity": 1}]}
        response = client.post("/api/restock-orders", json=payload)
        assert response.status_code == 400
        assert "exceeds budget" in response.json()["detail"]

        assert client.get("/api/restock-orders").json() == []

    def test_create_restock_order_missing_fields(self, client):
        """Test that a malformed body fails Pydantic validation."""
        response = client.post("/api/restock-orders", json={"items": []})
        assert response.status_code == 422
