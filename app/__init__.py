"""
LABMATE – Lab Inventory Management System (multi-tenant)
Application factory.
"""
import logging
import os
from logging.handlers import RotatingFileHandler

from flask import Flask, g, render_template, request
from flask_login import current_user
from markupsafe import Markup

from app.config import config
from app.extensions import csrf, db, limiter, login_manager, mail, migrate


def create_app(config_name: str | None = None) -> Flask:
    if config_name is None:
        config_name = os.environ.get('FLASK_ENV', 'development')

    app = Flask(__name__, static_folder='static', template_folder='templates')
    app.config.from_object(config[config_name])

    # ── Extensions ────────────────────────────────────────────────────────────
    db.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)
    limiter.init_app(app)
    mail.init_app(app)

    # Initialize Audit Hooks
    with app.app_context():
        from app.services.audit import init_audit_hooks
        init_audit_hooks()

    # ── User loader ───────────────────────────────────────────────────────────
    from app.models import User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    # ── g.org middleware ──────────────────────────────────────────────────────
    from app.models import Organisation, SystemSettings

    @app.before_request
    def load_org():
        """Attach the current user's organisation to Flask g."""
        g.org      = None
        g.settings = None
        if current_user.is_authenticated and not current_user.is_super_admin:
            g.org = db.session.get(Organisation, current_user.org_id)
            if g.org:
                g.settings = SystemSettings.query.filter_by(
                    org_id=g.org.id).first()

    @app.after_request
    def block_inactive_org(response):
        """Return 403 if the org has been suspended."""
        if (g.get('org') and not g.org.is_active
                and request.endpoint not in ('auth.login', 'auth.logout',
                                             'static', 'main.health_check')):
            return render_template('errors/403.html',
                                   message='Your organisation has been suspended.'), 403
        return response

    @app.after_request
    def set_security_headers(response):
        """Add security headers to every response."""
        response.headers['X-Content-Type-Options']  = 'nosniff'
        response.headers['X-Frame-Options']         = 'SAMEORIGIN'
        response.headers['X-XSS-Protection']        = '1; mode=block'
        response.headers['Referrer-Policy']         = 'strict-origin-when-cross-origin'
        response.headers['Permissions-Policy']      = 'geolocation=(), microphone=(), camera=()'
        return response

    # ── Blueprints ────────────────────────────────────────────────────────────
    from app.routes.auth       import auth_bp
    from app.routes.main       import main_bp
    from app.routes.admin      import admin_bp
    from app.routes.inventory  import inventory_bp
    from app.routes.purchasing import purchasing_bp
    from app.routes.requests   import requests_bp
    from app.routes.register   import register_bp
    from app.routes.superadmin import superadmin_bp
    from app.routes.equipment  import equipment_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(purchasing_bp)
    app.register_blueprint(requests_bp)
    app.register_blueprint(register_bp)
    app.register_blueprint(superadmin_bp)
    app.register_blueprint(equipment_bp, url_prefix='/equipment')

    # ── Template filters ──────────────────────────────────────────────────────
    @app.template_filter('nl2br')
    def nl2br_filter(s):
        if s is None:
            return ''
        return Markup(s.replace('\n', '<br>'))

    # ── Context processors ────────────────────────────────────────────────────
    from datetime import datetime

    @app.context_processor
    def inject_globals():
        return {
            'now':      datetime.utcnow(),
            'g_org':    g.get('org'),
            'g_settings': g.get('settings'),
        }

    # ── Error handlers ────────────────────────────────────────────────────────
    @app.errorhandler(403)
    def forbidden(e):
        return render_template('errors/403.html'), 403

    @app.errorhandler(404)
    def not_found(e):
        return render_template('errors/404.html'), 404

    @app.errorhandler(413)
    def too_large(e):
        from flask import flash, redirect
        flash('File too large. Maximum size is 16 MB.', 'danger')
        return redirect(request.url)

    @app.errorhandler(500)
    def server_error(e):
        db.session.rollback()
        app.logger.error(f'Server error: {e}')
        return render_template('errors/500.html'), 500

    # ── Logging / dirs / seed ─────────────────────────────────────────────────
    _configure_logging(app)
    _ensure_upload_dirs(app)
    # Only run DB seed in non-testing environments; skip if DB isn't reachable
    if not app.testing:
        try:
            with app.app_context():
                _init_db(app)
        except Exception as e:
            app.logger.warning(f'DB init skipped at startup: {e}')

    return app


# ── Helpers ───────────────────────────────────────────────────────────────────

def _configure_logging(app: Flask) -> None:
    if not app.debug and not app.testing:
        # Try project logs/ dir first, fall back to /tmp (e.g. Render read-only fs)
        for log_dir in (os.path.join(os.path.dirname(app.root_path), 'logs'), '/tmp/labmate_logs'):
            try:
                os.makedirs(log_dir, exist_ok=True)
                handler = RotatingFileHandler(
                    os.path.join(log_dir, 'labmate.log'),
                    maxBytes=10_240_000, backupCount=10)
                handler.setFormatter(logging.Formatter(
                    '%(asctime)s %(levelname)s: %(message)s [in %(pathname)s:%(lineno)d]'))
                handler.setLevel(logging.INFO)
                app.logger.addHandler(handler)
                break
            except OSError:
                continue
        app.logger.setLevel(logging.INFO)
        app.logger.info('LABMATE startup')


def _ensure_upload_dirs(app: Flask) -> None:
    project_root = os.path.dirname(app.root_path)
    # instance dir (only needed for SQLite; safe to skip on Postgres deployments)
    try:
        os.makedirs(os.path.join(project_root, 'instance'), exist_ok=True)
    except OSError:
        pass
    upload_base = app.config['UPLOAD_FOLDER']
    for sub in ('', 'bills', 'logos'):
        try:
            os.makedirs(os.path.join(upload_base, sub), exist_ok=True)
        except OSError:
            pass
    try:
        os.makedirs(os.path.join(app.root_path, 'static', 'profile_pics'), exist_ok=True)
    except OSError:
        pass


def _init_db(app: Flask) -> None:
    """Create tables and seed a default org + admin if the DB is empty."""
    from app.models import Category, Organisation, SystemSettings, User
    try:
        db.create_all()

        # Seed default organisation
        org = Organisation.query.filter_by(slug='default').first()
        if not org:
            org = Organisation(name='Lab Inventory System', slug='default')
            db.session.add(org)
            db.session.flush()
            app.logger.info('Default organisation created')

        # Seed settings for default org
        if not SystemSettings.query.filter_by(org_id=org.id).first():
            db.session.add(SystemSettings(
                org_id=org.id,
                organization_name=org.name))
            app.logger.info('Default system settings created')

        # Seed default admin
        if not User.query.filter_by(email='admin@example.com').first():
            admin = User(org_id=org.id, name='Admin',
                         email='admin@example.com', role='admin')
            admin.set_password('ChangeMe123!')
            db.session.add(admin)
            app.logger.info('Default admin user created')

        # Seed default categories for default org
        if Category.query.filter_by(org_id=org.id).count() == 0:
            db.session.add_all([
                Category(org_id=org.id, name='Chemicals',
                         description='Laboratory chemicals and reagents'),
                Category(org_id=org.id, name='Glassware',
                         description='Laboratory glassware'),
                Category(org_id=org.id, name='Instruments',
                         description='Laboratory instruments and equipment'),
                Category(org_id=org.id, name='Consumables',
                         description='Consumable laboratory supplies'),
                Category(org_id=org.id, name='Safety',
                         description='Safety equipment and supplies'),
            ])
            app.logger.info('Default categories created')

        db.session.commit()
    except Exception as e:
        app.logger.error(f'Database init error: {e}')
        db.session.rollback()
