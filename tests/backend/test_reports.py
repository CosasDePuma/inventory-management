"""
Tests for the report endpoints and their support for the global filters.
"""
import pytest


REPORT_ENDPOINTS = ["/api/reports/quarterly", "/api/reports/monthly-trends"]


def _order_totals(client, params=None):
    orders = client.get("/api/orders", params=params or {}).json()
    return len(orders), round(sum(o["total_value"] for o in orders), 2)


class TestQuarterlyReports:
    def test_unfiltered_totals_match_orders(self, client):
        data = client.get("/api/reports/quarterly").json()
        count, revenue = _order_totals(client)
        assert sum(q["total_orders"] for q in data) == count
        assert sum(q["total_revenue"] for q in data) == pytest.approx(revenue, abs=0.05)

    def test_quarters_sorted_and_well_formed(self, client):
        data = client.get("/api/reports/quarterly").json()
        assert [q["quarter"] for q in data] == ["Q1-2025", "Q2-2025", "Q3-2025", "Q4-2025"]
        for q in data:
            assert q["avg_order_value"] == pytest.approx(q["total_revenue"] / q["total_orders"], abs=0.01)
            assert 0 <= q["fulfillment_rate"] <= 100

    def test_status_filter(self, client):
        data = client.get("/api/reports/quarterly", params={"status": "Delivered"}).json()
        assert all(q["fulfillment_rate"] == 100.0 for q in data)
        count, _ = _order_totals(client, {"status": "Delivered"})
        assert sum(q["total_orders"] for q in data) == count


class TestMonthlyTrends:
    def test_unfiltered_totals_match_orders(self, client):
        data = client.get("/api/reports/monthly-trends").json()
        count, revenue = _order_totals(client)
        assert sum(m["order_count"] for m in data) == count
        assert sum(m["revenue"] for m in data) == pytest.approx(revenue, abs=0.05)
        assert [m["month"] for m in data] == sorted(m["month"] for m in data)

    def test_month_filter_returns_only_that_month(self, client):
        data = client.get("/api/reports/monthly-trends", params={"month": "2025-01"}).json()
        assert [m["month"] for m in data] == ["2025-01"]

    def test_quarter_filter(self, client):
        data = client.get("/api/reports/monthly-trends", params={"month": "Q2-2025"}).json()
        assert [m["month"] for m in data] == ["2025-04", "2025-05", "2025-06"]


@pytest.mark.parametrize("endpoint", REPORT_ENDPOINTS)
@pytest.mark.parametrize("params", [
    {"warehouse": "Tokyo"},
    {"category": "Sensors"},
    {"warehouse": "San Francisco", "status": "Shipped"},
    {"month": "2025-03", "category": "Actuators"},
])
def test_filters_match_orders_endpoint(client, endpoint, params):
    """Each report agrees with /api/orders under the same filters."""
    data = client.get(endpoint, params=params).json()
    count_key = "total_orders" if "quarterly" in endpoint else "order_count"
    revenue_key = "total_revenue" if "quarterly" in endpoint else "revenue"
    count, revenue = _order_totals(client, params)
    assert sum(row[count_key] for row in data) == count
    assert sum(row[revenue_key] for row in data) == pytest.approx(revenue, abs=0.05)


@pytest.mark.parametrize("endpoint", REPORT_ENDPOINTS)
def test_filter_with_no_matches_returns_empty(client, endpoint):
    response = client.get(endpoint, params={"warehouse": "Nowhere"})
    assert response.status_code == 200
    assert response.json() == []
