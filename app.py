# Imports
import os
from flask import Flask, render_template, redirect, url_for, flash, request, jsonify, send_file
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileAllowed
from wtforms import StringField, PasswordField, SubmitField, SelectField, IntegerField, FloatField, TextAreaField, DateField, BooleanField
from wtforms.validators import DataRequired, Email, EqualTo, Length, ValidationError, Optional, NumberRange
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from datetime import datetime, date, timedelta
import json
import uuid
from flask_mail import Mail, Message
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from io import BytesIO
from flask_migrate import Migrate
import pandas as pd

# App Configuration
app = Flask(__name__)

# Utility Functions
@app.template_filter('nl2br')
def nl2br_filter(s):
    if s is None:
        return ''
    return s.replace('\n', '<br>')

# Inventory Routes
@app.route('/low_stock')
@login_required
def low_stock():
    # Query for items below minimum stock level
    inventory_items = Inventory.query.filter(Inventory.quantity_in_stock <= Inventory.min_stock_alert).all()
    return render_template('inventory/low_stock.html', inventory_items=inventory_items)

# Request usage and approve request routes removed

# Movement history route removed as per requirements

# Item requests route removed

# Item Request Routes
@app.route('/new_item_requests')
@login_required
def new_item_requests():
    # Get requests based on user role
    my_requests = NewItemRequest.query.filter_by(requester_id=current_user.id).order_by(NewItemRequest.date_requested.desc()).all()
    
    # For admins and purchase managers, also get pending requests and all requests
    pending_requests = []
    all_requests = []
    if current_user.role in ['admin', 'purchase_manager']:
        pending_requests = NewItemRequest.query.filter_by(status='new').order_by(NewItemRequest.date_requested.desc()).all()
        all_requests = NewItemRequest.query.order_by(NewItemRequest.date_requested.desc()).all()
    
    return render_template('item_requests/view_requests.html', 
                          my_requests=my_requests,
                          pending_requests=pending_requests,
                          all_requests=all_requests)

@app.route('/mark_multiple_requests_received_page')
@login_required
def mark_multiple_requests_received_page():
    # Only admin and purchase manager can mark requests as received
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('Access denied. Admin or purchase manager privileges required.', 'danger')
        return redirect(url_for('new_item_requests'))
    
    # Get all ordered requests
    ordered_requests = NewItemRequest.query.filter_by(status='ordered').order_by(NewItemRequest.date_approved.desc()).all()
    
    # Group by purchase order
    purchase_orders = {}
    for req in ordered_requests:
        if req.purchase_order_id:
            po_id = req.purchase_order_id
            if po_id not in purchase_orders:
                po = PurchaseOrder.query.get(po_id)
                purchase_orders[po_id] = {
                    'po_number': po.po_number if po else f'PO-{po_id}',
                    'requests': []
                }
            purchase_orders[po_id]['requests'].append(req)
    
    return render_template('item_requests/mark_multiple_received.html',
                          ordered_requests=ordered_requests,
                          purchase_orders=purchase_orders)

@app.route('/create_new_item_request', methods=['GET', 'POST'])
@login_required
def create_new_item_request():
    # Only admin and staff can create new item requests
    if current_user.role not in ['admin', 'staff']:
        flash('Access denied. Admin or staff privileges required.', 'danger')
        return redirect(url_for('index'))
    
    form = NewItemRequestForm()
    form.category_id.choices = [(c.id, c.name) for c in Category.query.all()]
    form.vendor_id.choices = [(v.id, v.name) for v in Vendor.query.all()]
    form.project_id.choices = [(p.id, p.name) for p in Project.query.order_by(Project.name).all()]
    
    if form.validate_on_submit():
        new_request = NewItemRequest(
            item_name=form.item_name.data,
            catalog_number=form.catalog_number.data,
            category_id=form.category_id.data,
            vendor_id=form.vendor_id.data,
            quantity=form.quantity.data,
            unit_price=form.unit_price.data,
            tax=form.tax.data,  # <-- Save tax from form
            urgency=form.urgency.data,
            reason=form.reason.data,
            specifications=form.specifications.data,
            requester_id=current_user.id,
            status='new',
            project_id=form.project_id.data if form.project_id.data else None
        )
        
        db.session.add(new_request)
        db.session.commit()
        
        # Check if email notifications are enabled
        settings = SystemSettings.query.first()
        if settings and settings.notify_admins_on_new_request:
            # Send email notification to admins
            admins = User.query.filter_by(role='admin').all()
            for admin in admins:
                if admin.email:
                    try:
                        msg = Message(
                            subject='New Item Request Requires Approval',
                            recipients=[admin.email],
                            body=f'A new item request has been submitted by {current_user.name} and requires your approval.\n\n'
                                 f'Item: {new_request.item_name}\n'
                                 f'Urgency: {new_request.urgency}\n\n'
                                 f'Please log in to the system to review this request.'
                        )
                        mail.send(msg)
                    except Exception as e:
                        app.logger.error(f'Failed to send email to {admin.email}: {str(e)}')
        
        flash('New item request submitted successfully', 'success')
        return redirect(url_for('new_item_requests'))
    
    return render_template('item_requests/new_request.html', form=form)

@app.route('/create_batch_item_request', methods=['GET', 'POST'])
@login_required
def create_batch_item_request():
    # Only admin and staff can create new item requests
    if current_user.role not in ['admin', 'staff']:
        flash('Access denied. Admin or staff privileges required.', 'danger')
        return redirect(url_for('index'))
    
    form = NewItemRequestForm()
    form.category_id.choices = [(c.id, c.name) for c in Category.query.all()]
    form.vendor_id.choices = [(v.id, v.name) for v in Vendor.query.all()]
    form.project_id.choices = [(p.id, p.name) for p in Project.query.order_by(Project.name).all()]
    
    if request.method == 'POST':
        # Get the number of items in the batch
        item_count = int(request.form.get('item_count', 1))
        
        # Process each item in the batch
        requests_created = 0
        for i in range(1, item_count + 1):
            # Extract form data for this item
            item_name = request.form.get(f'item_name_{i}')
            catalog_number = request.form.get(f'catalog_number_{i}')
            category_id = request.form.get(f'category_id_{i}')
            vendor_id = request.form.get(f'vendor_id_{i}')
            quantity = request.form.get(f'quantity_{i}')
            unit_price = request.form.get(f'unit_price_{i}')
            urgency = request.form.get(f'urgency_{i}')
            reason = request.form.get(f'reason_{i}')
            specifications = request.form.get(f'specifications_{i}')
            project_id = request.form.get('project_id')
            
            # Skip if required fields are missing
            if not item_name or not category_id or not vendor_id or not quantity or not reason:
                continue
            
            # Create new request
            new_request = NewItemRequest(
                item_name=item_name,
                catalog_number=catalog_number,
                category_id=int(category_id),
                vendor_id=int(vendor_id),
                quantity=float(quantity),
                unit_price=float(unit_price) if unit_price else None,
                tax=float(request.form.get(f'tax_{i}', 0)),  # <-- Save tax from batch form
                urgency=urgency,
                reason=reason,
                specifications=specifications,
                requester_id=current_user.id,
                status='new',
                project_id=int(project_id) if project_id else None
            )
            
            db.session.add(new_request)
            requests_created += 1
        
        # Commit all requests to the database
        db.session.commit()
        
        # Send email notifications if enabled
        if requests_created > 0:
            settings = SystemSettings.query.first()
            if settings and settings.notify_admins_on_new_request:
                # Send email notification to admins
                admins = User.query.filter_by(role='admin').all()
                for admin in admins:
                    if admin.email:
                        try:
                            msg = Message(
                                subject=f'{requests_created} New Item Requests Require Approval',
                                recipients=[admin.email],
                                body=f'{requests_created} new item requests have been submitted by {current_user.name} and require your approval.\n\n'
                                     f'Please log in to the system to review these requests.'
                            )
                            mail.send(msg)
                        except Exception as e:
                            app.logger.error(f'Failed to send email to {admin.email}: {str(e)}')
            
            flash(f'{requests_created} item requests submitted successfully', 'success')
        else:
            flash('No valid item requests were submitted', 'warning')
            
        return redirect(url_for('new_item_requests'))
    
    return render_template('item_requests/batch_request.html', form=form)

@app.route('/view_new_item_request/<int:request_id>')
@login_required
def view_new_item_request(request_id):
    request = NewItemRequest.query.get_or_404(request_id)
    
    # Check if user has permission to view this request
    if current_user.id != request.requester_id and current_user.role not in ['admin', 'purchase_manager']:
        flash('You do not have permission to view this request', 'danger')
        return redirect(url_for('new_item_requests'))
    
    return render_template('item_requests/view_request_details.html', request=request)

@app.route('/approve_new_item_request/<int:request_id>', methods=['GET', 'POST'])
@login_required
def approve_new_item_request(request_id):
    # Only admin can approve requests
    if current_user.role != 'admin':
        flash('Access denied. Admin privileges required.', 'danger')
        return redirect(url_for('new_item_requests'))
    
    request = NewItemRequest.query.get_or_404(request_id)
    
    if request.status != 'new':
        flash('This request has already been processed', 'warning')
        return redirect(url_for('view_new_item_request', request_id=request_id))
    
    # Update request status
    request.status = 'approved'
    request.approved_by_id = current_user.id
    request.date_approved = datetime.utcnow()
    
    db.session.commit()
    
    # Check if email notifications are enabled
    settings = SystemSettings.query.first()
    if settings and settings.notify_requesters_on_status_change:
        # Send email notification to requester
        if request.requester.email:
            try:
                msg = Message(
                    subject='Your Item Request Has Been Approved',
                    recipients=[request.requester.email],
                    body=f'Your request for {request.item_name} has been approved by {current_user.name}.\n\n'
                         f'The item will now be processed for ordering.'
                )
                mail.send(msg)
            except Exception as e:
                app.logger.error(f'Failed to send email to {request.requester.email}: {str(e)}')
    
    flash('Request approved successfully', 'success')
    return redirect(url_for('view_new_item_request', request_id=request_id))

@app.route('/deny_new_item_request/<int:request_id>', methods=['GET', 'POST'])
@login_required
def deny_new_item_request(request_id):
    # Only admin can deny requests
    if current_user.role != 'admin':
        flash('Access denied. Admin privileges required.', 'danger')
        return redirect(url_for('new_item_requests'))
    
    request = NewItemRequest.query.get_or_404(request_id)
    
    if request.status != 'new':
        flash('This request has already been processed', 'warning')
        return redirect(url_for('view_new_item_request', request_id=request_id))
    
    # Update request status
    request.status = 'denied'
    request.approved_by_id = current_user.id
    request.date_approved = datetime.utcnow()
    
    db.session.commit()
    
    # Check if email notifications are enabled
    settings = SystemSettings.query.first()
    if settings and settings.notify_requesters_on_status_change:
        # Send email notification to requester
        if request.requester.email:
            try:
                msg = Message(
                    subject='Your Item Request Has Been Denied',
                    recipients=[request.requester.email],
                    body=f'Your request for {request.item_name} has been denied by {current_user.name}.\n\n'
                         f'Please contact the administrator for more information.'
                )
                mail.send(msg)
            except Exception as e:
                app.logger.error(f'Failed to send email to {request.requester.email}: {str(e)}')
    
    flash('Request denied', 'success')
    return redirect(url_for('view_new_item_request', request_id=request_id))

def build_po_item_json(item_name, catalog_number, quantity, unit_price, tax):
    """Helper to build item JSON for PO, including tax and total."""
    subtotal = unit_price * quantity
    total = subtotal * (1 + (tax or 0) / 100)
    return {
        'item_name': item_name,
        'catalog_number': catalog_number,
        'quantity': quantity,
        'unit_price': unit_price,
        'tax': tax,
        'total': total
    }

@app.route('/create_purchase_order_from_request/<int:request_id>')
@login_required
def create_purchase_order_from_request(request_id):
    # Only admin and purchase manager can create purchase orders
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('Access denied. Admin or purchase manager privileges required.', 'danger')
        return redirect(url_for('new_item_requests'))
    request_obj = NewItemRequest.query.get_or_404(request_id)
    if request_obj.status != 'approved':
        flash('Only approved requests can be converted to purchase orders', 'warning')
        return redirect(url_for('view_new_item_request', request_id=request_id))
    try:
        po_count = PurchaseOrder.query.count()
        po_number = f'PO-{date.today().strftime("%Y%m")}-{po_count + 1:04d}'
        unit_price = request_obj.unit_price if request_obj.unit_price is not None else 0
        tax = request_obj.tax if request_obj.tax is not None else 0
        subtotal = unit_price * request_obj.quantity
        total = subtotal * (1 + (tax or 0) / 100)
        po = PurchaseOrder(
            po_number=po_number,
            vendor_id=request_obj.vendor_id,
            date=date.today(),
            status='draft',
            subtotal=subtotal,
            tax=tax,
            total=total
        )
        db.session.add(po)
        db.session.flush()
        request_obj.status = 'ordered'
        request_obj.purchase_order_id = po.id
        existing_item = Inventory.query.filter_by(item_name=request_obj.item_name).first()
        if not existing_item:
            new_item = Inventory(
                item_name=request_obj.item_name,
                catalog_number=request_obj.catalog_number,
                category_id=request_obj.category_id,
                vendor_id=request_obj.vendor_id,
                quantity_in_stock=0,
                unit_price=unit_price
            )
            db.session.add(new_item)
            db.session.flush()
            item_id = new_item.id
        else:
            item_id = existing_item.id
        po_item = PurchaseOrderItem(
            po_id=po.id,
            item_id=item_id,
            item_name=request_obj.item_name,
            quantity=request_obj.quantity,
            unit_price=unit_price,
            total_price=unit_price * request_obj.quantity,
            notes=f'From item request #{request_obj.id}'
        )
        db.session.add(po_item)
        # Store all item details in items_json
        item_json = [build_po_item_json(
            request_obj.item_name,
            request_obj.catalog_number,
            request_obj.quantity,
            unit_price,
            tax
        )]
        po.items_json = json.dumps(item_json)
        db.session.commit()
        # Email notification
        settings = SystemSettings.query.first()
        if settings and settings.notify_requesters_on_status_change and request_obj.requester.email:
            try:
                msg = Message(
                    subject='Your Item Request Has Been Ordered',
                    recipients=[request_obj.requester.email],
                    body=f'Your request for {request_obj.item_name} has been ordered.\n\nPurchase Order: {po.po_number}\nYou will be notified when the item is received.'
                )
                mail.send(msg)
            except Exception as e:
                app.logger.error(f'Failed to send email to {request_obj.requester.email}: {str(e)}')
        flash('Purchase order created successfully from request', 'success')
        return redirect(url_for('view_purchase_order', po_id=po.id))
    except Exception as e:
        db.session.rollback()
        app.logger.error(f'Error creating PO from request: {str(e)}')
        flash('An error occurred while creating the purchase order.', 'danger')
        return redirect(url_for('new_item_requests'))

@app.route('/create_purchase_order_from_multiple_requests', methods=['GET', 'POST'])
@login_required
def create_purchase_order_from_multiple_requests():
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('Access denied. Admin or purchase manager privileges required.', 'danger')
        return redirect(url_for('new_item_requests'))
    if request.method == 'POST':
        request_ids = request.form.getlist('request_ids')
        if not request_ids:
            flash('No requests selected', 'warning')
            return redirect(url_for('new_item_requests'))
        selected_requests = NewItemRequest.query.filter(NewItemRequest.id.in_(request_ids), NewItemRequest.status == 'approved').all()
        if not selected_requests:
            flash('No approved requests found among selected items', 'warning')
            return redirect(url_for('new_item_requests'))
        requests_by_vendor = {}
        for req in selected_requests:
            if req.vendor_id not in requests_by_vendor:
                requests_by_vendor[req.vendor_id] = []
            requests_by_vendor[req.vendor_id].append(req)
        pos_created = 0
        try:
            for vendor_id, vendor_requests in requests_by_vendor.items():
                po_count = PurchaseOrder.query.count() + pos_created
                po_number = f'PO-{date.today().strftime("%Y%m")}-{po_count + 1:04d}'
                items_json = []
                subtotal = 0
                tax_total = 0
                for req in vendor_requests:
                    unit_price = req.unit_price if req.unit_price is not None else 0
                    tax = req.tax if req.tax is not None else 0
                    subtotal += unit_price * req.quantity
                    tax_total += (unit_price * req.quantity) * (tax / 100)
                    items_json.append(build_po_item_json(
                        req.item_name,
                        req.catalog_number,
                        req.quantity,
                        unit_price,
                        tax
                    ))
                total = subtotal + tax_total
                po = PurchaseOrder(
                    po_number=po_number,
                    vendor_id=vendor_id,
                    date=date.today(),
                    status='draft',
                    subtotal=subtotal,
                    tax=tax_total,
                    total=total,
                    items_json=json.dumps(items_json)
                )
                db.session.add(po)
                db.session.flush()
                for req in vendor_requests:
                    req.status = 'ordered'
                    req.purchase_order_id = po.id
                    existing_item = Inventory.query.filter_by(item_name=req.item_name).first()
                    if not existing_item:
                        new_item = Inventory(
                            item_name=req.item_name,
                            catalog_number=req.catalog_number,
                            category_id=req.category_id,
                            vendor_id=req.vendor_id,
                            quantity_in_stock=0,
                            unit_price=req.unit_price if req.unit_price is not None else 0
                        )
                        db.session.add(new_item)
                        db.session.flush()
                        item_id = new_item.id
                    else:
                        item_id = existing_item.id
                    po_item = PurchaseOrderItem(
                        po_id=po.id,
                        item_id=item_id,
                        item_name=req.item_name,
                        quantity=req.quantity,
                        unit_price=req.unit_price if req.unit_price is not None else 0,
                        total_price=(req.unit_price if req.unit_price is not None else 0) * req.quantity,
                        notes=f'From item request #{req.id}'
                    )
                    db.session.add(po_item)
                    settings = SystemSettings.query.first()
                    if settings and settings.notify_requesters_on_status_change and req.requester.email:
                        try:
                            msg = Message(
                                subject='Your Item Request Has Been Ordered',
                                recipients=[req.requester.email],
                                body=f'Your request for {req.item_name} has been ordered.\n\nPurchase Order: {po.po_number}\nYou will be notified when the item is received.'
                            )
                            mail.send(msg)
                        except Exception as e:
                            app.logger.error(f'Failed to send email to {req.requester.email}: {str(e)}')
                pos_created += 1
            db.session.commit()
            if pos_created == 1:
                flash(f'1 purchase order created successfully', 'success')
            else:
                flash(f'{pos_created} purchase orders created successfully (grouped by vendor)', 'success')
            return redirect(url_for('purchase_orders'))
        except Exception as e:
            db.session.rollback()
            app.logger.error(f'Error creating POs from multiple requests: {str(e)}')
            flash('An error occurred while creating purchase orders.', 'danger')
            return redirect(url_for('new_item_requests'))
    # GET request - show form with approved requests
    approved_requests = NewItemRequest.query.filter_by(status='approved').order_by(NewItemRequest.date_approved.desc()).all()
    vendors = {}
    for req in approved_requests:
        if req.vendor_id not in vendors:
            vendors[req.vendor_id] = {
                'name': req.vendor.name,
                'requests': []
            }
        vendors[req.vendor_id]['requests'].append(req)
    return render_template('item_requests/create_po_from_multiple.html', 
                          vendors=vendors,
                          approved_requests=approved_requests)

@app.route('/edit_new_item_request/<int:request_id>', methods=['GET', 'POST'])
@login_required
def edit_new_item_request(request_id):
    request = NewItemRequest.query.get_or_404(request_id)
    
    # Check if user has permission to edit this request
    if current_user.id != request.requester_id and current_user.role != 'admin':
        flash('You do not have permission to edit this request', 'danger')
        return redirect(url_for('new_item_requests'))
    
    # Check if request is in editable state
    if request.status != 'new':
        flash('Only new requests can be edited', 'warning')
        return redirect(url_for('view_new_item_request', request_id=request_id))
    
    form = NewItemRequestForm(obj=request)
    form.category_id.choices = [(c.id, c.name) for c in Category.query.all()]
    form.vendor_id.choices = [(v.id, v.name) for v in Vendor.query.all()]
    form.project_id.choices = [(p.id, p.name) for p in Project.query.order_by(Project.name).all()]
    
    if form.validate_on_submit():
        request.item_name = form.item_name.data
        request.catalog_number = form.catalog_number.data
        request.category_id = form.category_id.data
        request.vendor_id = form.vendor_id.data
        request.quantity = form.quantity.data
        request.unit_price = form.unit_price.data
        request.tax = form.tax.data  # <-- Save tax when editing
        request.urgency = form.urgency.data
        request.reason = form.reason.data
        request.specifications = form.specifications.data
        request.project_id = form.project_id.data  # <-- Save project ID when editing
        
        db.session.commit()
        flash('Request updated successfully', 'success')
        return redirect(url_for('view_new_item_request', request_id=request_id))
    
    return render_template('item_requests/edit_request.html', form=form, request=request)

@app.route('/delete_new_item_request/<int:request_id>')
@login_required
def delete_new_item_request(request_id):
    request = NewItemRequest.query.get_or_404(request_id)
    
    # Check if user has permission to delete this request
    if current_user.id != request.requester_id and current_user.role != 'admin':
        flash('You do not have permission to delete this request', 'danger')
        return redirect(url_for('new_item_requests'))
    
    # Check if request is in deletable state
    if request.status != 'new':
        flash('Only new requests can be deleted', 'warning')
        return redirect(url_for('view_new_item_request', request_id=request_id))
    
    db.session.delete(request)
    db.session.commit()
    
    flash('Request deleted successfully', 'success')
    return redirect(url_for('new_item_requests'))

@app.route('/mark_request_received/<int:request_id>', methods=['GET', 'POST'])
@login_required
def mark_request_received(request_id):
    # Only admin and purchase manager can mark requests as received
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('Access denied. Admin or purchase manager privileges required.', 'danger')
        return redirect(url_for('new_item_requests'))
    
    item_request = NewItemRequest.query.get_or_404(request_id)
    
    if item_request.status != 'ordered':
        flash('Only ordered requests can be marked as received', 'warning')
        return redirect(url_for('view_new_item_request', request_id=request_id))
    
    if request.method == 'GET':
        # Show confirmation page
        existing_item = Inventory.query.filter_by(item_name=item_request.item_name).first()
        return render_template('item_requests/confirm_receive.html', request=item_request, existing_item=existing_item)
    
    # Process form submission
    add_to_inventory = request.form.get('add_to_inventory', 'yes') == 'yes'
    
    # Update request status
    item_request.status = 'received'
    item_request.date_received = datetime.utcnow()
    
    if add_to_inventory:
        # Add the item to inventory if it doesn't exist
        existing_item = Inventory.query.filter_by(item_name=item_request.item_name).first()
        
        if existing_item:
            # Update existing item quantity
            existing_item.quantity_in_stock += item_request.quantity
            item_id = existing_item.id
        else:
            # Create new inventory item
            new_item = Inventory(
                item_name=item_request.item_name,
                catalog_number=item_request.catalog_number,
                category_id=item_request.category_id,
                vendor_id=item_request.vendor_id,
                quantity_in_stock=item_request.quantity,
                unit_price=item_request.unit_price
            )
            db.session.add(new_item)
            db.session.flush()  # Get the new item ID
            item_id = new_item.id
        
        # Record stock movement
        movement = StockMovement(
            item_id=item_id,
            change_type='add',
            quantity=item_request.quantity,
            user_id=current_user.id,
            reason=f'Received from new item request #{item_request.id}',
            approved=True,
            approved_by_id=current_user.id
        )
        
        db.session.add(movement)
    
    db.session.commit()
    
    # Check if email notifications are enabled
    settings = SystemSettings.query.first()
    if settings and settings.notify_requesters_on_status_change:
        # Send email notification to requester
        if item_request.requester.email:
            try:
                msg = Message(
                    subject='Your Requested Item Has Been Received',
                    recipients=[item_request.requester.email],
                    body=f'Your request for {item_request.item_name} has been received and added to inventory.\n\n'
                         f'Quantity: {item_request.quantity}\n'
                         f'The item is now available for use.'
                )
                mail.send(msg)
            except Exception as e:
                app.logger.error(f'Failed to send email to {item_request.requester.email}: {str(e)}')
    
    flash('Request marked as received and item added to inventory', 'success')
    return redirect(url_for('view_new_item_request', request_id=request_id))

@app.route('/mark_multiple_requests_received', methods=['POST'])
@login_required
def mark_multiple_requests_received():
    # Only admin and purchase manager can mark requests as received
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('Access denied. Admin or purchase manager privileges required.', 'danger')
        return redirect(url_for('new_item_requests'))
    
    # Get selected request IDs
    request_ids = request.form.getlist('request_ids')
    
    if not request_ids:
        flash('No requests selected', 'warning')
        return redirect(url_for('new_item_requests'))
    
    # Get the selected requests
    selected_requests = NewItemRequest.query.filter(NewItemRequest.id.in_(request_ids), 
                                                  NewItemRequest.status == 'ordered').all()
    
    if not selected_requests:
        flash('No ordered requests found among selected items', 'warning')
        return redirect(url_for('new_item_requests'))
    
    # Process each request
    received_count = 0
    for req in selected_requests:
        # Update request status
        req.status = 'received'
        req.date_received = datetime.utcnow()
        
        # Add the item to inventory if it doesn't exist
        existing_item = Inventory.query.filter_by(item_name=req.item_name).first()
        
        if existing_item:
            # Update existing item quantity
            existing_item.quantity_in_stock += req.quantity
            item_id = existing_item.id
        else:
            # Create new inventory item
            new_item = Inventory(
                item_name=req.item_name,
                catalog_number=req.catalog_number,
                category_id=req.category_id,
                vendor_id=req.vendor_id,
                quantity_in_stock=req.quantity,
                unit_price=req.unit_price
            )
            db.session.add(new_item)
            db.session.flush()  # Get the new item ID
            item_id = new_item.id
        
        # Record stock movement
        movement = StockMovement(
            item_id=item_id,
            change_type='add',
            quantity=req.quantity,
            user_id=current_user.id,
            reason=f'Received from new item request #{req.id}',
            approved=True,
            approved_by_id=current_user.id
        )
        
        db.session.add(movement)
        
        # Send email notification if enabled
        settings = SystemSettings.query.first()
        if settings and settings.notify_requesters_on_status_change and req.requester.email:
            try:
                msg = Message(
                    subject='Your Requested Item Has Been Received',
                    recipients=[req.requester.email],
                    body=f'Your request for {req.item_name} has been received and added to inventory.\n\n'
                         f'Quantity: {req.quantity}\n'
                         f'The item is now available for use.'
                )
                mail.send(msg)
            except Exception as e:
                app.logger.error(f'Failed to send email to {req.requester.email}: {str(e)}')
        
        received_count += 1
    
    db.session.commit()
    
    flash(f'{received_count} requests marked as received and added to inventory', 'success')
    return redirect(url_for('new_item_requests'))

@app.route('/inventory')
@login_required
def inventory():
    inventory_items = Inventory.query.all()
    categories = Category.query.all()
    return render_template('inventory/inventory.html', 
                          inventory_items=inventory_items, 
                          categories=categories,
                          today=date.today())

@app.route('/inventory_report')
@login_required
def inventory_report():
    # Get all inventory items with their current stock levels
    inventory_items = Inventory.query.all()
    
    # Calculate statistics
    total_items = len(inventory_items)
    low_stock_items = [item for item in inventory_items if item.quantity_in_stock <= item.min_stock_alert]
    expired_items = [item for item in inventory_items if item.expiry_date and item.expiry_date < date.today()]
    
    return render_template('inventory/report.html', 
                         inventory_items=inventory_items,
                         total_items=total_items,
                         low_stock_count=len(low_stock_items),
                         expired_count=len(expired_items),
                         today=date.today())

@app.route('/usage_report')
@login_required
def usage_report():
    # Query usage data from StockMovement model
    usage_data = StockMovement.query.order_by(StockMovement.date.desc()).all()
    return render_template('inventory/usage_report.html', usage_data=usage_data)

@app.route('/expiry_report')
@login_required
def expiry_report():
    # Query items with upcoming expiry dates (within 30 days)
    upcoming_expiry = Inventory.query.filter(
        Inventory.expiry_date != None,
        Inventory.expiry_date > date.today(),
        Inventory.expiry_date <= date.today() + timedelta(days=30)
    ).order_by(Inventory.expiry_date).all()
    
    # Calculate days remaining for each item
    items_with_days = []
    for item in upcoming_expiry:
        days_remaining = (item.expiry_date - date.today()).days
        items_with_days.append({
            'item': item,
            'days_remaining': days_remaining
        })
    
    return render_template('inventory/expiry_report.html', items=items_with_days)

@app.route('/search_inventory_items')
@login_required
def search_inventory_items():
    search_term = request.args.get('term', '')
    
    # Search for items with names containing the search term (case-insensitive)
    items = Inventory.query.filter(Inventory.item_name.ilike(f'%{search_term}%')).all()
    
    # Format results for autocomplete
    results = [{
        'id': item.id,
        'name': item.item_name,
        'catalog_number': item.catalog_number,
        'price': item.unit_price
    } for item in items]
    
    return jsonify(results)

@app.route('/purchase_history')
@login_required
def purchase_history():
    # Query all purchase orders ordered by date
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('Access denied. Admin or purchase manager privileges required.', 'danger')
        return redirect(url_for('index'))
        
    purchases = PurchaseOrder.query.order_by(PurchaseOrder.date.desc()).all()
    return render_template('purchasing/purchase_history.html', purchases=purchases)

@app.route('/purchase-orders/<int:po_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_purchase_order(po_id):
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('You do not have permission to edit purchase orders', 'danger')
        return redirect(url_for('purchase_orders'))
    
    po = PurchaseOrder.query.get_or_404(po_id)
    if po.status != 'draft':
        flash('Only draft purchase orders can be edited', 'danger')
        return redirect(url_for('view_purchase_order', po_id=po_id))
    
    form = PurchaseOrderForm(obj=po)
    form.vendor_id.choices = [(v.id, v.name) for v in Vendor.query.all()]
    
    if form.validate_on_submit():
        # Update PO with form data
        po.vendor_id = form.vendor_id.data
        po.project_name = form.project_name.data
        po.date = form.date.data
        po.subtotal = form.subtotal.data
        po.tax = form.tax.data
        po.shipping = form.shipping.data
        po.total = form.total.data
        po.status = form.status.data
        po.notes = form.notes.data
        
        db.session.commit()
        flash('Purchase order updated successfully', 'success')
        return redirect(url_for('view_purchase_order', po_id=po_id))
    
    return render_template('purchasing/edit_purchase_order.html', form=form, po=po)

@app.route('/purchase-orders/<int:po_id>/delete', methods=['POST'])
@login_required
def delete_purchase_order(po_id):
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('You do not have permission to delete purchase orders', 'danger')
        return redirect(url_for('purchase_orders'))

    po = PurchaseOrder.query.get_or_404(po_id)
    if po.status != 'draft':
        flash('Only draft purchase orders can be deleted', 'danger')
        return redirect(url_for('purchase_orders'))

    try:
        # Check if PO has associated bills
        if po.bills:
            flash('Cannot delete - purchase order has associated bills', 'danger')
            return redirect(url_for('purchase_orders'))
            
        # Delete associated items first
        PurchaseOrderItem.query.filter_by(po_id=po_id).delete()

        # Delete the purchase order
        db.session.delete(po)
        db.session.commit()

        flash('Purchase order deleted successfully', 'success')
    except Exception as e:
        db.session.rollback()
        app.logger.error(f'Error deleting purchase order {po_id}: {str(e)}')
        flash(f'Error deleting purchase order: {str(e)}', 'danger')

    return redirect(url_for('purchase_orders'))


@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        # Handle profile picture upload
        if 'profile_picture' in request.files:
            file = request.files['profile_picture']
            if file and file.filename != '':
                # Ensure the uploads directory exists
                upload_dir = os.path.join(app.root_path, 'static', 'profile_pics')
                if not os.path.exists(upload_dir):
                    os.makedirs(upload_dir)
                
                # Generate unique filename and save
                filename = secure_filename(file.filename)
                unique_filename = str(uuid.uuid4()) + os.path.splitext(filename)[1]
                file.save(os.path.join(upload_dir, unique_filename))
                
                # Delete old profile picture if exists
                if current_user.profile_picture:
                    old_pic_path = os.path.join(upload_dir, current_user.profile_picture)
                    if os.path.exists(old_pic_path):
                        os.remove(old_pic_path)
                
                # Update user's profile picture
                current_user.profile_picture = unique_filename
                
        # Update other profile info
        current_user.name = request.form.get('name')
        current_user.email = request.form.get('email')
        current_user.phone = request.form.get('phone')
        current_user.department = request.form.get('department')
        current_user.designation = request.form.get('designation')
        current_user.bio = request.form.get('bio')
        db.session.commit()
        flash('Your profile has been updated!', 'success')
        return redirect(url_for('profile'))
    return render_template('profile.html', user=current_user)

@app.route('/system_settings', methods=['GET', 'POST'])
@login_required
def system_settings():
    if current_user.role != 'admin':
        flash('Access denied. Admin privileges required.', 'danger')
        return redirect(url_for('index'))
    
    # Get current settings from database or create if not exists
    settings = SystemSettings.query.first()
    if not settings:
        settings = SystemSettings()
        db.session.add(settings)
        db.session.commit()
        
    if request.method == 'POST':
        # Update notification settings
        settings.require_new_item_approval = 'require_new_item_approval' in request.form
        settings.notify_admins_on_new_request = 'notify_admins_on_new_request' in request.form
        settings.notify_requesters_on_status_change = 'notify_requesters_on_status_change' in request.form
        
        # Update organization details
        settings.organization_name = request.form.get('organization_name', '')
        
        # Handle logo upload if provided
        if 'organization_logo' in request.files and request.files['organization_logo'].filename:
            logo_file = request.files['organization_logo']
            logo_filename = secure_filename(logo_file.filename)
            logo_path = os.path.join(app.config['UPLOAD_FOLDER'], 'logos', logo_filename)
            
            # Create logos directory if it doesn't exist
            os.makedirs(os.path.dirname(logo_path), exist_ok=True)
            
            # Save the logo file
            logo_file.save(logo_path)
            settings.organization_logo = logo_path
        
        # Update shipping information
        settings.shipping_name = request.form.get('shipping_name', '')
        settings.shipping_address = request.form.get('shipping_address', '')
        settings.shipping_contact = request.form.get('shipping_contact', '')
        settings.shipping_phone = request.form.get('shipping_phone', '')
        settings.shipping_gst = request.form.get('shipping_gst', '')
        
        # Update billing information
        settings.same_as_shipping = 'same_as_shipping' in request.form
        if not settings.same_as_shipping:
            settings.billing_name = request.form.get('billing_name', '')
            settings.billing_address = request.form.get('billing_address', '')
            settings.billing_gst = request.form.get('billing_gst', '')
        
        # Update terms and conditions
        settings.payment_terms = request.form.get('payment_terms', '')
        settings.delivery_terms = request.form.get('delivery_terms', '')
        settings.quality_terms = request.form.get('quality_terms', '')
        settings.terms_and_conditions = request.form.get('terms_and_conditions', '')
        
        db.session.commit()
        flash('System settings updated successfully', 'success')
        return redirect(url_for('system_settings'))
        
    return render_template('admin/system_settings.html', settings=settings)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-key-for-testing')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///lab_inventory.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')

# Ensure upload directory exists
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# Initialize extensions
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

# Add Flask-Migrate initialization
migrate = Migrate(app, db)

# Configure mail settings
app.config['MAIL_SERVER'] = 'smtp.example.com'  # Replace with actual mail server
app.config['MAIL_PORT'] = 587
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME', '')
app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD', '')
app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_DEFAULT_SENDER', '')
mail = Mail(app)

# Database Models
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='viewer')  # admin, staff, purchase_manager, viewer
    profile_picture = db.Column(db.String(255))
    phone = db.Column(db.String(30))  # New field
    department = db.Column(db.String(100))  # New field
    designation = db.Column(db.String(100))  # New field
    bio = db.Column(db.Text)  # New field
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
        
    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Vendor(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    contact_person = db.Column(db.String(100))
    email = db.Column(db.String(100))
    phone = db.Column(db.String(20))
    address = db.Column(db.Text)
    gst_no = db.Column(db.String(30))  # Added GST No. field
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Relationships
    inventory_items = db.relationship('Inventory', backref='vendor', lazy=True)
    purchase_orders = db.relationship('PurchaseOrder', backref='vendor', lazy=True)
    bills = db.relationship('Bill', backref='vendor', lazy=True)

class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False, unique=True)
    description = db.Column(db.Text)
    
    # Relationships
    inventory_items = db.relationship('Inventory', backref='category', lazy=True)

class Inventory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    item_name = db.Column(db.String(100), nullable=False)
    catalog_number = db.Column(db.String(50))
    category_id = db.Column(db.Integer, db.ForeignKey('category.id'))
    vendor_id = db.Column(db.Integer, db.ForeignKey('vendor.id'))
    quantity_in_stock = db.Column(db.Float, default=0)
    pack_size = db.Column(db.String(50))
    location = db.Column(db.String(100))
    unit_price = db.Column(db.Float)
    expiry_date = db.Column(db.Date)
    min_stock_alert = db.Column(db.Float, default=5)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    notes = db.Column(db.Text)  # New notes field
    
    # Relationships
    stock_movements = db.relationship('StockMovement', backref='item', lazy=True)

class StockMovement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey('inventory.id'), nullable=False)
    change_type = db.Column(db.String(10), nullable=False)  # 'add' or 'remove'
    quantity = db.Column(db.Float, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    requested_by_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    date = db.Column(db.DateTime, default=datetime.utcnow)
    reason = db.Column(db.Text)
    approved = db.Column(db.Boolean, default=False)
    approved_by_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    
    # Relationships
    user = db.relationship('User', foreign_keys=[user_id], backref='stock_movements')
    requested_by = db.relationship('User', foreign_keys=[requested_by_id])
    approved_by = db.relationship('User', foreign_keys=[approved_by_id])

class ItemRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    item_name = db.Column(db.String(100), nullable=False)
    quantity = db.Column(db.Float, nullable=False)
    reason = db.Column(db.Text)
    requester_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    status = db.Column(db.String(20), default='pending')  # pending, approved, denied
    approved_by_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    date_requested = db.Column(db.DateTime, default=datetime.utcnow)
    date_approved = db.Column(db.DateTime)
    
    # Relationships
    requester = db.relationship('User', foreign_keys=[requester_id], backref='item_requests')
    approved_by = db.relationship('User', foreign_keys=[approved_by_id])

class NewItemRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    item_name = db.Column(db.String(100), nullable=False)
    catalog_number = db.Column(db.String(50))
    category_id = db.Column(db.Integer, db.ForeignKey('category.id'))
    vendor_id = db.Column(db.Integer, db.ForeignKey('vendor.id'))
    quantity = db.Column(db.Float, nullable=False)
    unit_price = db.Column(db.Float)
    urgency = db.Column(db.String(20), default='normal')  # low, normal, high, critical
    reason = db.Column(db.Text)
    specifications = db.Column(db.Text)
    requester_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    status = db.Column(db.String(20), default='new')
    approved_by_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    date_requested = db.Column(db.DateTime, default=datetime.utcnow)
    date_approved = db.Column(db.DateTime)
    date_received = db.Column(db.DateTime)
    purchase_order_id = db.Column(db.Integer, db.ForeignKey('purchase_order.id'))
    tax = db.Column(db.Float, default=0)  # Added tax field
    project_id = db.Column(db.Integer, db.ForeignKey('project.id'))  # Added project ID field

    # Relationships
    requester = db.relationship('User', foreign_keys=[requester_id], backref='new_item_requests')
    approved_by = db.relationship('User', foreign_keys=[approved_by_id])
    purchase_order = db.relationship('PurchaseOrder', foreign_keys=[purchase_order_id])
    vendor = db.relationship('Vendor', foreign_keys=[vendor_id])
    project = db.relationship('Project', foreign_keys=[project_id])
    
    @property
    def status_color(self):
        status_colors = {
            'new': 'info',
            'approved': 'success',
            'ordered': 'primary',
            'received': 'dark',
            'denied': 'danger'
        }
        return status_colors.get(self.status, 'secondary')
    
    @property
    def urgency_color(self):
        urgency_colors = {
            'low': 'secondary',
            'normal': 'info',
            'high': 'warning',
            'critical': 'danger'
        }
        return urgency_colors.get(self.urgency, 'secondary')

class PurchaseOrder(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    po_number = db.Column(db.String(20), unique=True, nullable=False)
    vendor_id = db.Column(db.Integer, db.ForeignKey('vendor.id'), nullable=False)
    project_name = db.Column(db.String(100))
    date = db.Column(db.DateTime, default=datetime.utcnow)
    approved_by_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    items_json = db.Column(db.Text)  # JSON string of items
    subtotal = db.Column(db.Float, default=0)
    tax = db.Column(db.Float, default=0)
    shipping = db.Column(db.Float, default=0)
    total = db.Column(db.Float, default=0)
    currency = db.Column(db.String(3), default='INR')
    status = db.Column(db.String(20), default='draft')  # draft, sent, received, cancelled
    notes = db.Column(db.Text)
    received_date = db.Column(db.DateTime)
    received_by_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    
    # Relationships
    approved_by = db.relationship('User', foreign_keys=[approved_by_id], backref='approved_purchase_orders')
    received_by = db.relationship('User', foreign_keys=[received_by_id], backref='received_purchase_orders')
    bills = db.relationship('Bill', backref='purchase_order', lazy=True)
    items = db.relationship('PurchaseOrderItem', backref='purchase_order', lazy=True)
    
    def get_items(self):
        """Return all items associated with this purchase order"""
        return self.items

class PurchaseOrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    po_id = db.Column(db.Integer, db.ForeignKey('purchase_order.id'), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey('inventory.id'))
    item_name = db.Column(db.String(100))
    quantity = db.Column(db.Float, nullable=False)
    unit_price = db.Column(db.Float, nullable=False)
    total_price = db.Column(db.Float, nullable=False)
    notes = db.Column(db.Text)
    
    # Relationships
    item = db.relationship('Inventory', backref='purchase_order_items')

class Bill(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    po_id = db.Column(db.Integer, db.ForeignKey('purchase_order.id'))
    vendor_id = db.Column(db.Integer, db.ForeignKey('vendor.id'), nullable=False)
    date = db.Column(db.Date, nullable=False)
    bill_number = db.Column(db.String(50))
    total_amount = db.Column(db.Float, nullable=False)
    tax = db.Column(db.Float, default=0)
    shipping = db.Column(db.Float, default=0)
    file_path = db.Column(db.String(255))  # Path to uploaded bill scan
    payment_status = db.Column(db.String(20), default='pending')  # pending, paid
    payment_method = db.Column(db.String(50))
    payment_date = db.Column(db.Date)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
class SystemSettings(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    # Notification settings
    require_new_item_approval = db.Column(db.Boolean, default=True)
    notify_admins_on_new_request = db.Column(db.Boolean, default=True)
    notify_requesters_on_status_change = db.Column(db.Boolean, default=True)
    
    # Organization details
    organization_name = db.Column(db.String(100), default="Lab Inventory System")
    organization_logo = db.Column(db.String(255))
    
    # Shipping details
    shipping_name = db.Column(db.String(100))
    shipping_address = db.Column(db.Text)
    shipping_gst = db.Column(db.String(20))
    shipping_phone = db.Column(db.String(20))
    shipping_contact = db.Column(db.String(100))
    
    # Billing details
    same_as_shipping = db.Column(db.Boolean, default=True)
    billing_name = db.Column(db.String(100))
    billing_address = db.Column(db.Text)
    billing_gst = db.Column(db.String(20))
    
    # Terms and conditions
    terms_and_conditions = db.Column(db.Text)
    payment_terms = db.Column(db.String(50), default="50% advance and 50% upon delivery")
    delivery_terms = db.Column(db.String(50), default="The vendor is responsible for ensuring timely delivery")
    quality_terms = db.Column(db.String(50), default="Products must meet acceptable quality standards")
    
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

# --- Project Model ---
class Project(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    description = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<Project {self.name}>"

# User loader for Flask-Login
@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

# Forms
class LoginForm(FlaskForm):
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired()])
    submit = SubmitField('Login')

class UserForm(FlaskForm):
    name = StringField('Name', validators=[DataRequired()])
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired(), Length(min=6)])
    confirm_password = PasswordField('Confirm Password', validators=[DataRequired(), EqualTo('password')])
    role = SelectField('Role', choices=[('admin', 'Admin'), ('staff', 'Lab Staff'), 
                                      ('purchase_manager', 'Purchase Manager'), ('viewer', 'Viewer')])
    submit = SubmitField('Add User')

class CategoryForm(FlaskForm):
    name = StringField('Category Name', validators=[DataRequired()])
    description = TextAreaField('Description')
    submit = SubmitField('Save Category')

class InventoryForm(FlaskForm):
    item_name = StringField('Item Name', validators=[DataRequired()])
    catalog_number = StringField('Catalog Number')
    category_id = SelectField('Category', coerce=int, validators=[DataRequired()])
    vendor_id = SelectField('Vendor', coerce=int, validators=[DataRequired()])
    quantity_in_stock = FloatField('Quantity in Stock', default=0)
    pack_size = StringField('Pack Size')
    location = StringField('Storage Location', validators=[Optional()])
    unit_price = FloatField('Unit Price', validators=[Optional()])
    expiry_date = DateField('Expiry Date', format='%Y-%m-%d', validators=[Optional()])
    min_stock_alert = FloatField('Minimum Stock Alert', default=5)
    notes = TextAreaField('Notes')
    submit = SubmitField('Save Item')

class StockMovementForm(FlaskForm):
    quantity = FloatField('Quantity', validators=[DataRequired()])
    reason = TextAreaField('Reason', validators=[DataRequired()])
    submit = SubmitField('Submit')

class VendorForm(FlaskForm):
    name = StringField('Vendor Name', validators=[DataRequired()])
    contact_person = StringField('Contact Person')
    email = StringField('Email', validators=[Optional(), Email()])
    phone = StringField('Phone')
    address = TextAreaField('Address')
    gst_no = StringField('GST No.')  # Added GST No. field
    submit = SubmitField('Save Vendor')

class PurchaseOrderForm(FlaskForm):
    po_number = StringField('PO Number', render_kw={'readonly': True})
    vendor_id = SelectField('Vendor', coerce=int, validators=[DataRequired()])
    date = DateField('Date', format='%Y-%m-%d', default=date.today)
    project_name = StringField('Project/Department')
    status = SelectField('Status', choices=[('draft', 'Draft'), ('sent', 'Sent'), ('received', 'Received'), ('cancelled', 'Cancelled')], default='draft')
    subtotal = FloatField('Subtotal (₹)', default=0)
    tax = FloatField('Tax (₹)', default=0)
    shipping = FloatField('Shipping (₹)', default=0)
    total = FloatField('Total (₹)', default=0)
    currency = SelectField('Currency', choices=[('INR', 'Indian Rupees')], default='INR')
    notes = TextAreaField('Notes')
    submit = SubmitField('Save Purchase Order')
    
class NewItemRequestForm(FlaskForm):
    item_name = StringField('Item Name', validators=[DataRequired()])
    catalog_number = StringField('Catalog Number')
    category_id = SelectField('Category', coerce=int, validators=[DataRequired()])
    vendor_id = SelectField('Vendor', coerce=int, validators=[DataRequired()])
    quantity = FloatField('Quantity', validators=[DataRequired(), NumberRange(min=0.1)])
    unit_price = FloatField('Estimated Unit Price', validators=[Optional()])
    tax = FloatField('Estimated Tax (%)', validators=[Optional(), NumberRange(min=0, max=100)], default=0)
    urgency = SelectField('Urgency', choices=[
        ('low', 'Low - Not urgent'),
        ('normal', 'Normal - Within a month'),
        ('high', 'High - Within a week'),
        ('critical', 'Critical - ASAP')
    ], default='normal')
    reason = TextAreaField('Reason for Request', validators=[DataRequired()])
    specifications = TextAreaField('Item Specifications')
    project_id = SelectField('Project', coerce=int, validators=[Optional()])
    submit = SubmitField('Submit Request')

class BillForm(FlaskForm):
    bill_number = StringField('Bill/Invoice Number')
    vendor_id = SelectField('Vendor', coerce=int, validators=[DataRequired()])
    po_id = SelectField('Purchase Order', coerce=int, validators=[Optional()], choices=[])
    date = DateField('Date', format='%Y-%m-%d', default=date.today, validators=[DataRequired()])
    total_amount = FloatField('Total Amount', validators=[DataRequired()])
    tax = FloatField('Tax', default=0)
    shipping = FloatField('Shipping', default=0)
    payment_status = SelectField('Payment Status', choices=[('pending', 'Pending'), ('paid', 'Paid')], default='pending')
    payment_method = StringField('Payment Method')
    payment_date = DateField('Payment Date', format='%Y-%m-%d', validators=[Optional()])
    notes = TextAreaField('Notes')
    bill_file = FileField('Upload Bill', validators=[FileAllowed(['pdf', 'jpg', 'png'], 'PDF, JPG or PNG files only')])
    submit = SubmitField('Save Bill')

class ProjectForm(FlaskForm):
    name = StringField('Project Name', validators=[DataRequired()])
    description = TextAreaField('Description')
    submit = SubmitField('Add Project')

# Routes
@app.route('/')
@login_required
def index():
    # Dashboard data
    total_items = Inventory.query.count()
    low_stock_items = Inventory.query.filter(Inventory.quantity_in_stock <= Inventory.min_stock_alert).count()
    recent_purchases = PurchaseOrder.query.order_by(PurchaseOrder.date.desc()).limit(5).all()
    pending_approvals = ItemRequest.query.filter_by(status='pending').count()

    # Get monthly expenses for the past 6 months
    monthly_expenses = []
    monthly_labels = []
    current_date = date.today()
    for i in range(5, -1, -1):
        month_offset = (current_date.month - i - 1) % 12 + 1
        year_offset = current_date.year - (1 if current_date.month <= i else 0)
        if month_offset == 12:
            start_date = date(year_offset, month_offset, 1)
            end_date = date(year_offset + 1, 1, 1) - timedelta(days=1)
        else:
            start_date = date(year_offset, month_offset, 1)
            end_date = date(year_offset, month_offset + 1, 1) - timedelta(days=1)
        month_name = start_date.strftime('%b')
        monthly_labels.append(month_name)
        month_bills = Bill.query.filter(
            Bill.date >= start_date,
            Bill.date <= end_date
        ).all()
        if month_bills:
            month_expenses = sum(bill.total_amount for bill in month_bills)
        else:
            month_expenses = 0
        monthly_expenses.append(month_expenses)

    # Get stock usage by category (old chart, now replaced)
    # ...existing code for stock_usage_data...

    # Prepare category-wise inventory data for new pie chart
    categories = Category.query.all()
    category_labels = []
    category_totals = []
    for category in categories:
        category_labels.append(category.name)
        category_totals.append(len(category.inventory_items))
    if not category_labels:
        category_labels = ['No Data']
        category_totals = [1]

    # Items expiring soon (within 30 days)
    expiring_soon_count = Inventory.query.filter(
        Inventory.expiry_date != None,
        Inventory.expiry_date > date.today(),
        Inventory.expiry_date <= date.today() + timedelta(days=30)
    ).count()

    return render_template(
        'index.html',
        total_items=total_items,
        low_stock_items=low_stock_items,
        recent_purchases=recent_purchases,
        pending_approvals=pending_approvals,
        monthly_expenses=monthly_expenses,
        monthly_labels=monthly_labels,
        category_labels=category_labels,
        category_totals=category_totals,
        expiring_soon_count=expiring_soon_count
    )

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    
    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data).first()
        if user and user.check_password(form.password.data):
            login_user(user)
            next_page = request.args.get('next')
            return redirect(next_page or url_for('index'))
        else:
            flash('Invalid email or password', 'danger')
    
    return render_template('login.html', form=form)

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

# Admin routes for user management
@app.route('/users')
@login_required
def users():
    if current_user.role != 'admin':
        flash('Access denied. Admin privileges required.', 'danger')
        return redirect(url_for('index'))
    
    users = User.query.all()
    return render_template('users.html', users=users)

@app.route('/users/add', methods=['GET', 'POST'])
@login_required
def add_user():
    if current_user.role != 'admin':
        flash('Access denied. Admin privileges required.', 'danger')
        return redirect(url_for('index'))
    
    form = UserForm()
    if form.validate_on_submit():
        # Check if email already exists
        if User.query.filter_by(email=form.email.data).first():
            flash('Email already registered', 'danger')
            return render_template('add_user.html', form=form)
        
        user = User(name=form.name.data, email=form.email.data, role=form.role.data)
        user.set_password(form.password.data)
        db.session.add(user)
        db.session.commit()
        flash('User added successfully', 'success')
        return redirect(url_for('users'))
    
    return render_template('add_user.html', form=form)

# --- User Management: Edit User ---
@app.route('/users/edit/<int:user_id>', methods=['GET', 'POST'])
@login_required
def edit_user(user_id):
    if current_user.role != 'admin':
        flash('Access denied. Admin privileges required.', 'danger')
        return redirect(url_for('users'))
    user = User.query.get_or_404(user_id)
    form = UserForm(obj=user)
    # Remove password requirement for editing
    form.password.validators = []
    form.confirm_password.validators = []
    if form.validate_on_submit():
        user.name = form.name.data
        user.email = form.email.data
        user.role = form.role.data
        # Only update password if provided
        if form.password.data:
            user.set_password(form.password.data)
        db.session.commit()
        flash('User updated successfully', 'success')
        return redirect(url_for('users'))
    return render_template('add_user.html', form=form, edit_mode=True, user=user)

# Inventory Management Routes
@app.route('/inventory/add', methods=['GET', 'POST'])
@login_required
def add_inventory():
    form = InventoryForm()
    # Populate category and vendor choices
    form.category_id.choices = [(c.id, c.name) for c in Category.query.all()]
    form.vendor_id.choices = [(v.id, v.name) for v in Vendor.query.all()]

    # Populate storage location choices for datalist
    location_choices = [(loc.name, loc.name) for loc in StorageLocation.query.order_by(StorageLocation.name).all()]
    form.location.choices = location_choices

    if request.method == 'POST':
        # Get location from form (from input box, not select)
        location_value = request.form.get('location', '').strip()
        form.location.data = location_value

    if form.validate_on_submit():
        item = Inventory(
            item_name=form.item_name.data,
            catalog_number=form.catalog_number.data,
            category_id=form.category_id.data,
            vendor_id=form.vendor_id.data,
            quantity_in_stock=form.quantity_in_stock.data,
            pack_size=form.pack_size.data,
            location=form.location.data,
            unit_price=form.unit_price.data,
            expiry_date=form.expiry_date.data,
            min_stock_alert=form.min_stock_alert.data
        )
        db.session.add(item)
        # Save new storage location if not already present and not empty
        if form.location.data and not StorageLocation.query.filter_by(name=form.location.data).first():
            db.session.add(StorageLocation(name=form.location.data))
        db.session.commit()
        # Record stock movement
        if form.quantity_in_stock.data > 0:
            movement = StockMovement(
                item_id=item.id,
                change_type='add',
                quantity=form.quantity_in_stock.data,
                user_id=current_user.id,
                reason='Initial stock',
                approved=True,
                approved_by_id=current_user.id
            )
            db.session.add(movement)
            db.session.commit()
        flash('Inventory item added successfully', 'success')
        return redirect(url_for('inventory'))
    return render_template('inventory/add_inventory.html', form=form)

@app.route('/inventory/edit/<int:item_id>', methods=['GET', 'POST'])
@login_required
def edit_inventory(item_id):
    item = Inventory.query.get_or_404(item_id)
    form = InventoryForm(obj=item)
    form.category_id.choices = [(c.id, c.name) for c in Category.query.all()]
    form.vendor_id.choices = [(v.id, v.name) for v in Vendor.query.all()]
    
    if form.validate_on_submit():
        old_quantity = item.quantity_in_stock
        item.item_name = form.item_name.data
        item.catalog_number = form.catalog_number.data
        item.category_id = form.category_id.data
        item.vendor_id = form.vendor_id.data
        item.quantity_in_stock = form.quantity_in_stock.data
        item.pack_size = form.pack_size.data
        item.location = form.location.data
        item.unit_price = form.unit_price.data
        item.expiry_date = form.expiry_date.data
        item.min_stock_alert = form.min_stock_alert.data
        item.updated_at = datetime.utcnow()
        db.session.commit()
        
        # Record stock movement if quantity changed
        quantity_change = form.quantity_in_stock.data - old_quantity
        if quantity_change != 0:
            movement = StockMovement(
                item_id=item.id,
                change_type='add' if quantity_change > 0 else 'remove',
                quantity=abs(quantity_change),
                user_id=current_user.id,
                reason='Inventory adjustment',
                approved=True,
                approved_by_id=current_user.id
            )
            db.session.add(movement)
            db.session.commit()
        
        flash('Inventory item updated successfully', 'success')
        return redirect(url_for('inventory'))
    
    return render_template('inventory/edit_inventory.html', form=form, item=item)

@app.route('/inventory/view/<int:item_id>')
@login_required
def view_inventory(item_id):
    item = Inventory.query.get_or_404(item_id)
    movements = StockMovement.query.filter_by(item_id=item.id).order_by(StockMovement.date.desc()).all()
    return render_template('inventory/view_inventory.html', item=item, movements=movements)

@app.route('/inventory/delete/<int:item_id>')
@login_required
def delete_inventory(item_id):
    if current_user.role not in ['admin', 'staff']:
        flash('You do not have permission to delete inventory items', 'danger')
        return redirect(url_for('inventory'))
    
    item = Inventory.query.get_or_404(item_id)

    # Delete associated stock movements
    StockMovement.query.filter_by(item_id=item.id).delete()

    db.session.delete(item)
    db.session.commit()
    flash('Inventory item and related stock movements deleted successfully', 'success')
    return redirect(url_for('inventory'))


@app.route('/inventory/stock-movement/<int:item_id>', methods=['GET', 'POST'])
@login_required
def stock_movement(item_id):
    item = Inventory.query.get_or_404(item_id)
    form = StockMovementForm()
    
    if form.validate_on_submit():
        movement_type = request.form.get('movement_type')
        if movement_type not in ['add', 'remove']:
            flash('Invalid movement type', 'danger')
            return redirect(url_for('stock_movement', item_id=item.id))
        
        # Check if removing more than available
        if movement_type == 'remove' and form.quantity.data > item.quantity_in_stock:
            flash(f'Cannot remove more than available stock ({item.quantity_in_stock})', 'danger')
            return redirect(url_for('stock_movement', item_id=item.id))
        
        movement = StockMovement(
            item_id=item.id,
            change_type=movement_type,
            quantity=form.quantity.data,
            user_id=current_user.id,
            reason=form.reason.data
        )
        
        # Auto-approve for admin and staff
        if current_user.role in ['admin', 'staff']:
            movement.approved = True
            movement.approved_by_id = current_user.id
            
            # Update inventory quantity
            if movement_type == 'add':
                item.quantity_in_stock += form.quantity.data
            else:  # remove
                item.quantity_in_stock -= form.quantity.data
            
            flash('Stock movement recorded and inventory updated', 'success')
        else:
            flash('Stock movement request submitted for approval', 'success')
        
        db.session.add(movement)
        db.session.commit()
        return redirect(url_for('inventory'))
    
    return render_template('inventory/stock_movement.html', form=form, item=item)

# Category Management
@app.route('/categories')
@login_required
def categories():
    categories = Category.query.all()
    return render_template('inventory/categories.html', categories=categories)

@app.route('/categories/add', methods=['GET', 'POST'])
@login_required
def add_category():
    if current_user.role not in ['admin', 'staff']:
        flash('You do not have permission to add categories', 'danger')
        return redirect(url_for('categories'))
    
    form = CategoryForm()
    if form.validate_on_submit():
        category = Category(name=form.name.data, description=form.description.data)
        db.session.add(category)
        db.session.commit()
        flash('Category added successfully', 'success')
        return redirect(url_for('categories'))
    
    return render_template('inventory/add_category.html', form=form)

# Vendor Management
@app.route('/vendors')
@login_required
def vendors():
    vendors = Vendor.query.all()
    return render_template('purchasing/vendors.html', vendors=vendors)

@app.route('/vendors/add', methods=['GET', 'POST'])
@login_required
def add_vendor():
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('You do not have permission to add vendors', 'danger')
        return redirect(url_for('vendors'))
    form = VendorForm()
    if form.validate_on_submit():
        # Check for existing vendor with the same name (case-insensitive)
        existing_vendor = Vendor.query.filter(db.func.lower(Vendor.name) == form.name.data.strip().lower()).first()
        if existing_vendor:
            flash('A vendor with this name already exists. Please edit the existing vendor or use a different name.', 'warning')
            return render_template('purchasing/add_vendor.html', form=form)
        vendor = Vendor(
            name=form.name.data,
            contact_person=form.contact_person.data,
            email=form.email.data,
            phone=form.phone.data,
            address=form.address.data,
            gst_no=form.gst_no.data  # Save GST No.
        )
        db.session.add(vendor)
        db.session.commit()
        flash('Vendor added successfully', 'success')
        return redirect(url_for('vendors'))
    return render_template('purchasing/add_vendor.html', form=form)

# --- Vendor Management: View, Edit, Delete ---
@app.route('/vendors/view/<int:vendor_id>')
@login_required
def view_vendor(vendor_id):
    vendor = Vendor.query.get_or_404(vendor_id)
    return render_template('purchasing/view_vendor.html', vendor=vendor)

@app.route('/vendors/items/<int:vendor_id>')
@login_required
def view_items(vendor_id):
    vendor = Vendor.query.get_or_404(vendor_id)
    items = Inventory.query.filter_by(vendor_id=vendor_id).all()
    return render_template('purchasing/vendor_items.html', vendor=vendor, items=items)

@app.route('/vendors/edit/<int:vendor_id>', methods=['GET', 'POST'])
@login_required
def edit_vendor(vendor_id):
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('You do not have permission to edit vendors', 'danger')
        return redirect(url_for('vendors'))
    vendor = Vendor.query.get_or_404(vendor_id)
    form = VendorForm(obj=vendor)
    if form.validate_on_submit():
        vendor.name = form.name.data
        vendor.contact_person = form.contact_person.data
        vendor.email = form.email.data
        vendor.phone = form.phone.data
        vendor.address = form.address.data
        vendor.gst_no = form.gst_no.data  # Update GST No.
        db.session.commit()
        flash('Vendor updated successfully', 'success')
        return redirect(url_for('vendors'))
    return render_template('purchasing/edit_vendor.html', form=form, vendor=vendor)

@app.route('/vendors/delete/<int:vendor_id>')
@login_required
def delete_vendor(vendor_id):
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('You do not have permission to delete vendors', 'danger')
        return redirect(url_for('vendors'))
   
   
    vendor = Vendor.query.get_or_404(vendor_id)
    db.session.delete(vendor)
    db.session.commit()
    flash('Vendor deleted successfully', 'success')
    return redirect(url_for('vendors'))

# --- Category Management: View, Edit, Delete ---
@app.route('/categories/view/<int:category_id>')
@login_required
def view_category(category_id):
    category = Category.query.get_or_404(category_id)
    items = Inventory.query.filter_by(category_id=category.id).all()
    return render_template('inventory/view_category.html', category=category, items=items)

@app.route('/categories/edit/<int:category_id>', methods=['GET', 'POST'])
@login_required
def edit_category(category_id):
    if current_user.role not in ['admin', 'staff']:
        flash('You do not have permission to edit categories', 'danger')
        return redirect(url_for('categories'))
    category = Category.query.get_or_404(category_id)
    form = CategoryForm(obj=category)
    if form.validate_on_submit():
        category.name = form.name.data
        category.description = form.description.data
        db.session.commit()
        flash('Category updated successfully', 'success')
        return redirect(url_for('categories'))
    return render_template('inventory/add_category.html', form=form, category=category)

@app.route('/categories/delete/<int:category_id>')
@login_required
def delete_category(category_id):
    if current_user.role not in ['admin', 'staff']:
        flash('You do not have permission to delete categories', 'danger')
        return redirect(url_for('categories'))
    category = Category.query.get_or_404(category_id)
    if category.inventory_items:
        flash('Cannot delete category with inventory items', 'danger')
        return redirect(url_for('categories'))
    db.session.delete(category)
    db.session.commit()
    flash('Category deleted successfully', 'success')
    return redirect(url_for('categories'))

# Purchase Order Management
@app.route('/purchase-orders')
@login_required
def purchase_orders():
    purchase_orders = PurchaseOrder.query.all()
    vendors = Vendor.query.all()
    return render_template('purchasing/purchase_order.html', purchase_orders=purchase_orders, vendors=vendors)

@app.route('/create_po/<int:vendor_id>', methods=['GET'])
@login_required
def create_po(vendor_id):
    return redirect(url_for('create_purchase_order', vendor_id=vendor_id))

@app.route('/purchase-orders/create', methods=['GET', 'POST'])
@app.route('/vendors/<int:vendor_id>/create_po', methods=['GET', 'POST'])
@login_required
def create_purchase_order(vendor_id=None):
    if current_user.role not in ['admin', 'purchase_manager']:
       
        flash('You do not have permission to create purchase orders', 'danger')
        return redirect(url_for('purchase_orders'))
    
    form = PurchaseOrderForm()
    if vendor_id:
        vendor = Vendor.query.get_or_404(vendor_id)
        form.vendor_id.choices = [(vendor.id, vendor.name)]
        form.vendor_id.data = vendor.id
    else:
        form.vendor_id.choices = [(v.id, v.name) for v in Vendor.query.all()]
    
    # Generate PO number
    if not form.po_number.data:
        year = datetime.now().strftime('%Y')
        month = datetime.now().strftime('%m')
        count = PurchaseOrder.query.count() + 1
        form.po_number.data = f'PO-{year}{month}-{count:04d}'
    


    if form.validate_on_submit():
        # Get items from form data
        items_data = []
        for key, value in request.form.items():
            if key.startswith('items[') and key.endswith('][item_id]'):
                index = key.split('[')[1].split(']')[0]
                item_id = request.form.get(f'items[{index}][item_id]')
                quantity = float(request.form.get(f'items[{index}][quantity]'))
                unit_price = float(request.form.get(f'items[{index}][unit_price]'))
                tax = float(request.form.get(f'items[{index}][tax]', 0))
                total = float(request.form.get(f'items[{index}][total]', 0))
                
                item = Inventory.query.get(item_id)
                if item:
                    items_data.append({
                        'item_id': item_id,
                        'item_name': item.item_name,
                        'catalog_number': item.catalog_number,
                        'quantity': quantity,
                        'unit_price': unit_price,
                        'tax': tax,
                        'total': total
                    })
        
        # Create PO
        po = PurchaseOrder(
            po_number=form.po_number.data,
            vendor_id=form.vendor_id.data,
            project_name=form.project_name.data,
            date=form.date.data,
            approved_by_id=current_user.id,
            items_json=json.dumps(items_data),
            subtotal=form.subtotal.data,
            tax=form.tax.data,
            shipping=form.shipping.data,
            total=form.total.data,
            status=form.status.data,
            notes=form.notes.data
        )
        db.session.add(po)
        db.session.commit()
        
        if 'save_send' in request.form:
            # Send email to vendor
            try:
                vendor = Vendor.query.get(form.vendor_id.data)
                if vendor.email:
                    send_po_email(po, vendor)
                    flash('Purchase order created and sent to vendor', 'success')
                else:
                    flash('Purchase order created but not sent (vendor has no email)', 'warning')
            except Exception as e:
                flash(f'Purchase order created but email failed: {str(e)}', 'warning')
        else:
            flash('Purchase order saved as draft', 'success')
        
        return redirect(url_for('purchase_orders'))
    
    inventory_items = Inventory.query.all()
    return render_template('purchasing/create_purchase_order.html', form=form, inventory_items=inventory_items)

@app.route('/purchase-orders/view/<int:po_id>')
@login_required
def view_purchase_order(po_id):
    po = PurchaseOrder.query.get_or_404(po_id)
    items = json.loads(po.items_json) if po.items_json else []
    return render_template('purchasing/view_purchase_order.html', po=po, items=items)

@app.route('/purchase-orders/download/<int:po_id>')
@login_required
def download_po_pdf(po_id, return_data=False):
    po = PurchaseOrder.query.get_or_404(po_id)
    
    # Get system settings for organization details
    settings = SystemSettings.query.first()
    
    # Use the enhanced PO PDF generator
    from enhanced_po_pdf import generate_enhanced_po_pdf
    buffer = generate_enhanced_po_pdf(po, settings, return_data=True)
    
    if return_data:
        return buffer
    
    # Return the PDF as a downloadable file
    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"PO_{po.po_number}.pdf",
        mimetype='application/pdf'
    )
    
    # Items table
    if items:
        items_data = [["Item", "Catalog #", "Quantity", "Unit Price", "Tax", "Total"]]
        for item in items:
            items_data.append([
                item.get('item_name', ''),
                item.get('catalog_number', ''),
                item.get('quantity', ''),
                f"₹{item.get('unit_price', 0):.2f}",
                f"{item.get('tax', 0):.2f}%",
                f"₹{item.get('total', 0):.2f}"
            ])
        
        # Add totals
        items_data.append(["" for _ in range(4)] + ["Subtotal:", f"₹{po.subtotal:.2f}"])
        items_data.append(["" for _ in range(4)] + ["Tax:", f"₹{po.tax:.2f}"])
        items_data.append(["" for _ in range(4)] + ["Shipping:", f"₹{po.shipping:.2f}"])
        items_data.append(["" for _ in range(4)] + ["Total:", f"₹{po.total:.2f}"])
        
        items_table = Table(items_data, colWidths=[120, 80, 60, 80, 60, 80])
        items_table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
            ('ALIGN', (2, 1), (-1, -1), 'RIGHT'),
        ]))
        elements.append(items_table)
    
    # Notes
    if po.notes:
        elements.append(Spacer(1, 24))
        elements.append(Paragraph("Notes:", styles['Heading3']))
        elements.append(Paragraph(po.notes, styles['Normal']))
    
    # Signatures
    elements.append(Spacer(1, 48))
    sig_data = [
        ["Approved By:", "Received By:"],
        [f"{po.approved_by.name if po.approved_by else ''}\n\n_______________________", "\n\n_______________________"],
        [f"Date: {datetime.now().strftime('%Y-%m-%d')}", "Date: _______________"]
    ]
    sig_table = Table(sig_data, colWidths=[250, 250])
    sig_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
    ]))
    elements.append(sig_table)
    
    # Build PDF
    doc.build(elements)
    buffer.seek(0)
    
    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"PO-{po.po_number}.pdf",
        mimetype='application/pdf'
    )

# Helper function to send PO email
def send_po_email(po, vendor):
    if not vendor.email:
        return False
        
    try:
        subject = f"Purchase Order {po.po_number} from Lab Inventory System"
        body = f"""Dear {vendor.contact_person or vendor.name},

Please find attached Purchase Order {po.po_number}.

Order Details:
Date: {po.date.strftime('%Y-%m-%d')}
Total Amount: ₹{po.total:.2f}

Please contact us if you have any questions.

Thank you,
{po.approved_by.name if po.approved_by else 'Lab Inventory System'}"""

        # Generate PDF
        pdf_buffer = download_po_pdf(po.id, return_data=True)
        pdf_buffer.seek(0)

        msg = Message(subject, recipients=[vendor.email])
        msg.body = body
        msg.attach("purchase_order.pdf", "application/pdf", pdf_buffer.getvalue())
        
        mail.send(msg)
        return True
    except Exception as e:
        app.logger.error(f"Failed to send PO email: {str(e)}")
        return False

# Bill Management Routes
@app.route('/bills')
@login_required
def bills():
    bills = Bill.query.all()
    vendors = Vendor.query.all()
    
    # Calculate summary statistics
    pending_amount = sum(bill.total_amount for bill in bills if bill.payment_status == 'pending')
    paid_amount = sum(bill.total_amount for bill in bills if bill.payment_status == 'paid')
    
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
    purchase_orders = PurchaseOrder.query.order_by(PurchaseOrder.date.desc()).all()
    form.vendor_id.choices = [(v.id, v.name) for v in vendors]
    form.po_id.choices = [(po.id, f"{po.po_number} - {po.vendor.name}") for po in purchase_orders]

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
            po_id=form.po_id.data if form.po_id.data and form.po_id.data > 0 else None,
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
    form.vendor_id.choices = [(v.id, v.name) for v in Vendor.query.all()]
    form.po_id = SelectField('Purchase Order', coerce=int, validators=[Optional()], choices=[])
    form.po_id.choices = [(0, 'None')] + [(po.id, f"PO-{po.po_number} ({po.date.strftime('%Y-%m-%d')})") for po in PurchaseOrder.query.order_by(PurchaseOrder.date.desc()).all()]
    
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
        bill.po_id = form.po_id.data if form.po_id.data and form.po_id.data > 0 else None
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
        return redirect(url_for('bills'))
    
    return render_template('purchasing/add_bill.html', form=form, bill=bill)

@app.route('/bills/delete/<int:bill_id>')
@login_required
def delete_bill(bill_id):
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('You do not have permission to delete bills', 'danger')
        return redirect(url_for('bills'))
        
    bill = Bill.query.get_or_404(bill_id)
    
    # Delete file if exists
    if bill.file_path and os.path.exists(bill.file_path):
        os.remove(bill.file_path)
        
    db.session.delete(bill)
    db.session.commit()
    flash('Bill deleted successfully', 'success')
    return redirect(url_for('bills'))

@app.route('/bills/mark-paid/<int:bill_id>')
@login_required
def mark_bill_paid(bill_id):
    if current_user.role not in ['admin', 'purchase_manager']:
        flash('You do not have permission to update bill status', 'danger')
        return redirect(url_for('bills'))
        
    bill = Bill.query.get_or_404(bill_id)
    bill.payment_status = 'paid'
    bill.payment_date = date.today()
    db.session.commit()
    flash('Bill marked as paid', 'success')
    return redirect(url_for('bills'))

@app.route('/purchase-orders/receive/<int:po_id>')
@login_required
def mark_po_received(po_id):
    if current_user.role not in ['admin', 'purchase_manager', 'staff']:
        flash('You do not have permission to receive purchase orders', 'danger')
        return redirect(url_for('purchase_orders'))
        
    po = PurchaseOrder.query.get_or_404(po_id)
    if po.status != 'sent':
        flash('Only sent purchase orders can be marked as received', 'warning')
        return redirect(url_for('purchase_orders'))
        
    po.status = 'received'
    po.received_date = datetime.utcnow()
    po.received_by_id = current_user.id
    
    # Update inventory quantities
    if po.items_json:
        items = json.loads(po.items_json)
        for item in items:
            inventory_item = Inventory.query.get(item.get('item_id'))
            if inventory_item:
                quantity = float(item.get('quantity', 0))
                inventory_item.quantity_in_stock += quantity
                
                # Record stock movement
                movement = StockMovement(
                    item_id=inventory_item.id,
                    change_type='add',
                    quantity=quantity,
                    user_id=current_user.id,
                    reason=f'Received from PO #{po.po_number}',
                    approved=True,
                    approved_by_id=current_user.id
                )
                db.session.add(movement)
    
    db.session.commit()
    flash('Purchase order marked as received and inventory updated', 'success')
    return redirect(url_for('purchase_orders'))

# Financial Reports and Analytics Routes
@app.route('/reports/financial')
@login_required
def financial_dashboard():
    from datetime import timedelta
    
    # Get all bills for calculations
    bills = Bill.query.all()
    vendors = Vendor.query.all()
    
    # Calculate summary statistics
    total_expenses = sum(bill.total_amount for bill in bills)
    pending_amount = sum(bill.total_amount for bill in bills if bill.payment_status == 'pending')
    paid_amount = sum(bill.total_amount for bill in bills if bill.payment_status == 'paid')
    
    # Calculate payment rate
    paid_count = sum(1 for bill in bills if bill.payment_status == 'paid')
    pending_count = sum(1 for bill in bills if bill.payment_status == 'pending')
    payment_rate = 0
    if bills:
        payment_rate = int((paid_count / len(bills)) * 100)
    
    # Get monthly expenses for the past year
    months = []
    monthly_expenses = []
    
    # Get current date and go back 12 months
    current_date = datetime.now()
    for i in range(11, -1, -1):
        # Calculate the month
        month_date = current_date.replace(day=1) - timedelta(days=i*30)
        month_name = month_date.strftime('%b %Y')
        months.append(month_name)
        
        # Calculate expenses for this month
        month_start = month_date.replace(day=1)
        if i > 0:
            next_month = month_date.replace(day=28) + timedelta(days=4)
            month_end = next_month.replace(day=1) - timedelta(days=1)
        else:
            month_end = current_date
        
        month_expenses = sum(bill.total_amount for bill in bills 
                            if bill.date >= month_start.date() and bill.date <= month_end.date())
        monthly_expenses.append(month_expenses)
    
    # Get expenses by vendor
    vendor_names = [vendor.name for vendor in vendors]
    vendor_expenses = []
    
    for vendor in vendors:
        vendor_total = sum(bill.total_amount for bill in bills if bill.vendor_id == vendor.id)
        vendor_expenses.append(vendor_total)
    
    # Get recent bills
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
                          vendor_names=vendor_names,
                          vendor_expenses=vendor_expenses,
                          recent_bills=recent_bills,
                          vendors=vendors)

# Context processor to make 'now' available in all templates
@app.context_processor
def inject_now():
    return {'now': datetime.utcnow()}

# Initialize the database
def create_tables():
    # Create upload directories
    os.makedirs(os.path.join(app.config['UPLOAD_FOLDER'], 'bills'), exist_ok=True)
    
    db.create_all()
    # Create admin user if not exists
    if not User.query.filter_by(email='admin@example.com').first():
        admin = User(name='Admin', email='admin@example.com', role='admin')
        admin.set_password('admin123')
        db.session.add(admin)
        db.session.commit()
        
    # Create default categories if none exist
    if Category.query.count() == 0:
        categories = [
            Category(name='Chemicals', description='Laboratory chemicals and reagents'),
            Category(name='Glassware', description='Laboratory glassware'),
            Category(name='Instruments', description='Laboratory instruments and equipment'),
            Category(name='Consumables', description='Consumable laboratory supplies'),
            Category(name='Safety', description='Safety equipment and supplies')
        ]
        db.session.add_all(categories)
        db.session.commit()

# Initialize database tables and default data
with app.app_context():
    create_tables()

@app.route('/get_purchase_orders')
@login_required
def get_purchase_orders():
    vendor_id = request.args.get('vendor_id')
    if not vendor_id:
        return jsonify([])
    
    purchase_orders = PurchaseOrder.query.filter_by(vendor_id=vendor_id).order_by(PurchaseOrder.date.desc()).all()
    return jsonify([{
        'id': po.id,
        'po_number': po.po_number,
        'date': po.date.strftime('%Y-%m-%d')
    } for po in purchase_orders])

@app.route('/notifications')
@login_required
def notifications():
    notifications = []
    now = datetime.utcnow()
    # New item requests (for admin/purchase_manager)
    if current_user.role in ['admin', 'purchase_manager']:
        new_requests = NewItemRequest.query.filter_by(status='new').order_by(NewItemRequest.date_requested.desc()).all()
        for req in new_requests:
            notifications.append({
                'message': f'New item request: {req.item_name}',
                'url': url_for('view_new_item_request', request_id=req.id),
                'time': req.date_requested.strftime('%b %d, %H:%M')
            })
    # Your requests received
    received_requests = NewItemRequest.query.filter_by(requester_id=current_user.id, status='received').order_by(NewItemRequest.date_received.desc()).all()
    for req in received_requests:
        notifications.append({
            'message': f'Your request received: {req.item_name}',
            'url': url_for('view_new_item_request', request_id=req.id),
            'time': req.date_received.strftime('%b %d, %H:%M') if req.date_received else ''
        })
    # Low stock alerts (for admin/staff)
    if current_user.role in ['admin', 'staff']:
        low_stock_items = Inventory.query.filter(Inventory.quantity_in_stock <= Inventory.min_stock_alert).all()
        for item in low_stock_items:
            notifications.append({
                'message': f'Low stock: {item.item_name}',
                'url': url_for('low_stock'),
                'time': now.strftime('%b %d, %H:%M')
            })
    # Items expiring soon (all roles)
    expiring_items = Inventory.query.filter(
        Inventory.expiry_date != None,
        Inventory.expiry_date > date.today(),
        Inventory.expiry_date <= date.today() + timedelta(days=30)
    ).all()
    for item in expiring_items:
        notifications.append({
            'message': f'Expiring soon: {item.item_name}',
            'url': url_for('expiry_report'),
            'time': item.expiry_date.strftime('%b %d')
        })
    # Sort notifications by time (most recent first, fallback to now)
    def notif_sort_key(n):
        try:
            return datetime.strptime(n['time'], '%b %d, %H:%M')
        except:
            return now
    notifications.sort(key=notif_sort_key, reverse=True)
    return jsonify({'notifications': notifications})

class StorageLocation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

# --- Project Management Routes ---
@app.route('/projects', methods=['GET'])
@login_required
def projects():
    projects = Project.query.order_by(Project.name).all()
    return jsonify([{'id': p.id, 'name': p.name} for p in projects])

@app.route('/projects/add', methods=['POST'])
@login_required
def add_project():
    name = request.form.get('name')
    description = request.form.get('description', '')
    if not name:
        return jsonify({'success': False, 'message': 'Project name required'}), 400
    if Project.query.filter_by(name=name).first():
        return jsonify({'success': False, 'message': 'Project already exists'}), 400
    project = Project(name=name, description=description)
    db.session.add(project)
    db.session.commit()
    return jsonify({'success': True, 'id': project.id, 'name': project.name})

@app.route('/get_projects')
@login_required
def get_projects():
    projects = Project.query.order_by(Project.name).all()
    return jsonify([{'id': p.id, 'name': p.name} for p in projects])

@app.route('/get_inventory_item_details')
@login_required
def get_inventory_item_details():
    item_id = request.args.get('id', type=int)
    item = Inventory.query.get(item_id)
    if not item:
        return jsonify({}), 404
    # Example: Assume tax is stored in item.unit_price or another field, adjust as needed
    return jsonify({
        'catalog_number': item.catalog_number,
        'tax': getattr(item, 'tax', 0),
        'project_id': getattr(item, 'project_id', None)
    })

# --- Import Log Model (Optional) ---
class ImportLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    filename = db.Column(db.String(255))
    added = db.Column(db.Integer)
    skipped = db.Column(db.Integer)
    overwritten = db.Column(db.Integer)
    details = db.Column(db.Text)  # JSON string of row-level results
    user = db.relationship('User', backref='import_logs')

# --- Inventory Import Route ---
@app.route('/import-inventory', methods=['GET', 'POST'])
@login_required

def import_inventory_new():
    if request.method == 'POST':
        file = request.files.get('file')
        overwrite = request.form.get('overwrite') == 'on'
        if not file or not file.filename.endswith('.xlsx'):
            return render_template('inventory/import_result.html', error='Please upload a valid .xlsx file.')
        try:
            df = pd.read_excel(file)
            # Get required fields from Inventory model columns
            required_fields = ['item_name', 'catalog_number', 'category', 'vendor', 'quantity_in_stock', 'unit_price']
            for field in required_fields:
                if field not in df.columns:
                    return render_template('inventory/import_result.html', error=f"Missing required column: {field}")
            added, skipped, overwritten = 0, 0, 0
            details = []
            for idx, row in df.iterrows():
                # Validate required fields
                if pd.isna(row['item_name']) or pd.isna(row['category']) or pd.isna(row['vendor']):
                    skipped += 1
                    details.append({'row': idx+2, 'action': 'skipped', 'reason': 'Missing required fields'})
                    continue
                # Check for duplicates by item_name and catalog_number
                existing = Inventory.query.filter_by(item_name=row['item_name'], catalog_number=row['catalog_number']).first()
                # Get or create category
                category = Category.query.filter_by(name=row['category']).first()
                if not category:
                    category = Category(name=row['category'])
                    db.session.add(category)
                    db.session.flush()
                # Get or create vendor
                vendor = Vendor.query.filter_by(name=row['vendor']).first()
                if not vendor:
                    vendor = Vendor(name=row['vendor'])
                    db.session.add(vendor)
                    db.session.flush()
                if existing:
                    if overwrite:
                        # Overwrite existing item
                        existing.category_id = category.id
                        existing.vendor_id = vendor.id
                        existing.quantity_in_stock = float(row['quantity_in_stock'])
                        existing.unit_price = float(row['unit_price'])
                        existing.pack_size = row.get('pack_size', '')
                        existing.location = row.get('location', '')
                        existing.expiry_date = pd.to_datetime(row['expiry_date']).date() if 'expiry_date' in row and not pd.isna(row['expiry_date']) else None
                        existing.min_stock_alert = float(row['min_stock_alert']) if 'min_stock_alert' in row and not pd.isna(row['min_stock_alert']) else 5
                        existing.notes = row.get('notes', '')
                        overwritten += 1
                        details.append({'row': idx+2, 'action': 'overwritten'})
                    else:
                        skipped += 1
                        details.append({'row': idx+2, 'action': 'skipped', 'reason': 'Duplicate'})
                    continue
                try:
                    item = Inventory(
                        item_name=row['item_name'],
                        catalog_number=row['catalog_number'],
                        category_id=category.id,
                        vendor_id=vendor.id,
                        quantity_in_stock=float(row['quantity_in_stock']),
                        unit_price=float(row['unit_price']),
                        pack_size=row.get('pack_size', ''),
                        location=row.get('location', ''),
                        expiry_date=pd.to_datetime(row['expiry_date']).date() if 'expiry_date' in row and not pd.isna(row['expiry_date']) else None,
                        min_stock_alert=float(row['min_stock_alert']) if 'min_stock_alert' in row and not pd.isna(row['min_stock_alert']) else 5,
                        notes=row.get('notes', '')
                    )
                    db.session.add(item)
                    added += 1
                    details.append({'row': idx+2, 'action': 'added'})
                except Exception as e:
                    skipped += 1
                    details.append({'row': idx+2, 'action': 'skipped', 'reason': str(e)})
            db.session.commit()
            # Optional: Log import
            log = ImportLog(user_id=current_user.id, filename=file.filename, added=added, skipped=skipped, overwritten=overwritten, details=json.dumps(details))
            db.session.add(log)
            db.session.commit()
            return render_template('inventory/import_result.html', added=added, skipped=skipped, overwritten=overwritten, details=details)
        except Exception as e:
            return render_template('inventory/import_result.html', error=f'Error processing file: {str(e)}')
    # GET: show upload form
    return render_template('inventory/import_inventory.html')

# --- Inventory Export Route ---
@app.route('/export-inventory')
@login_required
def export_inventory_new():
    items = Inventory.query.all()
    if not items:
        return render_template('inventory/import_result.html', error='No inventory data to export.')
    data = []
    for item in items:
        data.append({
            'item_name': item.item_name,
            'catalog_number': item.catalog_number,
            'category': item.category.name if item.category else '',
            'vendor': item.vendor.name if item.vendor else '',
            'quantity_in_stock': item.quantity_in_stock,
            'unit_price': item.unit_price,
            'pack_size': item.pack_size,
            'location': item.location,
            'expiry_date': item.expiry_date,
            'min_stock_alert': item.min_stock_alert,
            'notes': getattr(item, 'notes', '')
        })
    df = pd.DataFrame(data)
    output = BytesIO()
    df.to_excel(output, index=False)
    output.seek(0)
    return send_file(output, as_attachment=True, download_name='inventory_export.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

@app.route('/request_low_stock_item/<int:item_id>', methods=['POST'])
@login_required
def request_low_stock_item(item_id):
    item = Inventory.query.get_or_404(item_id)
    item_name = request.form.get('item_name')
    catalog_number = request.form.get('catalog_number')
    quantity = request.form.get('quantity', type=float)
    reason = request.form.get('reason')
    # Use item's category and vendor
    category_id = item.category_id
    vendor_id = item.vendor_id
    # Create a new item request
    new_request = NewItemRequest(
        item_name=item_name,
        catalog_number=catalog_number,
        category_id=category_id,
        vendor_id=vendor_id,
        quantity=quantity,
        reason=reason,
        requester_id=current_user.id,
        status='new',
        date_requested=datetime.utcnow()
    )
    db.session.add(new_request)
    db.session.commit()
    flash('Item request submitted successfully!', 'success')
    return redirect(url_for('low_stock'))

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)