"""
LABMATE – Lab Inventory Management System (multi-tenant)
Application factory — optimized for security, performance, and reliability.
"""
import logging
import os
import time
from logging.handlers import RotatingFileHandler

from flask import Flask, g, jsonify, render_template, request
from flask_login import current_user
from markupsafe import Markup

from app.config import config
from app.extensions import cache, csrf, db, limiter, login_manager, mail, migrate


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
    cache.init_app(app)

    # Exempt JSON API endpoints from CSRF (they use bearer/header token instead)
    csrf.exempt('app.routes.permission_mgmt.get_permissions_api')
    csrf.exempt('app.routes.permission_mgmt.permission_stats')

    # Initialize Audit Hooks
    with app.app_context():
        from app.services.audit import init_audit_hooks
        init_audit_hooks()

    # ── User loader ───────────────────────────────────────────────────────────
    from app.models import User

    @login_manager.user_loader
    def load_user(user_id):
        try:
            return db.session.get(User, int(user_id))
        except (ValueError, TypeError):
            return None

    # ── Request lifecycle hooks ───────────────────────────────────────────────
    from app.models import Organisation, SystemSettings

    @app.before_request
    def load_org():
        """Attach the current user's organisation + settings to Flask g."""
        g.org      = None
        g.settings = None
        g._req_start = time.monotonic()   # for slow-request logging

        if current_user.is_authenticated and not current_user.is_super_admin:
            try:
                g.org = db.session.get(Organisation, current_user.org_id)
                if g.org:
                    g.settings = SystemSettings.query.filter_by(
                        org_id=g.org.id).first()
            except Exception as exc:
                app.logger.warning(f'load_org error: {exc}')

    @app.after_request
    def after_request_hooks(response):
        """Chain all after-request processing in one place."""
        # 1. Block inactive organisations
        if (g.get('org') and not g.org.is_active
                and request.endpoint not in ('auth.login', 'auth.logout',
                                             'static', 'main.health_check')):
            return render_template('errors/403.html',
                                   message='Your organisation has been suspended.'), 403

        # 2. Security headers (comprehensive)
        csp = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' "
            "  cdn.jsdelivr.net code.jquery.com cdnjs.cloudflare.com; "
            "style-src 'self' 'unsafe-inline' "
            "  cdn.jsdelivr.net cdnjs.cloudflare.com fonts.googleapis.com; "
            "font-src 'self' cdnjs.cloudflare.com fonts.gstatic.com; "
            "img-src 'self' data: blob:; "
            "connect-src 'self'; "
            "frame-ancestors 'none';"
        )
        h = response.headers
        h['X-Content-Type-Options']       = 'nosniff'
        h['X-Frame-Options']              = 'DENY'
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

    # ── Limiter error handler ──────────────────────────────────────────────────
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
    from datetime import datetime
    from app.rbac import P as _P

    @app.context_processor
    def inject_globals():
        from flask_login import current_user as _cu
        from flask_wtf.csrf import generate_csrf

        def _can(perm):
            if not _cu.is_authenticated:
                return False
            return _cu.can(perm)

        return {
            'now':        datetime.utcnow(),
            'g_org':      g.get('org'),
            'g_settings': g.get('settings'),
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
    if not app.testing:
        try:
            with app.app_context():
                _init_db(app)
        except Exception as e:
            app.logger.warning(f'DB init skipped at startup: {e}')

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
            '/tmp/labmate_logs',
        ):
            try:
                os.makedirs(log_dir, exist_ok=True)
                fh = RotatingFileHandler(
                    os.path.join(log_dir, 'labmate.log'),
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
    app.logger.info('LABMATE startup complete')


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
    from app.models import Category, Organisation, SystemSettings, User
    try:
        db.create_all()

        org = Organisation.query.filter_by(slug='default').first()
        if not org:
            org = Organisation(name='Lab Inventory System', slug='default')
            db.session.add(org)
            db.session.flush()
            app.logger.info('Default organisation created')

        if not SystemSettings.query.filter_by(org_id=org.id).first():
            db.session.add(SystemSettings(org_id=org.id,
                                          organization_name=org.name))

        if not User.query.filter_by(email='admin@example.com').first():
            admin = User(org_id=org.id, name='Admin',
                         email='admin@example.com', role='admin')
            admin.set_password('ChangeMe123!')
            db.session.add(admin)
            app.logger.info('Default admin user created (⚠️  change password!)')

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

        db.session.commit()
    except Exception as e:
        app.logger.error(f'Database init error: {e}', exc_info=True)
        db.session.rollback()

    try:
        from app.rbac import seed_permissions_to_db
        n = seed_permissions_to_db()
        if n:
            app.logger.info(f'Seeded {n} role-permission rows')
    except Exception as e:
        app.logger.warning(f'Permission seed skipped: {e}')


# ── Required import for 413 handler ──────────────────────────────────────────
from flask import url_for  # noqa: E402
