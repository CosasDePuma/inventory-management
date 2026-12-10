import json
import math
import os
import threading
from datetime import datetime, timedelta

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional
from pydantic import BaseModel, Field
from mock_data import inventory_items, orders, demand_forecasts, backlog_items, spending_summary, monthly_spending, category_spending, recent_transactions, purchase_orders

app = FastAPI(title="Factory Inventory Management System")

# Quarter mapping for date filtering
QUARTER_MAP = {
    'Q1-2025': ['2025-01', '2025-02', '2025-03'],
    'Q2-2025': ['2025-04', '2025-05', '2025-06'],
    'Q3-2025': ['2025-07', '2025-08', '2025-09'],
    'Q4-2025': ['2025-10', '2025-11', '2025-12']
}

def filter_by_month(items: list, month: Optional[str]) -> list:
    """Filter items by month/quarter based on order_date field"""
    if not month or month == 'all':
        return items

    if month.startswith('Q'):
        # Handle quarters
        if month in QUARTER_MAP:
            months = QUARTER_MAP[month]
            return [item for item in items if any(m in item.get('order_date', '') for m in months)]
    else:
        # Direct month match
        return [item for item in items if month in item.get('order_date', '')]

    return items

def apply_filters(items: list, warehouse: Optional[str] = None, category: Optional[str] = None,
                 status: Optional[str] = None) -> list:
    """Apply common filters to a list of items"""
    filtered = items

    if warehouse and warehouse != 'all':
        filtered = [item for item in filtered if item.get('warehouse') == warehouse]

    if category and category != 'all':
        filtered = [item for item in filtered if item.get('category', '').lower() == category.lower()]

    if status and status != 'all':
        filtered = [item for item in filtered if item.get('status', '').lower() == status.lower()]

    return filtered

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Data models
class InventoryItem(BaseModel):
    id: str
    sku: str
    name: str
    category: str
    warehouse: str
    quantity_on_hand: int
    reorder_point: int
    unit_cost: float
    location: str
    last_updated: str

class Order(BaseModel):
    id: str
    order_number: str
    customer: str
    items: List[dict]
    status: str
    order_date: str
    expected_delivery: str
    total_value: float
    actual_delivery: Optional[str] = None
    warehouse: Optional[str] = None
    category: Optional[str] = None

class DemandForecast(BaseModel):
    id: str
    item_sku: str
    item_name: str
    current_demand: int
    forecasted_demand: int
    trend: str
    period: str
    quantity_on_hand: int
    unit_cost: float
    lead_time_days: int

class BacklogItem(BaseModel):
    id: str
    order_id: str
    item_sku: str
    item_name: str
    quantity_needed: int
    quantity_available: int
    days_delayed: int
    priority: str
    has_purchase_order: Optional[bool] = False

class PurchaseOrder(BaseModel):
    id: str
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    status: str
    created_date: str
    notes: Optional[str] = None

class CreatePurchaseOrderRequest(BaseModel):
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    notes: Optional[str] = None

class RestockRecommendation(BaseModel):
    item_sku: str
    item_name: str
    trend: str
    forecasted_demand: int
    quantity_on_hand: int
    shortfall: int
    recommended_quantity: int
    unit_cost: float
    line_total: float
    lead_time_days: int
    partial: bool

class RestockRecommendationResponse(BaseModel):
    budget: float
    total_cost: float
    remaining_budget: float
    max_budget: float
    items: List[RestockRecommendation]
    unfunded_items: List[RestockRecommendation]

class RestockOrderLineRequest(BaseModel):
    item_sku: str
    quantity: int = Field(gt=0)

class CreateRestockOrderRequest(BaseModel):
    budget: float = Field(ge=0)
    items: List[RestockOrderLineRequest] = Field(min_length=1)

class RestockOrderLine(BaseModel):
    item_sku: str
    item_name: str
    quantity: int
    unit_cost: float
    line_total: float
    lead_time_days: int

class RestockOrder(BaseModel):
    id: str
    order_number: str
    status: str
    submitted_at: str
    budget: float
    total_value: float
    lead_time_days: int
    expected_delivery: str
    items: List[RestockOrderLine]

# Restocking orders are persisted to a JSON file so they survive server restarts.
# The path is a module-level variable so tests can point it at a temp file.
RESTOCK_ORDERS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'restock_orders.json')
_restock_lock = threading.Lock()

# Lower rank is restocked first when the budget cannot cover every shortfall.
TREND_PRIORITY = {'increasing': 0, 'stable': 1, 'decreasing': 2}

def load_restock_orders() -> list:
    """Read submitted restocking orders; a missing or empty file means no orders yet."""
    if not os.path.exists(RESTOCK_ORDERS_FILE):
        return []
    with open(RESTOCK_ORDERS_FILE, 'r') as f:
        content = f.read().strip()
    return json.loads(content) if content else []

def save_restock_orders(orders_list: list) -> None:
    """Write orders atomically (temp file + rename) so a crash never leaves half a file."""
    tmp_path = RESTOCK_ORDERS_FILE + '.tmp'
    with open(tmp_path, 'w') as f:
        json.dump(orders_list, f, indent=2)
        f.write('\n')
    os.replace(tmp_path, RESTOCK_ORDERS_FILE)

def build_restock_recommendations(budget: float) -> dict:
    """
    Recommend restocking quantities from the demand forecast within a budget.

    Shortfall = forecasted demand - stock on hand. Items are ranked by trend
    (increasing first) and then by shortfall value, and funded greedily: each item
    gets as many units as the remaining budget allows, so the last funded line may be
    partial and a cheaper item further down can still use leftover budget.
    """
    candidates = []
    for f in demand_forecasts:
        shortfall = f['forecasted_demand'] - f['quantity_on_hand']
        if shortfall > 0:
            candidates.append((f, shortfall))

    candidates.sort(key=lambda c: (TREND_PRIORITY.get(c[0]['trend'], 99), -c[1] * c[0]['unit_cost']))
    max_budget = round(sum(f['unit_cost'] * shortfall for f, shortfall in candidates), 2)

    remaining = budget
    items, unfunded = [], []
    for f, shortfall in candidates:
        # Small epsilon so float rounding never drops a unit that exactly fits.
        affordable = math.floor((remaining + 1e-9) / f['unit_cost'])
        quantity = min(shortfall, affordable)
        line = {
            'item_sku': f['item_sku'],
            'item_name': f['item_name'],
            'trend': f['trend'],
            'forecasted_demand': f['forecasted_demand'],
            'quantity_on_hand': f['quantity_on_hand'],
            'shortfall': shortfall,
            'recommended_quantity': quantity,
            'unit_cost': f['unit_cost'],
            'line_total': round(quantity * f['unit_cost'], 2),
            'lead_time_days': f['lead_time_days'],
            'partial': 0 < quantity < shortfall,
        }
        if quantity > 0:
            items.append(line)
            remaining -= line['line_total']
        else:
            unfunded.append(line)

    total_cost = round(sum(i['line_total'] for i in items), 2)
    return {
        'budget': budget,
        'total_cost': total_cost,
        'remaining_budget': round(budget - total_cost, 2),
        'max_budget': max_budget,
        'items': items,
        'unfunded_items': unfunded,
    }

# API endpoints
@app.get("/")
def root():
    return {"message": "Factory Inventory Management System API", "version": "1.0.0"}

@app.get("/api/inventory", response_model=List[InventoryItem])
def get_inventory(
    warehouse: Optional[str] = None,
    category: Optional[str] = None
):
    """Get all inventory items with optional filtering"""
    return apply_filters(inventory_items, warehouse, category)

@app.get("/api/inventory/{item_id}", response_model=InventoryItem)
def get_inventory_item(item_id: str):
    """Get a specific inventory item"""
    item = next((item for item in inventory_items if item["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item

@app.get("/api/orders", response_model=List[Order])
def get_orders(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get all orders with optional filtering"""
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)
    return filtered_orders

@app.get("/api/orders/{order_id}", response_model=Order)
def get_order(order_id: str):
    """Get a specific order"""
    order = next((order for order in orders if order["id"] == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order

@app.get("/api/demand", response_model=List[DemandForecast])
def get_demand_forecasts():
    """Get demand forecasts"""
    return demand_forecasts

@app.get("/api/backlog", response_model=List[BacklogItem])
def get_backlog():
    """Get backlog items with purchase order status"""
    # Add has_purchase_order flag to each backlog item
    result = []
    for item in backlog_items:
        item_dict = dict(item)
        # Check if this backlog item has a purchase order
        has_po = any(po["backlog_item_id"] == item["id"] for po in purchase_orders)
        item_dict["has_purchase_order"] = has_po
        result.append(item_dict)
    return result

@app.get("/api/restocking/recommendations", response_model=RestockRecommendationResponse)
def get_restock_recommendations(budget: float = 0):
    """Recommend items to restock from the demand forecast within the given budget."""
    if budget < 0:
        raise HTTPException(status_code=400, detail="Budget must be zero or greater")
    return build_restock_recommendations(budget)

@app.get("/api/restocking/orders", response_model=List[RestockOrder])
def get_restock_orders():
    """Get submitted restocking orders, newest first."""
    return sorted(load_restock_orders(), key=lambda o: o['submitted_at'], reverse=True)

@app.post("/api/restocking/orders", response_model=RestockOrder, status_code=201)
def create_restock_order(request: CreateRestockOrderRequest):
    """
    Submit a restocking order. Prices and lead times come from the server data, never
    from the client, and the order total must fit within the stated budget.
    """
    forecasts_by_sku = {f['item_sku']: f for f in demand_forecasts}
    seen_skus = set()
    lines = []
    for line in request.items:
        forecast = forecasts_by_sku.get(line.item_sku)
        if not forecast:
            raise HTTPException(status_code=404, detail=f"Item {line.item_sku} not found in demand forecast")
        if line.item_sku in seen_skus:
            raise HTTPException(status_code=400, detail=f"Item {line.item_sku} appears more than once")
        seen_skus.add(line.item_sku)
        lines.append({
            'item_sku': forecast['item_sku'],
            'item_name': forecast['item_name'],
            'quantity': line.quantity,
            'unit_cost': forecast['unit_cost'],
            'line_total': round(line.quantity * forecast['unit_cost'], 2),
            'lead_time_days': forecast['lead_time_days'],
        })

    total_value = round(sum(l['line_total'] for l in lines), 2)
    if total_value > request.budget + 0.005:
        raise HTTPException(
            status_code=400,
            detail=f"Order total {total_value:.2f} exceeds budget {request.budget:.2f}"
        )

    # The order arrives when its slowest line arrives.
    lead_time_days = max(l['lead_time_days'] for l in lines)
    now = datetime.now().replace(microsecond=0)

    with _restock_lock:
        existing = load_restock_orders()
        next_number = len(existing) + 1
        order = {
            'id': f"rst-{next_number}",
            'order_number': f"RST-{now.year}-{next_number:04d}",
            'status': 'Submitted',
            'submitted_at': now.isoformat(),
            'budget': request.budget,
            'total_value': total_value,
            'lead_time_days': lead_time_days,
            'expected_delivery': (now + timedelta(days=lead_time_days)).isoformat(),
            'items': lines,
        }
        existing.append(order)
        save_restock_orders(existing)

    return order

@app.get("/api/dashboard/summary")
def get_dashboard_summary(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get summary statistics for dashboard with optional filtering"""
    # Filter inventory
    filtered_inventory = apply_filters(inventory_items, warehouse, category)

    # Filter orders
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)

    total_inventory_value = sum(item["quantity_on_hand"] * item["unit_cost"] for item in filtered_inventory)
    low_stock_items = len([item for item in filtered_inventory if item["quantity_on_hand"] <= item["reorder_point"]])
    pending_orders = len([order for order in filtered_orders if order["status"] in ["Processing", "Backordered"]])
    total_backlog_items = len(backlog_items)

    return {
        "total_inventory_value": round(total_inventory_value, 2),
        "low_stock_items": low_stock_items,
        "pending_orders": pending_orders,
        "total_backlog_items": total_backlog_items,
        "total_orders_value": sum(order["total_value"] for order in filtered_orders)
    }

@app.get("/api/spending/summary")
def get_spending_summary():
    """Get spending summary statistics"""
    return spending_summary

@app.get("/api/spending/monthly")
def get_monthly_spending():
    """Get monthly spending breakdown"""
    return monthly_spending

@app.get("/api/spending/categories")
def get_category_spending():
    """Get spending by category"""
    return category_spending

@app.get("/api/spending/transactions")
def get_recent_transactions():
    """Get recent transactions"""
    return recent_transactions

def _filtered_report_orders(warehouse, category, status, month) -> list:
    """Orders after the global filter bar's filters, shared by the report endpoints."""
    return filter_by_month(apply_filters(orders, warehouse, category, status), month)

def _quarter_of(order_date: str) -> Optional[tuple]:
    """(year, quarter) for a YYYY-MM-DD date, or None when the date is malformed."""
    try:
        year, month = int(order_date[:4]), int(order_date[5:7])
    except (ValueError, TypeError):
        return None
    if not 1 <= month <= 12:
        return None
    return year, (month - 1) // 3 + 1

@app.get("/api/reports/quarterly")
def get_quarterly_reports(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get quarterly performance reports, honoring the global filters."""
    quarters = {}

    for order in _filtered_report_orders(warehouse, category, status, month):
        key = _quarter_of(order.get('order_date', ''))
        if key is None:
            continue

        if key not in quarters:
            quarters[key] = {
                'quarter': f'Q{key[1]}-{key[0]}',
                'total_orders': 0,
                'total_revenue': 0,
                'delivered_orders': 0,
                'avg_order_value': 0,
                'fulfillment_rate': 0
            }

        data = quarters[key]
        data['total_orders'] += 1
        data['total_revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            data['delivered_orders'] += 1

    # Sort chronologically by (year, quarter); the label string would sort Q1-2026 before Q2-2025.
    result = []
    for key in sorted(quarters):
        data = quarters[key]
        data['total_revenue'] = round(data['total_revenue'], 2)
        data['avg_order_value'] = round(data['total_revenue'] / data['total_orders'], 2)
        data['fulfillment_rate'] = round((data['delivered_orders'] / data['total_orders']) * 100, 1)
        result.append(data)
    return result

@app.get("/api/reports/monthly-trends")
def get_monthly_trends(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get month-over-month trends, honoring the global filters."""
    months = {}

    for order in _filtered_report_orders(warehouse, category, status, month):
        order_date = order.get('order_date', '')
        if _quarter_of(order_date) is None:
            continue

        key = order_date[:7]  # YYYY-MM
        if key not in months:
            months[key] = {
                'month': key,
                'order_count': 0,
                'revenue': 0,
                'delivered_count': 0
            }

        months[key]['order_count'] += 1
        months[key]['revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            months[key]['delivered_count'] += 1

    result = sorted(months.values(), key=lambda x: x['month'])
    for data in result:
        data['revenue'] = round(data['revenue'], 2)
    return result

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
