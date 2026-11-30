"""
LABCORE – Lab Inventory Management System (multi-tenant)
Application factory — optimized for security, performance, and reliability.
"""
import logging
import os
import time
from logging.handlers import RotatingFileHandler

from flask import Flask, g, jsonify, render_template, request
from markupsafe import Markup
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
    # Render forwards requests through one trusted reverse proxy. Without
    # this, Flask sees HTTP and may generate insecure URLs/cookies.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    # ── Extensions ────────────────────────────────────────────────────────────
    db.init_app(app)
    csrf.init_app(app)
    mail.init_app(app)


    # Exempt JSON API endpoints from CSRF (they use bearer/header token instead)
    csrf.exempt('app.routes.permission_mgmt.get_permissions_api')
    csrf.exempt('app.routes.permission_mgmt.permission_stats')
    csrf.exempt('app.routes.permission_mgmt.bulk_update_permissions')
    csrf.exempt('app.routes.permission_mgmt.update_role_permissions')
    csrf.exempt('app.routes.permission_mgmt.apply_preset')
    csrf.exempt('app.routes.permission_mgmt.copy_permissions')
    csrf.exempt('app.routes.permission_mgmt.reset_role_permissions')
    csrf.exempt('app.routes.permission_mgmt.reset_all_permissions')
    csrf.exempt('billing.razorpay_webhook')

    # Initialize Audit Hooks
    with app.app_context():
        from app.services.audit import init_audit_hooks
        init_audit_hooks()

    # ── Request lifecycle hooks ───────────────────────────────────────────────
    from app.auth import load_user_from_session

    @app.before_request
    def before_request_hooks():
        """Attach user, organisation, and start-timer to Flask g."""
        g._req_start = time.monotonic()
        load_user_from_session()

    @app.after_request
    def after_request_hooks(response):
        """Chain all after-request processing in one place."""
        # 1. Block inactive organisations
        if (g.get('org') and not g.org.is_active
                and request.endpoint not in ('auth.login', 'auth.logout',
                                             'static', 'main.health_check')):
            return render_template('errors/403.html',
                                   message='Your organisation has been suspended.'), 403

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
        h = response.headers
        h['X-Content-Type-Options']       = 'nosniff'
        if request.endpoint == 'inventory.msds_preview':
            h['X-Frame-Options']          = 'SAMEORIGIN'
            csp = csp.replace("frame-ancestors 'none';", "frame-ancestors 'self';")
        else:
            h['X-Frame-Options']          = 'DENY'
        h['X-XSS-Protection']             = '1; mode=block'
        h['Referrer-Policy']              = 'strict-origin-when-cross-origin'
        h['Permissions-Policy']           = 'geolocation=(), microphone=(), camera=()'
        h['Content-Security-Policy']      = csp
        h['Strict-Transport-Security']    = 'max-age=31536000; includeSubDomains'
        # Inject CSRF token as cookie so AJAX can read it
        if not request.cookies.get('csrftoken'):
            from flask_wtf.csrf import generate_csrf
            response.set_cookie('csrftoken', generate_csrf(),
                                 samesite='Lax', httponly=False)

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

    # ── 429 error handler ──────────────────────────────────────────────────────
    @app.errorhandler(429)
    def rate_limit_hit(e):
        if (request.accept_mimetypes.accept_json
                and not request.accept_mimetypes.accept_html):
            return jsonify(error='Too many requests. Please slow down.'), 429
        return render_template('errors/429.html'), 429

    # ── Blueprints ────────────────────────────────────────────────────────────
    from app.routes.auth            import auth_bp
    from app.routes.main            import main_bp
    from app.routes.admin           import admin_bp
    from app.routes.inventory       import inventory_bp
    from app.routes.purchasing      import purchasing_bp
    from app.routes.requests        import requests_bp
    from app.routes.register        import register_bp
    from app.routes.superadmin      import superadmin_bp
    from app.routes.equipment       import equipment_bp
    from app.routes.permission_mgmt import perm_mgmt_bp
    from app.routes.storage         import storage_bp
    from app.billing.routes         import billing_bp
    from app.routes.tasks           import tasks_bp
    from app.routes.projects        import projects_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(purchasing_bp)
    app.register_blueprint(requests_bp)
    app.register_blueprint(register_bp)
    app.register_blueprint(superadmin_bp)
    app.register_blueprint(equipment_bp, url_prefix='/equipment')
    app.register_blueprint(perm_mgmt_bp)
    app.register_blueprint(storage_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(tasks_bp)
    app.register_blueprint(projects_bp)

    # ── Template filters ──────────────────────────────────────────────────────
    @app.template_filter('nl2br')
    def nl2br_filter(s):
        if s is None:
            return ''
        return Markup(str(s).replace('\n', '<br>'))

    @app.template_filter('currency')
    def currency_filter(value, symbol='₹'):
        """Format a number as currency: {{ 1234.5 | currency }} → ₹1,234.50"""
        try:
            return f'{symbol}{float(value):,.2f}'
        except (TypeError, ValueError):
            return f'{symbol}0.00'

    @app.template_filter('timeago')
    def timeago_filter(dt):
        """{{ item.created_at | timeago }} → '2 hours ago'"""
        if dt is None:
            return ''
        import datetime
        now   = datetime.datetime.utcnow()
        delta = now - dt
        s     = int(delta.total_seconds())
        if s < 60:       return 'just now'
        if s < 3600:     return f'{s // 60}m ago'
        if s < 86400:    return f'{s // 3600}h ago'
        if s < 2592000:  return f'{s // 86400}d ago'
        return dt.strftime('%d %b %Y')

    # ── Context processors ────────────────────────────────────────────────────
    from datetime import datetime, timezone
    from app.rbac import P as _P

    @app.context_processor
    def inject_globals():
        from app.auth import current_user as _cu
        from flask_wtf.csrf import generate_csrf

        def _can(perm):
            if not _cu.is_authenticated:
                return False
            return _cu.can(perm)

        return {
            'now':        datetime.now(timezone.utc),
            'g_org':      g.get('org'),
            'g_settings': g.get('settings'),
            'current_user': _cu,
            'P':          _P,
            'can':        _can,
            'csrf_token': generate_csrf,   # callable: {{ csrf_token() }}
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
            return jsonify(error='File too large. Maximum size is 16 MB.'), 413
        from flask import flash, redirect
        flash('File too large. Maximum size is 16 MB.', 'danger')
        return redirect(request.referrer or url_for('main.index'))

    @app.errorhandler(429)
    def too_many_requests(e):
        if _is_api():
            return jsonify(error='Too many requests'), 429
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
        import traceback
        app.logger.error(
            f'Unhandled exception: {e}\n{traceback.format_exc()}'
        )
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
    from app.models import Category, Organization, SystemSettings
    try:
        db.create_all()
        _ensure_schema_compat_columns(app)

        org = Organization.query.filter_by(slug='default').first()
        if not org:
            org = Organization(name='Lab Inventory System', slug='default')
            db.session.add(org)
            db.session.flush()
            app.logger.info('Default organisation created')

        if not SystemSettings.query.filter_by(organization_id=org.id).first():
            db.session.add(SystemSettings(organization_id=org.id,
                                          organization_slug=org.slug))

        if Category.for_org(org.id).count() == 0:
            db.session.add_all([
                Category(organization_id=org.id, name='Chemicals',
                         description='Laboratory chemicals and reagents'),
                Category(organization_id=org.id, name='Glassware',
                         description='Laboratory glassware'),
                Category(organization_id=org.id, name='Instruments',
                         description='Laboratory instruments and equipment'),
                Category(organization_id=org.id, name='Consumables',
                         description='Consumable laboratory supplies'),
                Category(organization_id=org.id, name='Safety',
                         description='Safety equipment and supplies'),
            ])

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
    except Exception as e:
        app.logger.warning(f'Permission seed skipped: {e}')

    try:
        from app.billing.seed import seed_plans_to_db
        p_count = seed_plans_to_db()
        if p_count:
            app.logger.info(f'Seeded {p_count} subscription plans')
    except Exception as e:
        app.logger.warning(f'Plan seed skipped: {e}')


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

    # These indexes & tables ensure complete DB schema compatibility.
    if dialect == 'postgresql':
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

    # Seed standard plans if not present
    try:
        from app.billing.seed import seed_plans_to_db
        seed_plans_to_db()
    except Exception as seed_err:
        app.logger.warning(f"Could not seed plans during startup: {seed_err}")


# ── Required import for 413 handler ──────────────────────────────────────────
from flask import url_for  # noqa: E402
