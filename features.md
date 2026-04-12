# 🧪 LABMATE — Feature Guide

> **LABMATE** is a modern, cloud-based Laboratory Management System (LMS) built for research labs, quality-control teams, and educational institutions. Everything your lab needs — in one place, accessible from anywhere.

---

## 📦 1. Smart Inventory Management

Take complete control of every item in your lab — from chemicals and glassware to instruments and consumables.

- **Live Inventory Dashboard** — See all your stock at a glance with search, filters, and sorting. Know exactly what you have, where it is, and how much is left.
- **Detailed Item Profiles** — Each item stores its name, category, quantity, unit, storage location, supplier, cost, batch number, expiry date, MSDS/safety info, and barcode.
- **Category System** — Organise items into custom categories (e.g. Chemicals, Glassware, Instruments, Safety). Drill into a category to view all its items instantly.
- **Stock Movement Tracking** — Every addition or withdrawal is logged with the date, user, and reason — giving you a full audit trail of your stock history.
- **Low Stock Alerts** — Items falling below their reorder threshold are flagged automatically so you never run out of critical supplies.
- **Expiry Tracking** — Get early warnings for items that are about to expire so you can use or replace them before they go to waste.
- **Bulk Excel Import** — Upload your existing inventory from a `.xlsx` spreadsheet in seconds. No manual data entry.
- **Export to Excel** — Download your full inventory list as a formatted spreadsheet for reports, audits, or backups.
- **Barcode / QR Support** — Each item has a scannable identifier for fast lookups and physical tracking.
- **Chemical Safety (MSDS)** — Attach Material Safety Data Sheets to chemical items for instant access by lab staff.

---

## 🛒 2. Purchase Order Management

Streamline your procurement workflow from raising a request to receiving goods — with full traceability.

- **Create Purchase Orders** — Select items, quantities, and a vendor to generate a structured PO with automatic totals.
- **Multi-item POs** — Add multiple line items to a single order with per-item pricing and quantity.
- **Vendor Management** — Maintain a directory of approved suppliers with their contact details, address, and item catalogue.
- **PO Approval Workflow** — Purchase orders move through a clear status pipeline: Draft → Submitted → Approved → Received.
- **Receive Goods** — Mark items as received when the delivery arrives. Stock levels update automatically.
- **PDF Export** — Generate a professional, printable PDF copy of any purchase order with one click.
- **Purchase History** — Browse a complete log of every order — filter by vendor, status, date range, or value.
- **Bill Management** — Record bills linked to purchase orders, attach PDF invoices, and track payment status (Pending, Paid, Overdue).
- **Vendor Performance Tracking** — View which vendors you order from most frequently and what items they supply.

---

## 📋 3. Item Request System

Empower lab staff to request what they need — and give managers complete visibility and control over approvals.

- **Digital Requisitions** — Staff submit requests for items digitally, eliminating paper-based forms and email chains.
- **Batch Requests** — Request multiple items in a single submission to keep things efficient.
- **Real-time Status** — Track the status of every request: Pending → Approved / Denied → Fulfilled.
- **Manager Approvals** — Lab Managers and Admins review and approve or deny requests with optional comments.
- **Convert to Purchase Order** — Approved requests for out-of-stock items can be instantly converted into a purchase order — no duplication of effort.
- **Add to Inventory on Fulfillment** — When a request is fulfilled, the item can be added directly to inventory from within the workflow.
- **Request History** — Every request is permanently logged with who submitted it, when, and what decision was made.

---

## 🔬 4. Equipment Booking

Manage shared lab instruments fairly and efficiently.

- **Equipment Registry** — Maintain a list of all bookable lab equipment with descriptions and availability status.
- **Book Time Slots** — Reserve a piece of equipment for a specific date and time. Avoid double-booking instantly.
- **Booking Dashboard** — See all upcoming bookings for all equipment in one place.
- **Usage Records** — Track who used which equipment and when for accountability and maintenance scheduling.

---

## 📊 5. Financial Dashboard & Reports

Turn your lab spending data into clear, actionable insights.

- **Financial Overview** — See total spending this month, this year, and all-time. Compare periods side by side.
- **Spending by Category** — Visual charts break down your expenditure by item category (Chemicals, Instruments, etc.).
- **Spending by Vendor** — Identify which suppliers account for the largest portion of your budget.
- **Monthly Trends** — Interactive line charts show how your purchasing volume changes over time.
- **Inventory Valuation Report** — Know the current monetary value of your entire stock at a glance.
- **Usage Report** — See which items are consumed most frequently to optimise reorder cycles.
- **Expiry Report** — A dedicated view of all items expiring within a configurable time window.
- **Low Stock Report** — A focused list of items below their reorder thresholds to support procurement decisions.

---

## 🛡️ 6. Role-Based Access Control (RBAC)

LABMATE is built for real organisations — where different people need different levels of access.

| Role | What they can do |
|---|---|
| **Admin** | Full access to everything, including user management and system settings |
| **Lab Manager** | Full operational access — inventory, orders, approvals, reports, audit logs |
| **Purchase Manager** | Focus on procurement — purchase orders, vendors, and billing |
| **Staff** | Create requests, add items, view inventory and orders |
| **Viewer** | Read-only access to inventory and purchase orders |

- **Dynamic Permission Matrix** *(Admin only)* — A visual grid lets admins toggle individual permissions per role in real time. Changes take effect instantly — no restart needed.
- **Granular Permissions** — 44 atomic permissions across 11 categories (inventory, purchasing, billing, reports, users, and more) can be assigned or revoked individually per role.
- **Reset to Defaults** — Any role's permissions can be reset to factory defaults with one click.

---

## ⚙️ 7. Admin & System Tools

Everything an administrator needs to keep the platform running smoothly.

- **User Management** — Create, edit, deactivate, and delete user accounts. Assign roles. View all users in your organisation.
- **GxP-Compliant Audit Log** — Every sensitive action (login, data change, approval, deletion) is permanently recorded with the timestamp, user, and IP address — ready for compliance audits.
- **System Settings** — Customise your organisation's name, logo, currency symbol, low-stock thresholds, and notification preferences.
- **Real-time Notifications** — A notification bell in the navigation bar alerts users to low stock, expiring items, pending approvals, and new requests — without refreshing the page.
- **Multi-Tenant Architecture** — LABMATE supports multiple independent organisations on a single deployment. Each organisation's data is completely isolated.

---

## 🔐 8. Security & Reliability

Your data is protected by enterprise-grade security built into every layer.

- **Encrypted Sessions** — All user sessions are signed with a secret key and protected against tampering, fixation, and hijacking.
- **CSRF Protection** — Every form and AJAX request is protected by a unique token to prevent cross-site request forgery.
- **Rate Limiting** — The login page and API endpoints are rate-limited to block brute-force attacks.
- **Comprehensive Security Headers** — Every response includes Content Security Policy, X-Frame-Options (DENY), X-Content-Type-Options, HSTS, and more.
- **Audit Trail** — Full GxP-compliant logging of all user actions with IP tracking.
- **Secure File Uploads** — File type validation on all uploads (PDF, Excel, images). Size capped at 16 MB.
- **Graceful Error Pages** — Users see friendly, branded error pages (404, 403, 500, etc.) — never a raw stack trace.

---

## ☁️ 9. Cloud-Ready & Easy to Deploy

- **PostgreSQL + SQLite support** — Use SQLite for local development and switch to PostgreSQL in production with a single environment variable.
- **Render / Heroku / VPS ready** — Deploy with Gunicorn in minutes.
- **Environment-based configuration** — Switch between development, testing, and production modes via `.env` — no code changes required.
- **Auto-database migration** — Schema changes are managed with Flask-Migrate (Alembic). Zero manual SQL.
- **Excel import on first setup** — Seed your inventory immediately from an existing spreadsheet.

---

## 🎨 10. Modern, Intuitive Interface

- **Dark glassmorphism design** — Rich gradients, vibrant accents, and glassmorphism cards deliver a premium visual experience.
- **Fully responsive** — Works beautifully on desktop, tablet, and mobile browsers.
- **Animated page transitions** — Smooth micro-animations and a page-load progress bar make navigation feel fast and fluid.
- **Icon-enhanced flash messages** — Colour-coded success, warning, and error banners with auto-dismiss after 5 seconds.
- **Searchable dropdowns** — Select2-powered dropdowns with live search make long lists easy to navigate.
- **Interactive charts** — Chart.js-powered bar, line, and pie charts on the financial dashboard.

---

## 👥 Who Is LABMATE For?

| Audience | How LABMATE helps |
|---|---|
| **University & Research Labs** | Track reagents, instruments, and consumables across multiple projects and users |
| **Quality Control Labs** | Maintain audit trails and expiry compliance required for ISO / GxP standards |
| **Hospital & Clinical Labs** | Manage critical supplies and equipment bookings with role-based access |
| **Industrial R&D** | Connect procurement, inventory, and finance in one unified system |
| **Teaching Institutions** | Let students raise requests while staff manage approvals and stock |

---

*LABMATE is actively developed and continuously improved. Features are added regularly based on real lab user feedback.*
