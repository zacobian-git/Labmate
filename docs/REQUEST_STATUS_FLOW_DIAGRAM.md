# Request Status Flow Diagram

## Complete Request Lifecycle

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         REQUEST LIFECYCLE FLOW                               │
└─────────────────────────────────────────────────────────────────────────────┘

    ┌──────────┐
    │   NEW    │  ← Request submitted by staff/requester
    └────┬─────┘
         │
         │ Admin/Manager reviews
         │
    ┌────▼─────────────────┐
    │  APPROVED            │  Display: "Approved – Waiting for PO"
    │  (no PO yet)         │  Action: [Create PO] button visible
    └────┬─────────────────┘
         │
         │ Purchase Manager creates PO
         │
    ┌────▼─────────────────┐
    │  APPROVED            │  Display: "PO Draft Saved"
    │  (PO = draft)        │  Action: [Create PO] button HIDDEN
    │  po_status='draft'   │  Note: PO can be edited
    └────┬─────────────────┘
         │
         │ Purchase Manager submits/sends PO
         │
    ┌────▼─────────────────┐
    │  ORDERED             │  Display: "Ordered"
    │  (PO = sent)         │  Action: [Mark as Received] button visible
    │  po_status='submitted'│ Note: [Create PO] button REMOVED
    └────┬─────────────────┘
         │
         │ Staff marks as received
         │
    ┌────▼─────────────────┐
    │  RECEIVED            │  Display: "Received"
    │  date_received set   │  Action: [Add to Inventory] button visible
    └────┬─────────────────┘
         │
         │ Staff adds to inventory
         │
    ┌────▼─────────────────┐
    │  COMPLETED           │  Hidden from request list
    │  (removed from list) │  Item now in inventory
    └──────────────────────┘


                    Alternative Path: Denial
                    ─────────────────────────

    ┌──────────┐
    │   NEW    │
    └────┬─────┘
         │
         │ Admin/Manager denies
         │
    ┌────▼─────────────────┐
    │  DENIED              │  Display: "Denied"
    │                      │  Action: View only
    └──────────────────────┘
```

## Status Display Logic

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                      STATUS DISPLAY DECISION TREE                            │
└─────────────────────────────────────────────────────────────────────────────┘

Is status = 'approved'?
├─ YES → Does purchase_order_id exist?
│        ├─ NO  → Display: "Approved – Waiting for PO"
│        └─ YES → Is po_status = 'draft'?
│                 ├─ YES → Display: "PO Draft Saved"
│                 └─ NO  → Display: "Approved"
│
├─ Is status = 'ordered'?
│  └─ YES → Display: "Ordered"
│
├─ Is status = 'received'?
│  └─ YES → Display: "Received"
│
├─ Is status = 'denied'?
│  └─ YES → Display: "Denied"
│
└─ Is status = 'new'?
   └─ YES → Display: "New"
```

## Action Button Visibility Matrix

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        ACTION BUTTON VISIBILITY                              │
└─────────────────────────────────────────────────────────────────────────────┘

Status          │ View │ Edit │ Delete │ Create PO │ Mark Received │ Add to Inv
────────────────┼──────┼──────┼────────┼───────────┼───────────────┼───────────
NEW             │  ✓   │  ✓*  │   ✓*   │     -     │       -       │     -
APPROVED (no PO)│  ✓   │  -   │   ✓*   │     ✓**   │       -       │     -
APPROVED (draft)│  ✓   │  -   │   ✓*   │     -     │       -       │     -
ORDERED         │  ✓   │  -   │   -    │     -     │       ✓***    │     -
RECEIVED        │  ✓   │  -   │   -    │     -     │       -       │     ✓***
DENIED          │  ✓   │  -   │   -    │     -     │       -       │     -
COMPLETED       │  -   │  -   │   -    │     -     │       -       │     -

Legend:
  ✓   = Always visible
  ✓*  = Visible only to requester or admin
  ✓** = Visible only to admin/purchase_manager
  ✓***= Visible to admin/purchase_manager/staff
  -   = Not visible/not applicable
```

## User Role Permissions

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          ROLE CAPABILITIES                                   │
└─────────────────────────────────────────────────────────────────────────────┘

Role                │ Create │ Approve │ Create PO │ Mark Received │ Add to Inv
────────────────────┼────────┼─────────┼───────────┼───────────────┼───────────
Super Admin         │   ✓    │    ✓    │     ✓     │       ✓       │     ✓
Admin               │   ✓    │    ✓    │     ✓     │       ✓       │     ✓
Lab Manager         │   ✓    │    ✓    │     -     │       -       │     ✓
Purchase Manager    │   ✓    │    ✓    │     ✓     │       ✓       │     ✓
Staff               │   ✓    │    -    │     -     │       ✓       │     ✓
Viewer              │   -    │    -    │     -     │       -       │     -
```

## Integration Points

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                    SYSTEM INTEGRATION FLOW                                   │
└─────────────────────────────────────────────────────────────────────────────┘

Request Module                Purchase Order Module           Inventory Module
──────────────                ─────────────────────           ────────────────

[Create Request]
      │
      ├─→ Status: NEW
      │
[Approve Request]
      │
      ├─→ Status: APPROVED
      │
      └─→ [Create PO] ──────────→ [New PO Created]
                                         │
                                         ├─→ PO Status: DRAFT
                                         │   Request.po_status = 'draft'
                                         │
                                   [Submit/Send PO]
                                         │
                                         ├─→ PO Status: SENT
                                         │
                                         └─→ Callback to Request Module
                                                   │
                                                   ├─→ Status: ORDERED
                                                   │   po_status = 'submitted'
                                                   │
                                             [Mark as Received]
                                                   │
                                                   ├─→ Status: RECEIVED
                                                   │
                                             [Add to Inventory] ──→ [Create/Update Item]
                                                   │                       │
                                                   ├─→ Status: COMPLETED   │
                                                   │   (hidden from list)  │
                                                   │                       │
                                                   └───────────────────────┘
```

## Database Relationships

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       DATABASE SCHEMA RELATIONSHIPS                          │
└─────────────────────────────────────────────────────────────────────────────┘

NewItemRequest                    PurchaseOrder                  Inventory
──────────────                    ─────────────                  ─────────
id (PK)                          id (PK)                        id (PK)
item_name                        po_number                      item_name
status                           status                         quantity_in_stock
po_status ◄─────────┐           vendor_id                      vendor_id
purchase_order_id ───┼──────────► (FK to Vendor)               category_id
vendor_id            │           date                           location
category_id          │           total                          unit_price
quantity             │           items_json                     ...
unit_price           │           ...
requester_id         │
date_requested       │
date_received        │
...                  │
                     │
                     │           PurchaseOrderItem
                     │           ──────────────────
                     │           id (PK)
                     └──────────► po_id (FK)
                                 item_id (FK to Inventory)
                                 quantity
                                 unit_price
                                 ...
```

## Key Implementation Notes

1. **Status vs Display Status:**
   - `status` field stores the actual database state
   - `display_status` property computes the user-facing label

2. **PO Status Tracking:**
   - `po_status` field added to track PO draft/submitted state
   - Allows showing "PO Draft Saved" vs "Ordered"

3. **Automatic Status Updates:**
   - When PO is sent, linked requests automatically update to "ordered"
   - Implemented via `update_requests_on_po_submit()` helper function

4. **Request Removal:**
   - Completed requests filtered from main list
   - Status set to 'completed' after inventory addition
   - Maintains data integrity while cleaning up active view

5. **Action Button Logic:**
   - "Create PO" hidden once PO exists (even if draft)
   - "Mark as Received" only visible for ordered items
   - "Add to Inventory" only visible for received items
