# NLIMS-WEB: Laboratory Inventory Management System

NLIMS-WEB is a comprehensive Laboratory Inventory Management System designed to streamline the management of laboratory supplies, purchase orders, vendors, billing, and reporting. Built with Flask, SQLAlchemy, and modern web technologies, it is suitable for research labs, academic institutions, and organizations seeking efficient inventory and procurement workflows.

## Features

- **User Authentication & Roles**: Secure login system with roles (Admin, Staff, Purchase Manager, Viewer).
- **Inventory Management**: Add, edit, view, and delete inventory items. Track stock levels, expiry dates, and low stock alerts.
- **Category & Vendor Management**: Organize items by categories and manage vendor details, including GST and contact information.
- **Purchase Orders**: Create, edit, and manage purchase orders. Generate PDF POs, send them via email, and track their status (draft, sent, received, cancelled).
- **Billing**: Upload and manage bills/invoices, link them to POs and vendors, and track payment status.
- **Project Tracking**: Associate inventory and POs with projects or departments.
- **Reporting & Analytics**: Financial dashboard, monthly expenses, vendor-wise expenses, and inventory usage reports.
- **Notifications**: Email notifications for approvals, status changes, and PO dispatch.
- **File Uploads**: Securely upload and download bill scans and organization logos.
- **Customizable Settings**: Organization, shipping, billing, and terms & conditions management.

## Technology Stack

- **Backend**: Python, Flask, SQLAlchemy, Flask-Migrate
- **Frontend**: Jinja2 templates, HTML, CSS, JavaScript
- **Database**: SQLite (default, can be changed to PostgreSQL/MySQL)
- **PDF Generation**: ReportLab (for PO PDFs)
- **Email**: Flask-Mail

## Setup Instructions

### Prerequisites
- Python 3.8+
- pip (Python package manager)

### Installation
1. **Clone the repository**
   ```sh
   git clone <repo-url>
   cd NLIMS-WEB
   ```
2. **Create a virtual environment (recommended)**
   ```sh
   python -m venv venv
   venv\Scripts\activate  # On Windows
   # or
   source venv/bin/activate  # On Linux/Mac
   ```
3. **Install dependencies**
   ```sh
   pip install -r requirements.txt
   ```
4. **Set environment variables (optional)**
   - `SECRET_KEY`: Flask secret key
   - `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD`, etc. for email notifications

5. **Initialize the database**
   - The app will auto-create tables and a default admin user (`admin@example.com` / `admin123`) on first run.
   - To manually initialize:
     ```sh
     flask db upgrade
     ```

6. **Run the application**
   ```sh
   python app.py
   ```
   The app will be available at `http://127.0.0.1:5000/`

## Usage
- **Login** with the default admin account or create new users.
- **Add categories, vendors, and inventory items** via the web interface.
- **Create purchase orders** and send them to vendors.
- **Upload bills/invoices** and track payments.
- **View reports** for financial and inventory analytics.

## File Structure
- `app.py` — Main Flask application and routes
- `models/` — Database models
- `routes/` — Modular route files (e.g., bills, reports)
- `templates/` — Jinja2 HTML templates
- `static/` — CSS, JS, images
- `uploads/` — Uploaded files (bills, logos)
- `requirements.txt` — Python dependencies

## Customization
- **Organization Details**: Update via the System Settings page in the admin panel.
- **Email Settings**: Configure in `app.py` or via environment variables.
- **Database**: Change the URI in `app.py` for production use.

## Security Notes
- Change the default admin password after first login.
- Use HTTPS and a strong `SECRET_KEY` in production.
- Restrict file upload types and sizes as needed.

## License
This project is for educational and internal use. For commercial or public deployment, review and update licensing as appropriate.

## Credits
Developed by your lab IT/admin team. Uses open-source libraries including Flask, SQLAlchemy, ReportLab, and others.

---
For issues or feature requests, please contact your system administrator or IT support.
