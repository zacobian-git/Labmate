"""
LABCORE – Lab Inventory Management System (multi-tenant)
Application factory — optimized for security, performance, and reliability.
"""
import logging
import os
import time
from logging.handlers import RotatingFileHandler

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, url_for)
from markupsafe import Markup, escape
from werkzeug.exceptions import HTTPException
from sqlalchemy import inspect, text
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config
from app.extensions import csrf, db, mail


def create_app(config_name_or_dict: str | dict | None = None) -> Flask:
    if isinstance(config_name_or_dict, dict):
        config_name = os.environ.get('FLASK_ENV', 'testing')
        config_dict = config_name_or_dict
    else:
        config_name = config_name_or_dict or os.environ.get('FLASK_ENV', 'development')
        config_dict = None

    app = Flask(__name__, static_folder='static', template_folder='templates')
    app.config.from_object(Config)
    if config_dict:
        app.config.update(config_dict)
    if not app.testing and config_name == 'production':
        secret_key = app.config.get('SECRET_KEY')
        if not isinstance(secret_key, str) or len(secret_key) < 32 or secret_key == 'dev-secret-key':
            raise RuntimeError('Set a unique SECRET_KEY of at least 32 characters before starting in production.')
        database_url = app.config.get('SQLALCHEMY_DATABASE_URI') or ''
        if not database_url.startswith(('postgres://', 'postgresql://', 'postgresql+')):
            raise RuntimeError('Set DATABASE_URL to a PostgreSQL connection URL in production.')
        if app.config.get('VERCEL'):
            if str(app.config.get('STORAGE_BACKEND', '')).lower() != 'supabase':
                raise RuntimeError('Vercel deployments require STORAGE_BACKEND=supabase.')
            if not app.config.get('SUPABASE_URL') or not app.config.get('SUPABASE_SERVICE_ROLE_KEY'):
                raise RuntimeError('Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY for Vercel deployments.')
    # Vercel forwards requests through one trusted reverse proxy. Without
    # this, Flask sees HTTP and may generate insecure URLs/cookies.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    # ── Extensions ────────────────────────────────────────────────────────────
    db.init_app(app)
    csrf.init_app(app)
    mail.init_app(app)

    # Lab users and vendors get separate session cookies (vendor: path /vendor).
    from app.vendor.session import SplitSessionInterface
    app.session_interface = SplitSessionInterface()


    # Every state-changing route is CSRF-protected. The permission-matrix API is
    # called with the X-CSRFToken header (main.js); only the Razorpay webhook,
    # which is verified by its HMAC signature, is exempt.
    csrf.exempt('billing.razorpay_webhook')

    # Initialize Audit Hooks
    with app.app_context():
        from app.services.audit import init_audit_hooks
        init_audit_hooks()

    # ── Request lifecycle hooks ───────────────────────────────────────────────
    from app.auth import current_user, load_user_from_session

    @app.before_request
    def before_request_hooks():
        """Attach user, organisation, and start-timer to Flask g."""
        g._req_start = time.monotonic()
        if request.endpoint in ('static', 'favicon', 'pwa.manifest', 'pwa.service_worker'):
            # Static files need no user, org or settings: skipping these saves
            # 3-4 database round trips per CSS/JS/image request.
            return None
        from app.vendor.session import is_vendor_path
        if is_vendor_path(request.path):
            # The vendor portal never sees a lab user, and lab pages never see a vendor.
            from app.vendor.auth import load_vendor_from_session
            g.current_user = None
            load_vendor_from_session()
            from app.services.platform_settings import maintenance_response
            return maintenance_response()
        load_user_from_session()
        from app.services.platform_settings import maintenance_response
        from app.auth import org_context_redirect
        return maintenance_response() or org_context_redirect()

    @app.after_request
    def after_request_hooks(response):
        """Chain all after-request processing in one place."""
        # Suspended organisations and banned users are signed out before the
        # view runs (app.auth.load_user_from_session), not here.
        csp = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' "
            "  cdn.jsdelivr.net code.jquery.com cdnjs.cloudflare.com https://checkout.razorpay.com; "
            "style-src 'self' 'unsafe-inline' "
            "  cdn.jsdelivr.net cdnjs.cloudflare.com fonts.googleapis.com; "
            "font-src 'self' cdnjs.cloudflare.com fonts.gstatic.com; "
            "img-src 'self' data: blob: https://*.razorpay.com https://*.supabase.co; "
            "connect-src 'self' https://*.razorpay.com https://*.supabase.co; "
            "frame-src 'self' https://api.razorpay.com https://checkout.razorpay.com; "
            "frame-ancestors 'none';"
        )
        if app.config.get('GA_MEASUREMENT_ID'):
            ga = ' https://www.googletagmanager.com https://*.google-analytics.com https://*.analytics.google.com'
            csp = (csp.replace("https://checkout.razorpay.com; ", "https://checkout.razorpay.com" + ga + "; ", 1)
                      .replace("img-src 'self' data: blob:", "img-src 'self' data: blob:" + ga, 1)
                      .replace("connect-src 'self'", "connect-src 'self'" + ga, 1))
        h = response.headers
        h['X-Content-Type-Options']       = 'nosniff'
        if request.endpoint == 'inventory.msds_preview':
            h['X-Frame-Options']          = 'SAMEORIGIN'
            csp = csp.replace("frame-ancestors 'none';", "frame-ancestors 'self';")
        else:
            h['X-Frame-Options']          = 'DENY'
        h['X-XSS-Protection']             = '0'
        h['Referrer-Policy']              = 'strict-origin-when-cross-origin'
        # The scan page alone may use the camera.
        camera = '(self)' if request.endpoint == 'scan.scan' else '()'
        h['Permissions-Policy']           = f'geolocation=(), microphone=(), camera={camera}'
        if request.endpoint != 'pwa.service_worker':
            # A service worker's own fetches are checked against the CSP of its script; the worker only
            # handles same-origin requests, and pages keep their CSP as before.
            h['Content-Security-Policy']  = csp
        if request.is_secure:
            h['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
        # Versioned static files (?v=<content hash>) never change at that URL, so
        # browsers and Vercel's edge CDN may keep them for a year.
        if request.endpoint == 'static' and response.status_code == 200 and request.args.get('v'):
            h['Cache-Control'] = 'public, max-age=31536000, s-maxage=31536000, immutable'
        # Never let shared caches store pages rendered for a signed-in user.
        if (g.get('current_user') is not None or g.get('vendor_user') is not None) and request.endpoint != 'static':
            h.setdefault('Cache-Control', 'private, no-store')
        # Inject CSRF token as cookie so AJAX can read it
        if request.endpoint != 'static' and not request.cookies.get('csrftoken'):
            from flask_wtf.csrf import generate_csrf
            response.set_cookie('csrftoken', generate_csrf(),
                                samesite='Lax', httponly=False,
                                secure=app.config.get('SESSION_COOKIE_SECURE', False))

        # 3. Slow-request logging (warn if > 2 s)
        start = g.get('_req_start')
        if start:
            elapsed = time.monotonic() - start
            if elapsed > 2.0:
                app.logger.warning(
                    f'Slow request: {request.method} {request.path} '
                    f'took {elapsed:.2f}s'
                )
        return response

    # Browsers ask for /favicon.ico on every site; send them to the cached copy.
    @app.route('/favicon.ico')
    def favicon():
        return redirect(url_for('static', filename='img/favicon.ico'), code=301)

    # ── Blueprints ────────────────────────────────────────────────────────────
    from app.routes.auth            import auth_bp
    from app.routes.main            import main_bp
    from app.routes.admin           import admin_bp
    from app.routes.inventory       import inventory_bp
    from app.routes.purchasing      import purchasing_bp
    from app.routes.requests        import requests_bp
    from app.routes.register        import register_bp
    from app.superadmin             import superadmin_bp
    from app.routes.equipment       import equipment_bp
    from app.routes.permission_mgmt import perm_mgmt_bp
    from app.routes.storage         import storage_bp
    from app.billing.routes         import billing_bp
    from app.routes.tasks           import tasks_bp
    from app.routes.projects        import projects_bp
    from app.routes.supplier_portal import supplier_portal_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(inventory_bp)
    from app.routes.lots import lots_bp
    app.register_blueprint(lots_bp)
    from app.routes.samples import samples_bp
    app.register_blueprint(samples_bp)
    from app.routes.scan import scan_bp
    app.register_blueprint(scan_bp)
    app.register_blueprint(purchasing_bp)
    app.register_blueprint(requests_bp)
    app.register_blueprint(register_bp)
    app.register_blueprint(superadmin_bp)
    app.register_blueprint(equipment_bp, url_prefix='/equipment')
    app.register_blueprint(perm_mgmt_bp)
    app.register_blueprint(storage_bp)
    app.register_blueprint(billing_bp)
    from app.routes.cron import cron_bp
    app.register_blueprint(cron_bp)
    from app.billing.cli import billing_cli
    app.cli.add_command(billing_cli)
    from app.superadmin.cli import create_superadmin_command
    app.cli.add_command(create_superadmin_command)
    from app.services.org_defaults import seed_org_defaults_command
    app.cli.add_command(seed_org_defaults_command)
    app.register_blueprint(tasks_bp)
    app.register_blueprint(projects_bp)
    app.register_blueprint(supplier_portal_bp)
    from app.vendor import vendor_bp, vendor_admin_bp
    from app.vendor.cli import vendors_cli
    app.register_blueprint(vendor_bp)
    app.register_blueprint(vendor_admin_bp)
    app.cli.add_command(vendors_cli)
    from app.routes.pwa import pwa_bp
    app.register_blueprint(pwa_bp)

    # ── Template filters ──────────────────────────────────────────────────────
    @app.template_filter('nl2br')
    def nl2br_filter(s):
        if s is None:
            return ''
        # Escape first: the input is user-entered text, only <br> is trusted.
        return Markup('<br>\n').join(escape(str(s)).splitlines())

    @app.template_filter('currency')
    def currency_filter(value, symbol=None):
        """Format a number in the organisation's currency: {{ 1234.5 | currency }} → ₹1,234.50"""
        if symbol is None:
            from app.services.org_settings import currency_symbol
            symbol = currency_symbol()
        try:
            return f'{symbol}{float(value):,.2f}'
        except (TypeError, ValueError):
            return f'{symbol}0.00'

    @app.template_filter('timeago')
    def timeago_filter(dt):
        """{{ item.created_at | timeago }} → '2 hours ago'"""
        if dt is None:
            return ''
        from datetime import datetime as _dt, timezone as _tz
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_tz.utc)
        s = int((_dt.now(_tz.utc) - dt).total_seconds())
        if s < 0:
            return dt.strftime('%d %b %Y')
        if s < 60:       return 'just now'
        if s < 3600:     return f'{s // 60}m ago'
        if s < 86400:    return f'{s // 3600}h ago'
        if s < 2592000:  return f'{s // 86400}d ago'
        return dt.strftime('%d %b %Y')

    @app.template_filter('qty')
    def qty_filter(value):
        """{{ Decimal('12.5000000000') | qty }} → '12.5' (Numeric columns keep
        trailing zeros; quantities should read like numbers people typed)."""
        if value is None or value == '':
            return '0'
        from decimal import Decimal, InvalidOperation
        try:
            d = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return str(value)
        text_ = f'{d.normalize():f}'
        return '0' if text_ in ('-0', '') else text_

    @app.template_filter('compact_number')
    def compact_number_filter(value):
        """{{ 1534200 | compact_number }} → '15.3L' (Indian units)."""
        try:
            v = float(value)
        except (TypeError, ValueError):
            return '0'
        for limit, suffix in ((1e7, 'Cr'), (1e5, 'L'), (1e3, 'K')):
            if abs(v) >= limit:
                return f'{v / limit:.1f}'.rstrip('0').rstrip('.') + suffix
        return f'{v:,.0f}'

    # Static assets: cache-busting by content hash (not mtime: Vercel gives every
    # deployed file the same mtime), so a deploy is picked up immediately while
    # repeat page loads cost nothing. Unversioned static URLs get a short cache.
    # Flask's defaults already define SEND_FILE_MAX_AGE_DEFAULT (None), so assign.
    if not app.debug and app.config.get('SEND_FILE_MAX_AGE_DEFAULT') is None:
        app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 60 * 60
    _static_versions: dict[str, str] = {}

    def _file_hash(path: str) -> str:
        import hashlib
        h = hashlib.md5(usedforsecurity=False)
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(65536), b''):
                h.update(chunk)
        return h.hexdigest()[:10]

    @app.url_defaults
    def _static_cache_buster(endpoint, values):
        if endpoint != 'static' or 'v' in values or 'filename' not in values:
            return
        filename = values['filename']
        version = _static_versions.get(filename)
        if version is None:
            try:
                version = _file_hash(os.path.join(app.static_folder, filename))
            except OSError:
                version = ''
            _static_versions[filename] = version
        if version:
            values['v'] = version

    # ── Context processors ────────────────────────────────────────────────────
    from datetime import datetime, timezone
    from app.rbac import P as _P

    def _announcement():
        from app.services.platform_settings import announcement
        try:
            return announcement()
        except RuntimeError:          # rendering outside a request (emails)
            return None

    @app.context_processor
    def inject_globals():
        from app.auth import current_user as _cu
        from app.services.org_settings import currency_symbol as _currency_symbol, expiry_days as _expiry_days
        from flask_wtf.csrf import generate_csrf

        perms = frozenset()
        if _cu.is_authenticated:
            perms = frozenset(_cu.permissions) if not _cu.is_super_admin else None

        def _can(perm):
            if not _cu.is_authenticated:
                return False
            return True if perms is None else perm in perms

        from app.billing import features as _features

        def _has_feature(key):
            return bool(g.get('org')) and _features.has_feature(key)

        def _plan_quota(kind):
            return _features.quota(kind) if g.get('org') else None

        def _org_plan_level():
            return _features.org_level() if g.get('org') else _features.FREE

        return {
            'has_feature': _has_feature,
            'feature_plan': _features.required_plan_name,
            'org_plan_level': _org_plan_level,
            'plan_quota': _plan_quota,
            'now':        datetime.now(timezone.utc),
            'g_org':      g.get('org'),
            'g_settings': g.get('settings'),
            'current_user': _cu,
            'impersonator': g.get('impersonator'),
            'platform_announcement': _announcement(),
            'P':          _P,
            'can':        _can,
            'csrf_token': generate_csrf,   # callable: {{ csrf_token() }}
            'currency_symbol': _currency_symbol(),
            'expiry_window_days': _expiry_days(),
        }

    # ── Error handlers ────────────────────────────────────────────────────────
    @app.errorhandler(400)
    def bad_request(e):
        if _is_api():
            return jsonify(error=str(e)), 400
        return render_template('errors/400.html', error=e), 400

    @app.errorhandler(403)
    def forbidden(e):
        if _is_api():
            return jsonify(error='Forbidden'), 403
        return render_template('errors/403.html', error=e), 403

    @app.errorhandler(404)
    def not_found(e):
        if _is_api():
            return jsonify(error='Not found'), 404
        return render_template('errors/404.html', error=e), 404

    @app.errorhandler(405)
    def method_not_allowed(e):
        if _is_api():
            return jsonify(error='Method not allowed'), 405
        return render_template('errors/405.html', error=e), 405

    @app.errorhandler(413)
    def too_large(e):
        if _is_api():
            limit_mb = app.config.get('MAX_CONTENT_LENGTH', 16 * 1024 * 1024) // (1024 * 1024)
            return jsonify(error=f'File too large. Maximum size is {limit_mb} MB.'), 413
        limit_mb = app.config.get('MAX_CONTENT_LENGTH', 16 * 1024 * 1024) // (1024 * 1024)
        flash(f'File too large. Maximum size is {limit_mb} MB.', 'danger')
        return redirect(request.referrer or url_for('main.index'))

    @app.errorhandler(429)
    def too_many_requests(e):
        if _is_api():
            return jsonify(error='Too many requests. Please slow down.'), 429
        return render_template('errors/429.html', error=e), 429

    @app.errorhandler(500)
    def server_error(e):
        db.session.rollback()
        app.logger.error(f'500 error: {e}', exc_info=True)
        if _is_api():
            return jsonify(error='Internal server error'), 500
        return render_template('errors/500.html', error=e), 500

    @app.errorhandler(Exception)
    def unhandled(e):
        """Catch-all for any unhandled exception."""
        if isinstance(e, HTTPException):
            # HTTP errors without a dedicated handler keep their own status.
            if _is_api():
                return jsonify(error=e.description or e.name), e.code
            return e
        app.logger.exception('Unhandled exception: %s', e)
        db.session.rollback()
        if _is_api():
            return jsonify(error='Unexpected error'), 500
        return render_template('errors/500.html', error=e), 500

    # ── Logging / dirs / seed ─────────────────────────────────────────────────
    _configure_logging(app)
    _ensure_upload_dirs(app)
    if not app.testing and app.config.get('AUTO_INIT_DB', False):
        try:
            with app.app_context():
                _init_db(app)
        except Exception as e:
            app.logger.error(f'DB initialization failed at startup: {e}', exc_info=True)
            raise
    elif not app.testing:
        app.logger.info('AUTO_INIT_DB is disabled; skipping startup DB bootstrap.')

    return app


# ── Helpers ───────────────────────────────────────────────────────────────────

def _is_api() -> bool:
    """True when the request wants JSON (AJAX/API calls)."""
    return (request.accept_mimetypes.accept_json
            and not request.accept_mimetypes.accept_html)


def _configure_logging(app: Flask) -> None:
    log_level = logging.DEBUG if app.debug else logging.INFO

    # Console handler (always on)
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter(
        '[%(asctime)s] %(levelname)s %(name)s: %(message)s',
        datefmt='%H:%M:%S'
    ))
    console.setLevel(log_level)
    app.logger.addHandler(console)

    if not app.debug and not app.testing:
        for log_dir in (
            os.path.join(os.path.dirname(app.root_path), 'logs'),
            '/tmp/labcore_logs',
        ):
            try:
                os.makedirs(log_dir, exist_ok=True)
                fh = RotatingFileHandler(
                    os.path.join(log_dir, 'labcore.log'),
                    maxBytes=10_240_000, backupCount=10)
                fh.setFormatter(logging.Formatter(
                    '%(asctime)s %(levelname)s: %(message)s '
                    '[in %(pathname)s:%(lineno)d]'))
                fh.setLevel(logging.INFO)
                app.logger.addHandler(fh)
                break
            except OSError:
                continue

    app.logger.setLevel(log_level)
    app.logger.info('LABCORE startup complete')


def _ensure_upload_dirs(app: Flask) -> None:
    project_root = os.path.dirname(app.root_path)
    for path in (
        os.path.join(project_root, 'instance'),
        os.path.join(project_root, 'logs'),
    ):
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            pass

    upload_base = app.config['UPLOAD_FOLDER']
    for sub in ('', 'bills', 'logos', 'msds', 'temp'):
        try:
            os.makedirs(os.path.join(upload_base, sub), exist_ok=True)
        except OSError:
            pass

    try:
        os.makedirs(os.path.join(app.root_path, 'static', 'profile_pics'),
                    exist_ok=True)
    except OSError:
        pass


def _init_db(app: Flask) -> None:
    """Create tables and seed defaults if the DB is empty."""
    from app.models import Organization, SystemSettings
    try:
        db.create_all()
        _ensure_schema_compat_columns(app)

        from app.models import VendorCategory
        if VendorCategory.query.count() == 0:
            from app.vendor.cli import seed_categories
            seed_categories()

        org = Organization.query.filter_by(slug='default').first()
        if not org:
            org = Organization(name='Lab Inventory System', slug='default')
            db.session.add(org)
            db.session.flush()
            app.logger.info('Default organisation created')

        if not SystemSettings.query.filter_by(organization_id=org.id).first():
            db.session.add(SystemSettings(organization_id=org.id,
                                          organization_slug=org.slug))

        from app.services.org_defaults import seed_org_defaults
        seed_org_defaults(org.id, commit=False)

        db.session.commit()
    except Exception as e:
        app.logger.error(f'Database init error: {e}', exc_info=True)
        db.session.rollback()
        raise

    try:
        from app.rbac import seed_permissions_to_db
        n = seed_permissions_to_db()
        if n:
            app.logger.info(f'Seeded {n} role-permission rows')
        from app.rbac import backfill_new_permissions
        n = backfill_new_permissions()
        if n:
            app.logger.info(f'Granted {n} new default role-permission rows')
    except Exception as e:
        app.logger.warning(f'Permission seed skipped: {e}')

    # Plans are seeded explicitly with `flask billing seed-plans`, never at startup.


_PERFORMANCE_INDEXES = (
    'CREATE INDEX IF NOT EXISTS ix_memberships_user_id ON memberships (user_id)',
    'CREATE INDEX IF NOT EXISTS ix_inventory_items_org_expiry '
    'ON inventory_items (organization_id, expiry_date)',
    'CREATE INDEX IF NOT EXISTS ix_new_item_requests_org_requester_status '
    'ON new_item_requests (organization_id, requester_id, status)',
    'CREATE INDEX IF NOT EXISTS ix_bills_org_date ON bills (organization_id, date)',
    'CREATE INDEX IF NOT EXISTS ix_stock_transactions_org_created '
    'ON stock_transactions (organization_id, created_at)',
    # Billing
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_plans_code ON plans (code) WHERE code IS NOT NULL',
    'CREATE INDEX IF NOT EXISTS ix_subscription_status_paid_through ON subscription (status, paid_through)',
    'CREATE INDEX IF NOT EXISTS ix_payments_status_date ON payments (status, payment_date)',
    # Super admin console
    'CREATE INDEX IF NOT EXISTS ix_profiles_is_super_admin ON profiles (is_super_admin) WHERE is_super_admin',
    'CREATE INDEX IF NOT EXISTS ix_audit_logs_action_created ON audit_logs (action, created_at)',
    'CREATE INDEX IF NOT EXISTS ix_audit_logs_user_created ON audit_logs (user_id, created_at)',
    # Projects and task board
    'CREATE INDEX IF NOT EXISTS ix_project_assignees_profile_id ON project_assignees (profile_id)',
    'CREATE INDEX IF NOT EXISTS ix_task_columns_project_pos ON task_columns (project_id, position)',
    'CREATE INDEX IF NOT EXISTS ix_tasks_project_col ON tasks (project_id, column_id)',
    'CREATE INDEX IF NOT EXISTS ix_tasks_created_by ON tasks (created_by)',
    'CREATE INDEX IF NOT EXISTS ix_task_assignees_profile_id ON task_assignees (profile_id)',
    'CREATE INDEX IF NOT EXISTS ix_task_tags_project_id ON task_tags (project_id)',
    'CREATE INDEX IF NOT EXISTS ix_task_comments_task_created ON task_comments (task_id, created_at)',
    'CREATE INDEX IF NOT EXISTS ix_task_attachments_task_id ON task_attachments (task_id)',
    'CREATE INDEX IF NOT EXISTS ix_task_checklist_items_task_pos ON task_checklist_items (task_id, position)',
    'CREATE INDEX IF NOT EXISTS ix_task_activity_logs_task_created ON task_activity_logs (task_id, created_at)',
    'CREATE INDEX IF NOT EXISTS ix_project_custom_fields_project_id ON project_custom_fields (project_id)',
    'CREATE INDEX IF NOT EXISTS ix_task_custom_field_values_task_field ON task_custom_field_values (task_id, field_id)',
)


def _ensure_schema_compat_columns(app: Flask) -> None:
    """
    Backfill known columns for older databases.

    `db.create_all()` creates missing tables but does not ALTER existing tables.
    """
    column_specs = {
        'profiles': {
            'is_verified': {
                'postgresql': "BOOLEAN NOT NULL DEFAULT TRUE",
                'default': "BOOLEAN DEFAULT 1",
            },
            'verified_at': {
                'postgresql': "TIMESTAMPTZ",
                'default': "DATETIME",
            },
            'created_at': {
                'postgresql': "TIMESTAMPTZ NOT NULL DEFAULT NOW()",
                'default': "DATETIME DEFAULT CURRENT_TIMESTAMP",
            },
            'updated_at': {
                'postgresql': "TIMESTAMPTZ NOT NULL DEFAULT NOW()",
                'default': "DATETIME DEFAULT CURRENT_TIMESTAMP",
            },
            # Platform super admin
            'is_super_admin':      {'postgresql': 'BOOLEAN NOT NULL DEFAULT FALSE', 'default': 'BOOLEAN NOT NULL DEFAULT 0'},
            'is_banned':           {'postgresql': 'BOOLEAN NOT NULL DEFAULT FALSE', 'default': 'BOOLEAN NOT NULL DEFAULT 0'},
            'banned_reason':       {'postgresql': 'TEXT', 'default': 'TEXT'},
            'banned_at':           {'postgresql': 'TIMESTAMPTZ', 'default': 'DATETIME'},
            'last_login_at':       {'postgresql': 'TIMESTAMPTZ', 'default': 'DATETIME'},
            'must_reset_password': {'postgresql': 'BOOLEAN NOT NULL DEFAULT FALSE', 'default': 'BOOLEAN NOT NULL DEFAULT 0'},
            'totp_secret':         {'postgresql': 'TEXT', 'default': 'TEXT'},
            'totp_enabled':        {'postgresql': 'BOOLEAN NOT NULL DEFAULT FALSE', 'default': 'BOOLEAN NOT NULL DEFAULT 0'},
        },
        'organizations': {
            'suspended_reason': {'postgresql': 'TEXT', 'default': 'TEXT'},
            'deleted_at':       {'postgresql': 'TIMESTAMPTZ', 'default': 'DATETIME'},
            'access_until':     {'postgresql': 'DATE', 'default': 'DATE'},
            'access_plan_id':   {'postgresql': 'UUID REFERENCES plans(id)', 'default': 'TEXT'},
            'feature_overrides': {'postgresql': 'JSONB', 'default': 'TEXT'},
        },
        'inventory_items': {
            'unit_price': {
                'postgresql': "NUMERIC",
                'default': "NUMERIC",
            },
            'msds_file_path': {
                'postgresql': "TEXT",
                'default': "TEXT",
            },
            'notes': {'postgresql': 'TEXT', 'default': 'TEXT'},
        },
        'stock_transactions': {
            'approved': {
                'postgresql': "BOOLEAN DEFAULT FALSE",
                'default': "BOOLEAN DEFAULT 0",
            },
            'approved_by_id': {
                'postgresql': "UUID",
                'default': "TEXT",
            },
        },
        'purchase_records': {
            'recorded_at': {'postgresql': 'TIMESTAMPTZ', 'default': 'DATETIME'},
            'total_amount': {
                'postgresql': "NUMERIC DEFAULT 0",
                'default': "NUMERIC DEFAULT 0",
            },
            'project_name': {
                'postgresql': "TEXT",
                'default': "TEXT",
            },
            'company': {
                'postgresql': "TEXT",
                'default': "TEXT",
            },
            'total': {
                'postgresql': "NUMERIC DEFAULT 0",
                'default': "NUMERIC DEFAULT 0",
            },
            'items_json': {
                'postgresql': "TEXT",
                'default': "TEXT",
            },
            'catalog_number': {
                'postgresql': "TEXT",
                'default': "TEXT",
            },
        },
        'suppliers': {
            'portal_user_id': {
                'postgresql': "UUID REFERENCES profiles(id) ON DELETE SET NULL",
                'default': "TEXT REFERENCES profiles(id) ON DELETE SET NULL",
            },
            'vendor_id': {
                'postgresql': "UUID REFERENCES vendor_accounts(id) ON DELETE SET NULL",
                'default': "TEXT",
            },
            'is_active': {'postgresql': 'BOOLEAN NOT NULL DEFAULT TRUE', 'default': 'BOOLEAN NOT NULL DEFAULT 1'},
            'disabled_at': {'postgresql': 'TIMESTAMPTZ', 'default': 'DATETIME'},
            'disabled_by': {'postgresql': 'UUID REFERENCES profiles(id) ON DELETE SET NULL', 'default': 'TEXT'},
        },
        'supplier_delivery_updates': {
            'vendor_user_id': {'postgresql': 'UUID REFERENCES vendor_users(id) ON DELETE SET NULL',
                               'default': 'TEXT'},
            'line_items': {'postgresql': 'JSON', 'default': 'JSON'},
        },
        'supplier_invoices': {
            'vendor_user_id': {'postgresql': 'UUID REFERENCES vendor_users(id) ON DELETE SET NULL',
                               'default': 'TEXT'},
        },
        'system_settings': {
            'contact_email':           {'postgresql': 'TEXT', 'default': 'TEXT'},
            'contact_phone':           {'postgresql': 'TEXT', 'default': 'TEXT'},
            'website':                 {'postgresql': 'TEXT', 'default': 'TEXT'},
            'currency_code':           {'postgresql': 'TEXT', 'default': 'TEXT'},
            'expiry_warning_days':     {'postgresql': 'INTEGER', 'default': 'INTEGER'},
            'default_reorder_level':   {'postgresql': 'NUMERIC', 'default': 'NUMERIC'},
            'low_stock_alerts':        {'postgresql': 'BOOLEAN DEFAULT TRUE', 'default': 'BOOLEAN DEFAULT 1'},
            'po_prefix':               {'postgresql': 'TEXT', 'default': 'TEXT'},
            'session_timeout_minutes': {'postgresql': 'INTEGER', 'default': 'INTEGER'},
            'allowed_email_domains':   {'postgresql': 'TEXT', 'default': 'TEXT'},
            'updated_by':              {'postgresql': 'UUID', 'default': 'TEXT'},
        },
        'audit_logs': {
            'ip_address': {
                'postgresql': "TEXT",
                'default': "TEXT",
            },
        },
        'projects': {
            'parent_id': {
                'postgresql': "UUID REFERENCES projects(id) ON DELETE SET NULL",
                'default': "TEXT",
            },
        },
        # Existing billing tables predate Razorpay support. These additive,
        # nullable fields preserve every existing record and make the owner
        # tenant and Razorpay plan mapping explicit.
        'plans': {
            'razorpay_plan_id': {'postgresql': 'TEXT', 'default': 'TEXT'},
            'features': {'postgresql': 'JSONB', 'default': 'TEXT'},
            'feature_overrides': {'postgresql': 'JSONB', 'default': 'TEXT'},
            'audience': {'postgresql': "TEXT NOT NULL DEFAULT 'lab'", 'default': "TEXT NOT NULL DEFAULT 'lab'"},
        },
        'subscription': {
            'organization_id': {'postgresql': 'UUID', 'default': 'TEXT'},
            'updated_at': {'postgresql': 'TIMESTAMPTZ DEFAULT NOW()', 'default': 'DATETIME DEFAULT CURRENT_TIMESTAMP'},
            'pending_plan_id': {'postgresql': 'UUID', 'default': 'TEXT'},
        },
    }

    inspector = inspect(db.engine)
    existing_tables = set(inspector.get_table_names())
    dialect = db.engine.dialect.name
    added_columns = []

    for table_name, spec in column_specs.items():
        if table_name not in existing_tables:
            continue
        existing_cols = {c['name'] for c in inspector.get_columns(table_name)}
        for column_name, type_defs in spec.items():
            if column_name in existing_cols:
                continue
            ddl_type = type_defs.get(dialect, type_defs['default'])
            ddl = (
                f"ALTER TABLE {table_name} "
                f"ADD COLUMN {column_name} {ddl_type}"
            )
            db.session.execute(text(ddl))
            added_columns.append(f'{table_name}.{column_name}')

    if added_columns:
        db.session.commit()
        app.logger.info(
            "Schema compatibility: added missing columns: %s",
            ', '.join(added_columns),
        )

    db.session.execute(text(
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_suppliers_portal_user '
        'ON suppliers (portal_user_id) WHERE portal_user_id IS NOT NULL'
    ))
    db.session.execute(text(
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_suppliers_org_vendor '
        'ON suppliers (organization_id, vendor_id) WHERE vendor_id IS NOT NULL'
    ))
    db.session.commit()

    # Hot-path indexes (also in migrations/supabase_schema.sql).
    # create_all() never adds indexes to tables that already exist.
    for ddl in _PERFORMANCE_INDEXES:
        table = ddl.split(' ON ', 1)[1].split(' ', 1)[0]
        if table in existing_tables:
            db.session.execute(text(ddl))
    db.session.commit()

    # These indexes & tables ensure complete DB schema compatibility.
    if dialect == 'postgresql':
        db.session.execute(text('ALTER TABLE audit_logs ALTER COLUMN organization_id DROP NOT NULL'))
        db.session.execute(text(
            'CREATE TABLE IF NOT EXISTS project_assignees ('
            '  project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,'
            '  profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,'
            '  PRIMARY KEY (project_id, profile_id)'
            ')'))
        db.session.execute(text(
            'CREATE INDEX IF NOT EXISTS ix_project_assignees_profile_id ON project_assignees(profile_id)'))
        db.session.execute(text(
            'CREATE UNIQUE INDEX IF NOT EXISTS uq_plans_razorpay_plan_id '
            'ON plans (razorpay_plan_id) WHERE razorpay_plan_id IS NOT NULL'))
        db.session.execute(text(
            'CREATE UNIQUE INDEX IF NOT EXISTS uq_subscription_gateway_id '
            'ON subscription (subscription_id)'))
        db.session.execute(text(
            'CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_gateway_id '
            'ON payments (payment_id)'))
        db.session.commit()


