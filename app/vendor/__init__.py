"""Self-service vendor portal and the lab-facing vendor marketplace."""
from app.vendor.admin import vendor_admin_bp
from app.vendor.routes import vendor_bp

__all__ = ['vendor_bp', 'vendor_admin_bp']
