# LABMATE - Laboratory Inventory Management System

LABMATE is a comprehensive laboratory inventory management system designed to streamline the management of laboratory supplies, purchase orders, vendors, billing, and reporting. Built with Flask, SQLAlchemy, and modern web technologies, it is suitable for research labs, academic institutions, and organizations seeking efficient inventory and procurement workflows.

## ✨ Features

- **User Authentication & Roles**: Secure login system with roles (Admin, Staff, Purchase Manager, Viewer)
- **Multi-Tenant Architecture**: Support for multiple organizations with data isolation
- **Inventory Management**: Add, edit, view, and delete inventory items. Track stock levels, expiry dates, and low stock alerts
- **Category & Vendor Management**: Organize items by categories and manage vendor details, including GST and contact information
- **Purchase Orders**: Create, edit, and manage purchase orders. Generate PDF POs, send them via email, and track their status
- **Billing**: Upload and manage bills/invoices, link them to POs and vendors, and track payment status
- **Project Tracking**: Associate inventory and POs with projects or departments
- **Reporting & Analytics**: Financial dashboard, monthly expenses, vendor-wise expenses, and inventory usage reports
- **Notifications**: Real-time notifications for approvals, status changes, and alerts
- **File Uploads**: Securely upload and download bill scans and organization logos
- **Customizable Settings**: Organization, shipping, billing, and terms & conditions management
- **Security**: CSRF protection, rate limiting, secure sessions, and security headers

## 🚀 Quick Start

### Local Development

1. **Clone and setup**
   ```bash
   git clone <repo-url>
   cd labmate
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. **Configure environment**
   ```bash
   cp .env.example .env
   # Edit .env and set SECRET_KEY
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

3. **Initialize database**
   ```bash
   flask db upgrade
   python app.py
   ```

4. **Access application**
   - URL: http://localhost:5000
   - Default login: `admin@example.com` / `ChangeMe123!`
   - **⚠️ Change password immediately!**

### Production Deployment (Render.com)

**Quick Deploy (15 minutes):**

See **[RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md)** for step-by-step guide.

**Before deploying:**
```bash
# Run production readiness check
python check_production_ready.py
```

**Key steps:**
1. Create PostgreSQL database on Render
2. Create Web Service and connect Git repo
3. Set environment variables (SECRET_KEY, DATABASE_URL, etc.)
4. Deploy and change default admin password

**Detailed guides:**
- 📋 [Production Deployment Checklist](docs/PRODUCTION_DEPLOYMENT_CHECKLIST.md)
- 📖 [Full Deployment Guide](docs/DEPLOYMENT.md)

## 🛠️ Technology Stack

- **Backend**: Python 3.11+, Flask 3.0, SQLAlchemy 2.0
- **Frontend**: Jinja2, Bootstrap 5, JavaScript
- **Database**: PostgreSQL (production), SQLite (development)
- **Security**: Flask-WTF (CSRF), Flask-Limiter (rate limiting), Flask-Login
- **PDF Generation**: ReportLab
- **Email**: Flask-Mail
- **Server**: Gunicorn (production)

## 📁 Project Structure

```
labmate/
├── app/
│   ├── __init__.py          # Application factory
│   ├── config.py            # Configuration
│   ├── decorators.py        # Access control decorators
│   ├── extensions.py        # Flask extensions
│   ├── forms.py             # WTForms definitions
│   ├── models/              # Database models
│   ├── routes/              # Route blueprints
│   │   ├── auth.py          # Authentication
│   │   ├── main.py          # Dashboard
│   │   ├── inventory.py     # Inventory management
│   │   ├── purchasing.py    # Purchase orders & vendors
│   │   ├── requests.py      # Item requests
│   │   ├── admin.py         # User & system management
│   │   └── superadmin.py    # Multi-tenant management
│   ├── services/            # Business logic
│   │   ├── mailer.py        # Email notifications
│   │   └── pdf.py           # PDF generation
│   ├── templates/           # Jinja2 templates
│   ├── static/              # CSS, JS, images
│   └── utils/               # Helper functions
├── migrations/              # Database migrations
├── docs/                    # Documentation
├── app.py                   # Application entry point
├── requirements.txt         # Python dependencies
├── render.yaml              # Render.com configuration
├── build.sh                 # Build script
├── Procfile                 # Process configuration
└── check_production_ready.py # Deployment validator
```

## 🔒 Security Features

- **Authentication**: Secure password hashing with Werkzeug
- **CSRF Protection**: Flask-WTF tokens on all forms
- **Rate Limiting**: 10 attempts/minute on login
- **Session Security**: HTTPOnly, Secure, SameSite cookies
- **Security Headers**: X-Frame-Options, X-Content-Type-Options, etc.
- **Input Validation**: WTForms validators on all inputs
- **File Upload Security**: Extension whitelist, secure filenames
- **Multi-Tenant Isolation**: Org-scoped queries prevent data leakage
- **Open Redirect Protection**: Validated next parameter on login

## 📊 Default Admin Credentials

**⚠️ CRITICAL: Change immediately after first login!**

- **Email**: `admin@example.com`
- **Password**: `ChangeMe123!`

## 🔧 Configuration

### Environment Variables

**Required:**
- `SECRET_KEY` - Cryptographically secure random key (64+ chars)
- `DATABASE_URL` - Database connection string
- `FLASK_ENV` - `development` or `production`

**Optional:**
- `SESSION_COOKIE_SECURE` - `true` for HTTPS (auto in production)
- `MAX_CONTENT_LENGTH` - Max upload size (default: 16MB)
- `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD` - Email config

### Database Configuration

**Development (SQLite):**
```
DATABASE_URL=sqlite:///instance/lab_inventory.db
```

**Production (PostgreSQL):**
```
DATABASE_URL=postgresql://user:password@host:5432/dbname
```

## 📚 Documentation

- [Quick Deployment Guide](RENDER_DEPLOYMENT.md)
- [Production Checklist](docs/PRODUCTION_DEPLOYMENT_CHECKLIST.md)
- [Full Deployment Guide](docs/DEPLOYMENT.md)
- [Security Guide](docs/SECURITY.md)
- [Testing Guide](docs/MANUAL_TESTING_GUIDE.md)
- [Quick Start Guide](docs/QUICK_START.md)

## 🧪 Testing

```bash
# Run production readiness check
python check_production_ready.py

# Manual testing
# See docs/MANUAL_TESTING_GUIDE.md
```

## 🚨 Troubleshooting

### Build Fails
- Check `requirements.txt` has all dependencies
- Verify Python version in `runtime.txt`
- Check logs in Render dashboard

### Database Connection Errors
- Verify `DATABASE_URL` is correct
- Ensure database is in same region as web service
- Check database is running

### Application Won't Start
- Verify all environment variables are set
- Check `app.py` exports `app` variable
- Review logs for Python tracebacks

### Files Not Persisting
- Render free tier has ephemeral storage
- Upgrade to paid plan or use external storage (S3, Cloudinary)

## 📈 Performance & Scaling

### Free Tier Limitations
- Sleeps after 15 minutes of inactivity
- 512 MB RAM
- Ephemeral storage
- Shared CPU

### Recommended for Production
- **Starter Plan**: $7/month (web + database)
  - No sleeping
  - Better performance
  - Persistent disk available

### Scaling Considerations
- Upgrade database for more storage/connections
- Add Redis for caching and sessions
- Use CDN for static files
- External storage for uploads (S3, Cloudinary)

## 🤝 Contributing

This is an internal project. For feature requests or bug reports, contact your system administrator.

## 📄 License

This project is for educational and internal use. Review licensing before commercial deployment.

## 🆘 Support

- **Documentation**: See `docs/` folder
- **Render Support**: https://render.com/docs
- **Community**: https://community.render.com
- **Application Logs**: Render Dashboard → Your Service → Logs

## ✅ Production Checklist

Before going live:
- [ ] Run `python check_production_ready.py`
- [ ] Change default admin password
- [ ] Set strong `SECRET_KEY`
- [ ] Configure `DATABASE_URL`
- [ ] Set `FLASK_ENV=production`
- [ ] Enable `SESSION_COOKIE_SECURE=true`
- [ ] Configure email settings (optional)
- [ ] Test all core features
- [ ] Set up monitoring
- [ ] Plan backup strategy

---

**Version**: 1.0  
**Last Updated**: April 11, 2026  
**Deployment Target**: Render.com
