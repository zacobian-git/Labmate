from flask import render_template
from flask_login import login_required
from models import Bill, Vendor
from app import db
from app import app

# Bill Management Routes

@app.route('/bills')
@login_required
def bills():
    # Get all bills for display
    bills = Bill.query.order_by(Bill.date.desc()).all()
    vendors = Vendor.query.all()

    # Calculate summary statistics using database aggregation
    from sqlalchemy import func
    pending_amount = db.session.query(func.coalesce(func.sum(Bill.total_amount), 0)).filter(Bill.payment_status == 'pending').scalar()
    paid_amount = db.session.query(func.coalesce(func.sum(Bill.total_amount), 0)).filter(Bill.payment_status == 'paid').scalar()

    return render_template('purchasing/bills.html', 
                          bills=bills, 
                          vendors=vendors,
                          pending_amount=pending_amount,
                          paid_amount=paid_amount)

@app.route('/bills/add', methods=['GET', 'POST'])
@login_required
def add_bill():
    form = BillForm()
    vendors = Vendor.query.all()
    purchase_orders = PurchaseOrder.query.filter_by(status='sent').all()
    
    if form.validate_on_submit():
        # Handle file upload
        file_path = None
        if form.bill_file.data:
            file = form.bill_file.data
            filename = secure_filename(file.filename)
            # Create a unique filename to avoid collisions
            unique_filename = f"{uuid.uuid4()}_{filename}"
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], 'bills', unique_filename)
            
            # Ensure the directory exists
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            file.save(file_path)
        
        bill = Bill(
            vendor_id=form.vendor_id.data,
            po_id=form.po_id.data if form.po_id.data else None,
            date=form.date.data,
            bill_number=form.bill_number.data,
            total_amount=form.total_amount.data,
            tax=form.tax.data,
            shipping=form.shipping.data,
            payment_status=form.payment_status.data,
            payment_method=form.payment_method.data if form.payment_status.data == 'paid' else None,
            payment_date=form.payment_date.data if form.payment_status.data == 'paid' else None,
            notes=form.notes.data,
            file_path=file_path
        )
        
        db.session.add(bill)
        db.session.commit()
        
        flash('Bill added successfully', 'success')
        return redirect(url_for('bills'))
    
    return render_template('purchasing/add_bill.html', 
                          form=form, 
                          vendors=vendors,
                          purchase_orders=purchase_orders)

@app.route('/bills/view/<int:bill_id>')
@login_required
def view_bill(bill_id):
    bill = Bill.query.get_or_404(bill_id)
    return render_template('purchasing/view_bill.html', bill=bill)

@app.route('/bills/edit/<int:bill_id>', methods=['GET', 'POST'])
@login_required
def edit_bill(bill_id):
    bill = Bill.query.get_or_404(bill_id)
    form = BillForm(obj=bill)
    vendors = Vendor.query.all()
    purchase_orders = PurchaseOrder.query.filter_by(status='sent').all()
    
    if form.validate_on_submit():
        # Handle file upload if a new file is provided
        if form.bill_file.data:
            # Delete old file if it exists
            if bill.file_path and os.path.exists(bill.file_path):
                os.remove(bill.file_path)
                
            file = form.bill_file.data
            filename = secure_filename(file.filename)
            unique_filename = f"{uuid.uuid4()}_{filename}"
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], 'bills', unique_filename)
            
            # Ensure the directory exists
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            file.save(file_path)
            bill.file_path = file_path
        
        bill.vendor_id = form.vendor_id.data
        bill.po_id = form.po_id.data if form.po_id.data else None
        bill.date = form.date.data
        bill.bill_number = form.bill_number.data
        bill.total_amount = form.total_amount.data
        bill.tax = form.tax.data
        bill.shipping = form.shipping.data
        bill.payment_status = form.payment_status.data
        bill.payment_method = form.payment_method.data if form.payment_status.data == 'paid' else None
        bill.payment_date = form.payment_date.data if form.payment_status.data == 'paid' else None
        bill.notes = form.notes.data
        
        db.session.commit()
        flash('Bill updated successfully', 'success')
        return redirect(url_for('view_bill', bill_id=bill.id))
    
    return render_template('purchasing/add_bill.html', 
                          form=form, 
                          vendors=vendors,
                          purchase_orders=purchase_orders,
                          edit_mode=True,
                          bill=bill)

@app.route('/bills/mark_paid/<int:bill_id>')
@login_required
def mark_bill_paid(bill_id):
    bill = Bill.query.get_or_404(bill_id)
    bill.payment_status = 'paid'
    bill.payment_date = date.today()
    db.session.commit()
    
    flash('Bill marked as paid', 'success')
    return redirect(url_for('view_bill', bill_id=bill.id))

@app.route('/bills/download/<int:bill_id>')
@login_required
def download_bill_file(bill_id):
    bill = Bill.query.get_or_404(bill_id)
    
    if not bill.file_path or not os.path.exists(bill.file_path):
        flash('Bill file not found', 'danger')
        return redirect(url_for('view_bill', bill_id=bill.id))
    
    return send_file(bill.file_path, as_attachment=True)

@app.route('/bill_file/<filename>')
@login_required
def bill_file(filename):
    return send_from_directory(os.path.join(app.config['UPLOAD_FOLDER'], 'bills'), filename)
