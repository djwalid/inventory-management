"""
Tests for reports API endpoints (quarterly performance and monthly trends).
"""
import pytest

from main import quarter_of


QUARTERLY = "/api/reports/quarterly"
MONTHLY = "/api/reports/monthly-trends"


class TestQuarterlyReportEndpoints:
    """Test suite for /api/reports/quarterly."""

    def test_get_all_quarterly_reports(self, client):
        """Test getting quarterly reports without filters."""
        response = client.get(QUARTERLY)
        assert response.status_code == 200

        data = response.json()
        assert isinstance(data, list)
        assert len(data) > 0

        for quarter in data:
            for field in ("quarter", "total_orders", "total_revenue",
                          "delivered_orders", "avg_order_value", "fulfillment_rate"):
                assert field in quarter
            assert isinstance(quarter["total_orders"], int)
            assert isinstance(quarter["total_revenue"], (int, float))
            assert 0 <= quarter["fulfillment_rate"] <= 100

    def test_quarterly_reports_sorted(self, client):
        """Test that quarters are returned in chronological order."""
        quarters = [q["quarter"] for q in client.get(QUARTERLY).json()]
        assert quarters == sorted(quarters)

    def test_quarterly_totals_match_orders(self, client):
        """Test that quarterly totals add up to the unfiltered orders list."""
        orders = client.get("/api/orders").json()
        quarters = client.get(QUARTERLY).json()

        assert sum(q["total_orders"] for q in quarters) == len(orders)
        assert abs(sum(q["total_revenue"] for q in quarters)
                   - sum(o["total_value"] for o in orders)) < 0.01

    def test_quarterly_calculations(self, client):
        """Test avg order value and fulfillment rate derive from the totals."""
        for q in client.get(QUARTERLY).json():
            assert abs(q["avg_order_value"] - q["total_revenue"] / q["total_orders"]) < 0.01
            expected_rate = q["delivered_orders"] / q["total_orders"] * 100
            assert abs(q["fulfillment_rate"] - expected_rate) < 0.1

    @pytest.mark.parametrize("query", [
        "warehouse=Tokyo",
        "category=Sensors",
        "status=Delivered",
        "month=2025-03",
        "month=Q2-2025",
        "warehouse=San Francisco&category=Sensors&status=Shipped",
    ])
    def test_get_quarterly_reports_filtered_matches_orders(self, client, query):
        """Test each filter narrows the report exactly as it narrows /api/orders."""
        orders = client.get(f"/api/orders?{query}").json()
        quarters = client.get(f"{QUARTERLY}?{query}").json()

        assert sum(q["total_orders"] for q in quarters) == len(orders)
        assert abs(sum(q["total_revenue"] for q in quarters)
                   - sum(o["total_value"] for o in orders)) < 0.01

    def test_get_quarterly_reports_by_month_single_quarter(self, client):
        """Test that a single-month filter yields only that month's quarter."""
        data = client.get(f"{QUARTERLY}?month=2025-05").json()
        assert [q["quarter"] for q in data] == ["Q2-2025"]

    def test_get_quarterly_reports_all_is_unfiltered(self, client):
        """Test that 'all' values behave like no filter."""
        unfiltered = client.get(QUARTERLY).json()
        all_values = client.get(
            f"{QUARTERLY}?warehouse=all&category=all&status=all&month=all"
        ).json()
        assert all_values == unfiltered

    def test_get_quarterly_reports_no_matches(self, client):
        """Test that a filter with no matching orders returns an empty list."""
        response = client.get(f"{QUARTERLY}?warehouse=Nowhere")
        assert response.status_code == 200
        assert response.json() == []


class TestMonthlyTrendEndpoints:
    """Test suite for /api/reports/monthly-trends."""

    def test_get_all_monthly_trends(self, client):
        """Test getting monthly trends without filters."""
        response = client.get(MONTHLY)
        assert response.status_code == 200

        data = response.json()
        assert isinstance(data, list)
        assert len(data) > 0

        for month in data:
            for field in ("month", "order_count", "revenue", "delivered_count"):
                assert field in month
            assert len(month["month"]) == 7 and month["month"][4] == "-"
            assert month["delivered_count"] <= month["order_count"]

    def test_monthly_trends_sorted(self, client):
        """Test that months are returned in chronological order."""
        months = [m["month"] for m in client.get(MONTHLY).json()]
        assert months == sorted(months)

    @pytest.mark.parametrize("query", [
        "warehouse=London",
        "category=Actuators",
        "status=Backordered",
        "month=Q1-2025",
        "warehouse=Tokyo&status=Delivered",
    ])
    def test_get_monthly_trends_filtered_matches_orders(self, client, query):
        """Test each filter narrows the trends exactly as it narrows /api/orders."""
        orders = client.get(f"/api/orders?{query}").json()
        months = client.get(f"{MONTHLY}?{query}").json()

        assert sum(m["order_count"] for m in months) == len(orders)
        assert abs(sum(m["revenue"] for m in months)
                   - sum(o["total_value"] for o in orders)) < 0.01

    def test_get_monthly_trends_by_month(self, client):
        """Test that a single-month filter returns only that month."""
        data = client.get(f"{MONTHLY}?month=2025-07").json()
        assert [m["month"] for m in data] == ["2025-07"]

    def test_get_monthly_trends_by_quarter(self, client):
        """Test that a quarter filter returns only that quarter's months."""
        data = client.get(f"{MONTHLY}?month=Q3-2025").json()
        assert data
        assert {m["month"] for m in data} <= {"2025-07", "2025-08", "2025-09"}


class TestQuarterOf:
    """Unit tests for the quarter_of helper."""

    @pytest.mark.parametrize("date,expected", [
        ("2025-01-08T10:19:00", "Q1-2025"),
        ("2025-03-31T23:59:59", "Q1-2025"),
        ("2025-04-01T00:00:00", "Q2-2025"),
        ("2025-09-15", "Q3-2025"),
        ("2025-12-31", "Q4-2025"),
        ("2026-02-01", "Q1-2026"),
    ])
    def test_quarter_of_valid_dates(self, date, expected):
        """Test quarters derive from the date, for any year."""
        assert quarter_of(date) == expected

    @pytest.mark.parametrize("date", ["", "not-a-date", "2025-13-01", None])
    def test_quarter_of_invalid_dates(self, date):
        """Test unparseable dates return None instead of raising."""
        assert quarter_of(date) is None
