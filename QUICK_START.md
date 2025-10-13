# Quick Start Guide

## For First-Time Setup

### 1. Access Your Application
Visit your Render URL: `https://your-app-name.onrender.com`

### 2. First Login
```
Email: admin@example.com
Password: admin123
```

### 3. IMMEDIATELY Change Password
1. Click on your profile (top right)
2. Go to "Profile"
3. Update your email and password
4. Save changes

### 4. Configure System Settings
1. Go to "Admin" → "System Settings"
2. Fill in:
   - Organization Name
   - Upload Logo (optional)
   - Shipping Address
   - Billing Address
   - Terms & Conditions

### 5. Add Initial Data

#### Add Categories
1. Go to "Inventory" → "Categories"
2. Click "Add Category"
3. Add: Chemicals, Glassware, Instruments, Consumables, Safety

#### Add Vendors
1. Go to "Purchasing" → "Vendors"
2. Click "Add Vendor"
3. Fill in vendor details including GST number

#### Add Projects (Optional)
1. Go to "Admin" → "Projects"
2. Add your research projects or departments

## Common Tasks

### Add Inventory Item
1. Go to "Inventory"
2. Click "Add Item"
3. Fill in details:
   - Item name
   - Catalog number
   - Category
   - Vendor
   - Quantity
   - Unit price
   - Minimum stock alert level
4. Click "Save"

### Create Purchase Order
1. Go to "Purchasing" → "Purchase Orders"
2. Click "Create PO"
3. Select vendor
4. Add items
5. Review and save
6. Send to vendor via email

### Upload Bill/Invoice
1. Go to "Purchasing" → "Bills"
2. Click "Add Bill"
3. Select purchase order
4. Upload PDF/image
5. Enter bill details
6. Save

### Create Item Request
1. Go to "Item Requests"
2. Click "Create Request"
3. Fill in item details
4. Submit for approval
5. Admin will approve/deny

### Generate Reports
1. Go to "Reports"
2. Choose report type:
   - Inventory Report
   - Financial Dashboard
   - Usage Report
   - Expiry Report
3. View or export

### Manage Users
1. Go to "Admin" → "Users"
2. Click "Add User"
3. Set role:
   - **Admin**: Full access
   - **Staff**: Can manage inventory and create requests
   - **Purchase Manager**: Can manage POs and bills
   - **Viewer**: Read-only access

## User Roles Explained

### Admin
- Full system access
- User management
- System settings
- All inventory and purchasing functions

### Staff
- Add/edit inventory
- Create item requests
- View reports
- Cannot manage users or system settings

### Purchase Manager
- Create and manage purchase orders
- Upload and manage bills
- Manage vendors
- View financial reports

### Viewer
- View-only access
- Can see inventory, POs, and reports
- Cannot make changes

## Tips & Tricks

### Low Stock Alerts
- Set minimum stock levels for each item
- Check "Low Stock" page regularly
- Create requests directly from low stock page

### Bulk Operations
- Use import feature for adding multiple items
- Export data for backup or analysis
- Use batch request creation for multiple items

### Search & Filter
- Use search bar to quickly find items
- Filter by category, vendor, or status
- Sort by any column

### Email Notifications
- Configure email settings in System Settings
- Get notified on request approvals
- Send POs directly to vendors

## Keyboard Shortcuts

- `Ctrl + /` - Focus search bar
- `Esc` - Close modals
- `Enter` - Submit forms

## Mobile Access

The application is responsive and works on mobile devices:
- Access via mobile browser
- All features available
- Optimized for touch

## Getting Help

### In-App Help
- Hover over (?) icons for tooltips
- Check field descriptions
- Review validation messages

### Documentation
- [DEPLOYMENT.md](DEPLOYMENT.md) - Deployment guide
- [SECURITY.md](SECURITY.md) - Security information
- [README.md](README.md) - Full documentation

### Support
Contact your system administrator for:
- Technical issues
- Feature requests
- Training
- Access problems

## Best Practices

### Inventory Management
1. Update stock levels regularly
2. Set realistic minimum stock alerts
3. Record all movements
4. Check expiry dates monthly

### Purchase Orders
1. Always link to vendor
2. Include all item details
3. Review before sending
4. Track status updates

### Bills & Invoices
1. Upload immediately upon receipt
2. Link to correct PO
3. Verify amounts
4. Update payment status

### Data Entry
1. Use consistent naming
2. Fill in all required fields
3. Double-check numbers
4. Add notes for clarity

## Troubleshooting

### Can't Login
- Check email and password
- Use "Forgot Password" if available
- Contact admin for password reset

### File Upload Fails
- Check file size (max 16MB)
- Use supported formats (PDF, images)
- Check internet connection
- Try different browser

### Page Not Loading
- Refresh the page
- Clear browser cache
- Check internet connection
- Try different browser

### Data Not Saving
- Check all required fields
- Look for validation errors
- Check internet connection
- Try again

## Quick Reference

### URLs
- Home: `/`
- Inventory: `/inventory`
- Purchase Orders: `/purchase-orders`
- Bills: `/bills`
- Reports: `/reports/financial`
- Users: `/users`
- Settings: `/system_settings`

### File Formats
- **Bills**: PDF, PNG, JPG, JPEG
- **Import**: XLSX, XLS, CSV
- **Logo**: PNG, JPG, JPEG, GIF

### Limits
- File size: 16MB max
- Session timeout: 24 hours
- Password: Min 8 characters

## Next Steps

After initial setup:
1. ✅ Train your team
2. ✅ Import existing inventory
3. ✅ Add all vendors
4. ✅ Set up projects
5. ✅ Configure email
6. ✅ Test all features
7. ✅ Create backup admin user
8. ✅ Document your processes

## Updates

Check for updates regularly:
- New features
- Bug fixes
- Security patches

Your admin will handle updates.

---

**Need Help?** Contact your system administrator.

**Version**: 1.0  
**Last Updated**: [Date]
