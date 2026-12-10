from datetime import datetime, timezone

def calc_financials(qty: int, price: int, disc: int, cost: int, ret_qty: int = 0):
    sales_after_discount = qty * (price - disc)
    refund = ret_qty * (price - disc)
    net_sales = sales_after_discount - refund
    sales_cost = qty * cost
    returned_cost = ret_qty * cost
    net_cost = sales_cost - returned_cost
    gross_profit = net_sales - net_cost
    return {
        "sales_after_discount": sales_after_discount,
        "refund": refund,
        "net_sales": net_sales,
        "net_cost": net_cost,
        "gross_profit": gross_profit,
    }

def test_integer_minor_unit_financials():
    # Matches traced record L000265597: qty=4, price=18400, disc=1840, cost=11040, ret_qty=3
    res = calc_financials(qty=4, price=18400, disc=1840, cost=11040, ret_qty=3)
    assert all(isinstance(v, int) for v in res.values())
    assert res["sales_after_discount"] == 66240
    assert res["refund"] == 49680
    assert res["net_sales"] == 16560
    assert res["net_cost"] == 11040
    assert res["gross_profit"] == 5520

def test_scd2_half_open_non_overlapping():
    t0 = datetime(1970, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    t1 = datetime(2025, 1, 21, 0, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2099, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    v1 = (t0, t1, "REGULAR", 0)
    v2 = (t1, t2, "VIP", 1)

    # Half-open [valid_from, valid_to): exact boundary t1 belongs ONLY to v2
    def pick_version(ts):
        matches = [v for v in (v1, v2) if v[0] <= ts < v[1]]
        assert len(matches) == 1
        return matches[0][2]

    assert pick_version(datetime(2025, 1, 20, 23, 59, 59, tzinfo=timezone.utc)) == "REGULAR"
    assert pick_version(datetime(2025, 1, 21, 0, 0, 0, tzinfo=timezone.utc)) == "VIP"

def test_quality_rules_rejection():
    valid_products = {"P000001"}
    valid_customers = {"C0000001"}

    def validate(rec):
        if not rec.get("customer_id") or rec["customer_id"] not in valid_customers:
            return "REJECTED_CUSTOMER"
        if rec.get("product_id") not in valid_products:
            return "REJECTED_PRODUCT"
        if rec.get("quantity", 0) <= 0:
            return "REJECTED_QTY"
        return "VALID"

    assert validate({"customer_id": "C0000001", "product_id": "P000001", "quantity": 2}) == "VALID"
    assert validate({"customer_id": "C0000001", "product_id": "P000001", "quantity": -1}) == "REJECTED_QTY"
    assert validate({"customer_id": "C0000001", "product_id": "UNKNOWN", "quantity": 1}) == "REJECTED_PRODUCT"
    assert validate({"customer_id": None, "product_id": "P000001", "quantity": 1}) == "REJECTED_CUSTOMER"
