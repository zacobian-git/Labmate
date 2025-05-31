from flask import render_template
from flask_login import login_required
from app import db, app
from models import Bill
from datetime import datetime, timedelta

# Financial Reports and Analytics Routes

@app.route('/reports/financial')
@login_required
def financial_dashboard():
    from sqlalchemy import func, extract
    # Summary statistics using aggregation
    total_expenses = db.session.query(func.coalesce(func.sum(Bill.total_amount), 0)).scalar()
    pending_amount = db.session.query(func.coalesce(func.sum(Bill.total_amount), 0)).filter(Bill.payment_status == 'pending').scalar()
    paid_amount = db.session.query(func.coalesce(func.sum(Bill.total_amount), 0)).filter(Bill.payment_status == 'paid').scalar()
    paid_count = db.session.query(func.count()).filter(Bill.payment_status == 'paid').scalar()
    pending_count = db.session.query(func.count()).filter(Bill.payment_status == 'pending').scalar()
    total_count = db.session.query(func.count()).select_from(Bill).scalar()
    payment_rate = int((paid_count / total_count) * 100) if total_count else 0

    # Monthly expenses for the past year
    months = []
    monthly_expenses = []
    current_date = datetime.now()
    for i in range(11, -1, -1):
        month_date = current_date.replace(day=1) - timedelta(days=i*30)
        month_name = month_date.strftime('%b %Y')
        months.append(month_name)
        month_start = month_date.replace(day=1)
        if i > 0:
            next_month = month_date.replace(day=28) + timedelta(days=4)
            month_end = next_month.replace(day=1) - timedelta(days=1)
        else:
            month_end = current_date
        month_sum = db.session.query(func.coalesce(func.sum(Bill.total_amount), 0)).filter(Bill.date >= month_start.date(), Bill.date <= month_end.date()).scalar()
        monthly_expenses.append(month_sum)

    # Vendor-wise expenses (from PurchaseOrder table, not Bill)
    from models import Vendor, PurchaseOrder
    all_vendors = Vendor.query.order_by(Vendor.name).all()
    vendor_names = []
    vendor_expenses = []
    for vendor in all_vendors:
        # Only sum for purchase orders that are not cancelled
        total = db.session.query(func.coalesce(func.sum(PurchaseOrder.total), 0)).filter(PurchaseOrder.vendor_id == vendor.id, PurchaseOrder.status != 'cancelled').scalar()
        vendor_names.append(vendor.name)
        vendor_expenses.append(float(total) if total else 0)

    # Recent bills
    recent_bills = Bill.query.order_by(Bill.date.desc()).limit(10).all()

    return render_template('reports/financial_dashboard.html',
                          total_expenses=total_expenses,
                          pending_amount=pending_amount,
                          paid_amount=paid_amount,
                          payment_rate=payment_rate,
                          paid_count=paid_count,
                          pending_count=pending_count,
                          months=months,
                          monthly_expenses=monthly_expenses,
                          recent_bills=recent_bills,
                          vendor_names=vendor_names,
                          vendor_expenses=vendor_expenses,
                          vendors=all_vendors)