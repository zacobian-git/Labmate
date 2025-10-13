# 🧪 Manual Testing Guide

Complete this checklist before deploying to production.

---

## 🚀 Quick Start Testing

### Step 1: Install Dependencies
```bash
pip install -r requirements.txt
```

### Step 2: Run Automated Tests
```bash
python test_app.py
```

### Step 3: Start the Application
```bash
python app.py
```

The app should start at: http://127.0.0.1:5000

---

## ✅ Manual Testing Checklist

### 1. Authentication & User Management

#### Login
- [ ] Navigate to http://127.0.0.1:5000
- [ ] Should redirect to login page
- [ ] Login with: `admin@example.com` / `admin123`
- [ ] Should redirect to dashboard
- [ ] Dashboard loads without errors

#### User Profile
- [ ] Click on profile (top right)
- [ ] View profile page
- [ ] Edit profile information
- [ ] Upload profile picture
- [ ] Save changes
- [ ] Verify changes saved

#### User Management (Admin)
- [ ] Go to Admin → Users
- [ ] View list of users
- [ ] Click "Add User"
- [ ] Create a test user:
  - Name: Test User
  - Email: test@example.com
  - Password: test123
  - Role: Staff
- [ ] Save user
- [ ] Edit the test user
- [ ] Logout
- [ ] Login as test user
- [ ] Verify staff permissions work
- [ ] Logout and login as admin again

#### Logout
- [ ] Click logout
- [ ] Should redirect to login page
- [ ] Try accessing dashboard without login
- [ ] Should redirect to login

---

### 2. Inventory Management

#### View Inventory
- [ ] Go to Inventory
- [ ] View inventory list
- [ ] Check if table displays correctly
- [ ] Try sorting by columns
- [ ] Try search functionality

#### Add Inventory Item
- [ ] Click "Add Item"
- [ ] Fill in all fields:
  - Item Name: Test Chemical
  - Catalog Number: TC-001
  - Category: Chemicals
  - Vendor: (select or create one)
  - Quantity: 10
  - Unit Price: 100
  - Min Stock Alert: 5
- [ ] Save item
- [ ] Verify item appears in list
- [ ] Check item details page

#### Edit Inventory Item
- [ ] Click edit on the test item
- [ ] Change quantity to 15
- [ ] Save changes
- [ ] Verify changes saved

#### Stock Movement
- [ ] Click on an item
- [ ] Click "Stock Movement"
- [ ] Add stock (increase quantity)
- [ ] Remove stock (decrease quantity)
- [ ] View movement history

#### Low Stock Alert
- [ ] Go to "Low Stock" page
- [ ] Should show items below minimum
- [ ] Create request from low stock item

---

### 3. Category Management

#### View Categories
- [ ] Go to Inventory → Categories
- [ ] View category list
- [ ] Check default categories exist

#### Add Category
- [ ] Click "Add Category"
- [ ] Name: Test Category
- [ ] Description: For testing
- [ ] Save category
- [ ] Verify category appears

#### Edit Category
- [ ] Click edit on test category
- [ ] Change description
- [ ] Save changes
- [ ] Verify changes saved

#### View Category Items
- [ ] Click on a category
- [ ] View items in that category
- [ ] Check filtering works

---

### 4. Vendor Management

#### View Vendors
- [ ] Go to Purchasing → Vendors
- [ ] View vendor list

#### Add Vendor
- [ ] Click "Add Vendor"
- [ ] Fill in details:
  - Name: Test Vendor
  - Contact Person: John Doe
  - Email: vendor@example.com
  - Phone: 123-456-7890
  - Address: 123 Test St
  - GST No: GST123456
- [ ] Save vendor
- [ ] Verify vendor appears

#### Edit Vendor
- [ ] Click edit on test vendor
- [ ] Change phone number
- [ ] Save changes
- [ ] Verify changes saved

#### View Vendor Items
- [ ] Click on a vendor
- [ ] View items from that vendor
- [ ] Check list displays correctly

---

### 5. Purchase Orders

#### View Purchase Orders
- [ ] Go to Purchasing → Purchase Orders
- [ ] View PO list

#### Create Purchase Order
- [ ] Click "Create PO"
- [ ] Select vendor
- [ ] Add items:
  - Search for item
  - Add quantity
  - Check price calculation
- [ ] Add multiple items
- [ ] Fill in:
  - Project (optional)
  - Company
  - Notes
- [ ] Check subtotal calculation
- [ ] Check tax calculation
- [ ] Check total calculation
- [ ] Save as draft
- [ ] Verify PO appears in list

#### Edit Purchase Order
- [ ] Click edit on draft PO
- [ ] Change quantity
- [ ] Add another item
- [ ] Save changes
- [ ] Verify changes saved

#### View Purchase Order
- [ ] Click on a PO
- [ ] View PO details
- [ ] Check all information displays
- [ ] Download PDF
- [ ] Check PDF formatting

#### Send Purchase Order
- [ ] Click "Send PO"
- [ ] Enter vendor email
- [ ] Send email (if email configured)
- [ ] Change status to "Sent"

---

### 6. Bills & Invoices

#### View Bills
- [ ] Go to Purchasing → Bills
- [ ] View bill list

#### Add Bill
- [ ] Click "Add Bill"
- [ ] Select purchase order
- [ ] Upload a test PDF/image
- [ ] Fill in:
  - Bill Number: BILL-001
  - Bill Date: Today
  - Amount: 1000
  - Payment Status: Pending
- [ ] Save bill
- [ ] Verify bill appears

#### Edit Bill
- [ ] Click edit on bill
- [ ] Change payment status to "Paid"
- [ ] Add payment date
- [ ] Save changes
- [ ] Verify changes saved

#### View Bill
- [ ] Click on a bill
- [ ] View bill details
- [ ] Download uploaded file
- [ ] Check file downloads correctly

---

### 7. Item Requests

#### View Requests
- [ ] Go to Item Requests
- [ ] View request list
- [ ] Check tabs: My Requests, Pending, All

#### Create Single Request
- [ ] Click "Create Request"
- [ ] Fill in item details:
  - Item Name: Test Request Item
  - Catalog Number: TR-001
  - Category: Chemicals
  - Vendor: Test Vendor
  - Quantity: 5
  - Reason: For testing
  - Urgency: Normal
- [ ] Save request
- [ ] Verify request appears

#### Create Batch Request
- [ ] Click "Create Batch Request"
- [ ] Add multiple items
- [ ] Save all requests
- [ ] Verify all appear

#### Approve Request (Admin)
- [ ] View pending requests
- [ ] Click on a request
- [ ] Click "Approve"
- [ ] Verify status changed

#### Deny Request (Admin)
- [ ] View pending requests
- [ ] Click on a request
- [ ] Click "Deny"
- [ ] Verify status changed

#### Create PO from Request
- [ ] View approved request
- [ ] Click "Create Purchase Order"
- [ ] Verify PO created
- [ ] Check request status changed to "Ordered"

---

### 8. Projects

#### View Projects
- [ ] Go to Admin → Projects (if available)
- [ ] View project list

#### Add Project
- [ ] Click "Add Project"
- [ ] Name: Test Project
- [ ] Description: For testing
- [ ] Save project
- [ ] Verify project appears

#### Link Items to Project
- [ ] Create inventory item
- [ ] Select test project
- [ ] Save item
- [ ] Verify project link works

---

### 9. Reports

#### Inventory Report
- [ ] Go to Reports → Inventory Report
- [ ] View report
- [ ] Check statistics display
- [ ] Check item list displays
- [ ] Export report (if available)

#### Financial Dashboard
- [ ] Go to Reports → Financial Dashboard
- [ ] View dashboard
- [ ] Check charts display
- [ ] Check statistics display
- [ ] Verify calculations

#### Usage Report
- [ ] Go to Reports → Usage Report
- [ ] View usage data
- [ ] Check movements display
- [ ] Filter by date (if available)

#### Expiry Report
- [ ] Go to Reports → Expiry Report
- [ ] View expiring items
- [ ] Check date calculations
- [ ] Verify alerts work

---

### 10. System Settings (Admin)

#### View Settings
- [ ] Go to Admin → System Settings
- [ ] View settings page

#### Update Organization Details
- [ ] Change organization name
- [ ] Upload logo (optional)
- [ ] Save changes
- [ ] Verify changes saved

#### Update Shipping Address
- [ ] Fill in shipping details
- [ ] Save changes
- [ ] Verify changes saved

#### Update Billing Address
- [ ] Fill in billing details
- [ ] Save changes
- [ ] Verify changes saved

#### Update Terms & Conditions
- [ ] Add payment terms
- [ ] Add delivery terms
- [ ] Save changes
- [ ] Verify changes saved

---

### 11. Search & Filter

#### Global Search
- [ ] Use search bar (if available)
- [ ] Search for inventory items
- [ ] Search for vendors
- [ ] Search for POs
- [ ] Verify results display

#### Inventory Search
- [ ] Go to Inventory
- [ ] Use search box
- [ ] Search by item name
- [ ] Search by catalog number
- [ ] Verify results

#### Filter by Category
- [ ] Filter inventory by category
- [ ] Verify filtering works
- [ ] Clear filter
- [ ] Verify all items show

---

### 12. File Operations

#### Upload Files
- [ ] Upload bill PDF
- [ ] Upload profile picture
- [ ] Upload organization logo
- [ ] Verify uploads work

#### Download Files
- [ ] Download bill PDF
- [ ] Download PO PDF
- [ ] Verify downloads work

#### Import Data
- [ ] Go to Inventory → Import
- [ ] Upload Excel file (if available)
- [ ] Verify import works

#### Export Data
- [ ] Go to Inventory → Export
- [ ] Export to Excel
- [ ] Verify export works

---

### 13. Error Handling

#### Test Error Pages
- [ ] Visit non-existent page: http://127.0.0.1:5000/nonexistent
- [ ] Should show 404 page
- [ ] Check 404 page formatting

#### Test Validation
- [ ] Try creating item without required fields
- [ ] Should show validation errors
- [ ] Try invalid email format
- [ ] Should show error message

#### Test File Upload Limits
- [ ] Try uploading very large file (>16MB)
- [ ] Should show error message

---

### 14. Security Testing

#### Access Control
- [ ] Logout
- [ ] Try accessing admin pages without login
- [ ] Should redirect to login
- [ ] Login as staff user
- [ ] Try accessing admin-only pages
- [ ] Should show access denied

#### CSRF Protection
- [ ] Check forms have CSRF tokens
- [ ] Verify forms work correctly

#### Password Security
- [ ] Try weak password (if validation exists)
- [ ] Verify password is hashed (not visible in database)

---

### 15. Performance Testing

#### Page Load Times
- [ ] Dashboard loads quickly (<2 seconds)
- [ ] Inventory list loads quickly
- [ ] Reports generate quickly
- [ ] Search responds quickly

#### Large Data Sets
- [ ] Add 50+ inventory items (or use import)
- [ ] Check if pagination works
- [ ] Check if search still fast
- [ ] Check if reports still work

---

### 16. Browser Compatibility

Test in different browsers:
- [ ] Chrome/Edge
- [ ] Firefox
- [ ] Safari (if on Mac)

Check:
- [ ] Layout displays correctly
- [ ] Forms work
- [ ] Buttons work
- [ ] No console errors

---

### 17. Mobile Responsiveness

Test on mobile device or resize browser:
- [ ] Login page responsive
- [ ] Dashboard responsive
- [ ] Tables responsive
- [ ] Forms usable on mobile
- [ ] Navigation works

---

### 18. Health Check

#### Test Health Endpoint
- [ ] Visit: http://127.0.0.1:5000/health
- [ ] Should return JSON:
```json
{
  "status": "healthy",
  "database": "connected",
  "timestamp": "..."
}
```

---

## 🐛 Bug Tracking

If you find any issues, document them here:

### Issue 1
- **Description**: 
- **Steps to Reproduce**: 
- **Expected**: 
- **Actual**: 
- **Severity**: Critical / High / Medium / Low

### Issue 2
- **Description**: 
- **Steps to Reproduce**: 
- **Expected**: 
- **Actual**: 
- **Severity**: Critical / High / Medium / Low

---

## ✅ Final Checklist

Before deploying to production:

- [ ] All automated tests pass
- [ ] All manual tests pass
- [ ] No critical bugs found
- [ ] Performance is acceptable
- [ ] Security checks pass
- [ ] Documentation is complete
- [ ] Admin password will be changed after deployment
- [ ] Backup plan is ready

---

## 📊 Test Results

**Date**: _______________  
**Tester**: _______________  
**Tests Passed**: _____ / _____  
**Critical Issues**: _____  
**Status**: ✅ Ready / ⚠️ Issues Found / ❌ Not Ready

---

## 🎯 Next Steps

If all tests pass:
1. ✅ Commit all changes
2. ✅ Push to Git repository
3. ✅ Follow DEPLOYMENT.md
4. ✅ Deploy to Render.com

If issues found:
1. ⚠️ Fix critical issues first
2. ⚠️ Re-run tests
3. ⚠️ Document fixes
4. ⚠️ Test again

---

**Good luck with testing! 🧪**
