# Request and Procurement Management Status Flow

## Overview

This document describes the enhanced status logic, UI behavior, and action flows for the request and procurement management interface in LABMATE.

## Status Logic

### Request Status Transitions

The system implements a sophisticated status tracking mechanism that reflects the complete lifecycle of an item request from submission to inventory addition.

#### Status States

1. **New** - Initial state when a request is submitted
2. **Approved** - Request has been approved by admin/manager
3. **Ordered** - Purchase Order has been submitted to vendor
4. **Received** - Items have been physically received
5. **Completed** - Items have been added to inventory (hidden from active list)
6. **Denied** - Request was rejected

#### Display Status Logic

The system shows contextual status messages based on the request state and associated Purchase Order (PO):

| Condition | Display Status |
|-----------|---------------|
| Status = 'approved' AND no PO created | **"Approved – Waiting for PO"** |
| Status = 'approved' AND PO exists with status 'draft' | **"PO Draft Saved"** |
| Status = 'ordered' | **"Ordered"** |
| Status = 'received' | **"Received"** |
| Status = 'denied' | **"Denied"** |
| Status = 'new' | **"New"** |

### Implementation Details

#### Database Schema

A new column `po_status` has been added to the `NewItemRequest` model:

```python
po_status = db.Column(db.String(20))  # 'draft' or 'submitted'
```

#### Status Property

The `display_status` property in the `NewItemRequest` model handles the display logic:

```python
@property
def display_status(self):
    """Return the display status based on status and PO state."""
    if self.status == 'approved' and not self.purchase_order_id:
        return 'Approved – Waiting for PO'
    elif self.status == 'approved' and self.purchase_order_id and self.po_status == 'draft':
        return 'PO Draft Saved'
    elif self.status == 'ordered':
        return 'Ordered'
    # ... other statuses
```

## UI Behavior

### Actions Column

The actions available for each request depend on its current status and the user's role:

#### Status: New
- **View** (all users)
- **Edit** (requester or admin)
- **Delete** (requester or admin)

#### Status: Approved (No PO)
- **View** (all users)
- **Create PO** (admin, purchase_manager)
- **Delete** (requester or admin)

#### Status: Approved (PO Draft Saved)
- **View** (all users)
- **Delete** (requester or admin)
- Note: "Create PO" button is hidden since PO already exists

#### Status: Ordered
- **View** (all users)
- **Mark as Received** (admin, purchase_manager, staff) - NEW ACTION

#### Status: Received
- **View** (all users)
- **Add to Inventory** (admin, purchase_manager, staff)

#### Status: Denied
- **View** (all users)

### Action Visibility Rules

```python
# Create PO - only shown when approved and no PO exists
{% if req.status == 'approved' and not req.purchase_order_id and current_user.role in ['admin', 'purchase_manager'] %}

# Mark as Received - only shown when ordered
{% if req.status == 'ordered' and current_user.role in ['admin', 'purchase_manager', 'staff'] %}

# Add to Inventory - only shown when received
{% if req.status == 'received' and current_user.role in ['admin', 'purchase_manager', 'staff'] %}
```

## Action Flows

### 1. Create Purchase Order Flow

**Trigger:** User clicks "Create PO" on an approved request

**Process:**
1. System creates a new PO with status 'draft'
2. Links the PO to the request (`purchase_order_id`)
3. Sets `po_status` to 'draft'
4. Request status remains 'approved'
5. Display status changes to "PO Draft Saved"
6. "Create PO" button is removed from UI

**Code Location:** `app/routes/requests.py::create_po_from_request()`

### 2. Submit Purchase Order Flow

**Trigger:** User clicks "Send PO" in the purchase order interface

**Process:**
1. PO status changes from 'draft' to 'sent'
2. System finds all requests linked to this PO
3. Updates request status from 'approved' to 'ordered'
4. Updates `po_status` to 'submitted'
5. Display status changes to "Ordered"
6. Email notification sent to admins

**Code Location:** 
- `app/routes/purchasing.py::send_purchase_order()`
- `app/routes/requests.py::update_requests_on_po_submit()`

### 3. Mark as Received Flow

**Trigger:** User clicks "Mark as Received" icon on an ordered request

**Process:**
1. Opens confirmation (via form submission)
2. Updates request status from 'ordered' to 'received'
3. Sets `date_received` to current timestamp
4. Redirects to "Add to Inventory" form
5. Display status changes to "Received"

**Code Location:** `app/routes/requests.py::mark_request_received()`

**UI Implementation:**
```html
<form method="POST" action="{{ url_for('requests.mark_request_received', request_id=req.id) }}">
  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
  <button type="submit" class="act-btn" style="background:#e8f5e9; color:#1b5e20;" 
          title="Mark as Received">
    <i class="fas fa-check-circle"></i>
  </button>
</form>
```

### 4. Add to Inventory Flow

**Trigger:** User clicks "Add to Inventory" or is redirected after marking as received

**Process:**
1. Opens pre-filled inventory form with request data:
   - Item name
   - Catalog number
   - Category
   - Vendor
   - Quantity
   - Unit price
   - Company
2. User can add additional details:
   - Storage location
   - Batch number
   - Expiry date
   - Condition notes
   - Min stock alert level
3. On submission:
   - If item exists: Updates quantity
   - If new item: Creates inventory record
   - Updates request status to 'completed'
   - Removes request from active list
   - Redirects to request list

**Code Location:** `app/routes/requests.py::add_to_inventory_prompt()`

**Form Pre-fill:**
```python
if request.method == 'GET':
    form.item_name.data         = item_request.item_name
    form.catalog_number.data    = item_request.catalog_number or ''
    form.category_id.data       = item_request.category_id
    form.vendor_id.data         = item_request.vendor_id
    form.quantity_in_stock.data = item_request.quantity
    form.unit_price.data        = item_request.unit_price
    form.company.data           = item_request.company or ''
```

## Request List Filtering

Completed requests are automatically filtered out from the main request list view:

```python
# Only show active requests (not completed)
all_requests = NewItemRequest.for_org(_oid()).filter(
    NewItemRequest.status != 'completed'
).order_by(NewItemRequest.date_requested.desc()).all()
```

## Database Migration

A migration has been created to add the `po_status` column:

**Migration File:** `migrations/versions/c69bfceddceb_add_po_status_to_new_item_request.py`

**To apply:**
```bash
flask db upgrade
```

**To rollback:**
```bash
flask db downgrade
```

## Permission Requirements

| Action | Required Permission | Roles |
|--------|-------------------|-------|
| View Requests | REQUEST_VIEW or owner | All |
| Create Request | REQUEST_CREATE | admin, staff |
| Approve/Deny | REQUEST_APPROVE | admin, lab_manager, purchase_manager |
| Create PO | PO_CREATE | admin, purchase_manager |
| Mark as Received | INVENTORY_CREATE | admin, purchase_manager, staff |
| Add to Inventory | INVENTORY_CREATE | admin, purchase_manager, staff |

## Testing Checklist

- [ ] Create a new request and verify status shows "New"
- [ ] Approve request and verify status shows "Approved – Waiting for PO"
- [ ] Create PO from request and verify status shows "PO Draft Saved"
- [ ] Verify "Create PO" button is hidden after PO is created
- [ ] Submit PO and verify request status changes to "Ordered"
- [ ] Verify "Mark as Received" button appears for ordered requests
- [ ] Click "Mark as Received" and verify redirect to inventory form
- [ ] Verify form is pre-filled with request data
- [ ] Add to inventory and verify request is removed from list
- [ ] Verify completed requests don't appear in main list

## Future Enhancements

1. **Partial Receipts:** Allow marking partial quantities as received
2. **Batch Processing:** Mark multiple ordered requests as received at once
3. **Receiving Notes:** Add notes field when marking as received
4. **Quality Check:** Add quality inspection step before adding to inventory
5. **Barcode Scanning:** Integrate barcode scanning during receiving process
6. **Email Notifications:** Notify requesters when items are received
7. **Receiving History:** Track who received items and when
8. **Discrepancy Reporting:** Report quantity or quality discrepancies

## Related Files

- **Models:** `app/models/__init__.py` (NewItemRequest class)
- **Routes:** `app/routes/requests.py`, `app/routes/purchasing.py`
- **Templates:** 
  - `app/templates/item_requests/view_requests.html`
  - `app/templates/item_requests/view_request_details.html`
  - `app/templates/item_requests/add_to_inventory.html`
- **Migration:** `migrations/versions/c69bfceddceb_add_po_status_to_new_item_request.py`
