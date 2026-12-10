"""
Tests for the restocking recommendation and order endpoints.
"""
import json

import pytest

import main


@pytest.fixture(autouse=True)
def isolated_orders_file(tmp_path, monkeypatch):
    """Point restock order storage at a temp file so tests never touch server/data."""
    path = tmp_path / "restock_orders.json"
    monkeypatch.setattr(main, "RESTOCK_ORDERS_FILE", str(path))
    return path


class TestRestockRecommendations:
    def test_zero_budget_recommends_nothing(self, client):
        data = client.get("/api/restocking/recommendations?budget=0").json()
        assert data["items"] == []
        assert data["total_cost"] == 0
        assert len(data["unfunded_items"]) > 0

    def test_negative_budget_rejected(self, client):
        assert client.get("/api/restocking/recommendations?budget=-1").status_code == 400

    def test_max_budget_funds_every_shortfall(self, client):
        max_budget = client.get("/api/restocking/recommendations").json()["max_budget"]
        data = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()
        assert data["unfunded_items"] == []
        assert all(i["recommended_quantity"] == i["shortfall"] for i in data["items"])
        assert data["total_cost"] == pytest.approx(max_budget)

    def test_items_without_shortfall_excluded(self, client):
        max_budget = client.get("/api/restocking/recommendations").json()["max_budget"]
        data = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()
        skus = {i["item_sku"] for i in data["items"]}
        # MTR-304 and PSU-501 have more stock than forecasted demand
        assert "MTR-304" not in skus
        assert "PSU-501" not in skus

    def test_total_never_exceeds_budget(self, client):
        for budget in [100, 1234.56, 5000, 20000, 40000]:
            data = client.get(f"/api/restocking/recommendations?budget={budget}").json()
            assert data["total_cost"] <= budget
            assert data["remaining_budget"] == pytest.approx(budget - data["total_cost"])

    def test_increasing_trend_funded_first(self, client):
        data = client.get("/api/restocking/recommendations?budget=5000").json()
        assert data["items"][0]["trend"] == "increasing"

    def test_partial_line_flagged(self, client):
        data = client.get("/api/restocking/recommendations?budget=5000").json()
        partial = [i for i in data["items"] if i["partial"]]
        assert partial
        assert all(0 < i["recommended_quantity"] < i["shortfall"] for i in partial)


class TestRestockOrders:
    def test_no_orders_initially(self, client):
        assert client.get("/api/restocking/orders").json() == []

    def test_create_order(self, client, isolated_orders_file):
        response = client.post("/api/restocking/orders", json={
            "budget": 10000,
            "items": [
                {"item_sku": "GSK-203", "quantity": 100},
                {"item_sku": "BRG-102", "quantity": 10},
            ],
        })
        assert response.status_code == 201
        order = response.json()
        assert order["status"] == "Submitted"
        assert order["total_value"] == pytest.approx(100 * 6.75 + 10 * 68.00)
        # Slowest line (BRG-102, 21 days) sets the order lead time
        assert order["lead_time_days"] == 21
        assert order["order_number"].startswith("RST-")

        stored = json.loads(isolated_orders_file.read_text())
        assert len(stored) == 1

        listed = client.get("/api/restocking/orders").json()
        assert [o["id"] for o in listed] == [order["id"]]

    def test_order_over_budget_rejected(self, client):
        response = client.post("/api/restocking/orders", json={
            "budget": 100,
            "items": [{"item_sku": "CTL-330", "quantity": 1}],
        })
        assert response.status_code == 400

    def test_unknown_sku_rejected(self, client):
        response = client.post("/api/restocking/orders", json={
            "budget": 1000,
            "items": [{"item_sku": "NOPE-000", "quantity": 1}],
        })
        assert response.status_code == 404

    def test_duplicate_sku_rejected(self, client):
        response = client.post("/api/restocking/orders", json={
            "budget": 1000,
            "items": [
                {"item_sku": "GSK-203", "quantity": 1},
                {"item_sku": "GSK-203", "quantity": 1},
            ],
        })
        assert response.status_code == 400

    @pytest.mark.parametrize("payload", [
        {"budget": 1000, "items": []},
        {"budget": 1000, "items": [{"item_sku": "GSK-203", "quantity": 0}]},
        {"budget": -5, "items": [{"item_sku": "GSK-203", "quantity": 1}]},
    ])
    def test_invalid_payload_rejected(self, client, payload):
        assert client.post("/api/restocking/orders", json=payload).status_code == 422

    def test_recommendation_round_trip(self, client):
        """Ordering exactly what was recommended always fits the budget."""
        rec = client.get("/api/restocking/recommendations?budget=7500").json()
        response = client.post("/api/restocking/orders", json={
            "budget": 7500,
            "items": [{"item_sku": i["item_sku"], "quantity": i["recommended_quantity"]} for i in rec["items"]],
        })
        assert response.status_code == 201
        assert response.json()["total_value"] == pytest.approx(rec["total_cost"])
