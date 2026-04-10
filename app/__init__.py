"""
LABMATE – Lab Inventory Management System
Application factory.
"""
import logging
import os
from logging.handlers import RotatingFileHandler

from flask import Flask, render_template, request
from markupsafe import Markup

from app.config import config
from app.extensions import db, login_manager, migrate, csrf, limiter, mail


def create_app(config_name: str | None = None) -> Flask:
    """Create and configure the Flask application."""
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

    # ── User loader ───────────────────────────────────────────────────────────
    from app.models import User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    # ── Blueprints ────────────────────────────────────────────────────────────
    from app.routes.auth      import auth_bp
    from app.routes.main      import main_bp
    from app.routes.admin     import admin_bp
    from app.routes.inventory import inventory_bp
    from app.routes.purchasing import purchasing_bp
    from app.routes.requests  import requests_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(purchasing_bp)
    app.register_blueprint(requests_bp)

    # ── Template filters ──────────────────────────────────────────────────────
    @app.template_filter('nl2br')
    def nl2br_filter(s):
        if s is None:
            return ''
        return Markup(s.replace('\n', '<br>'))

    # ── Context processors ────────────────────────────────────────────────────
    from datetime import datetime

    @app.context_processor
    def inject_now():
        return {'now': datetime.utcnow()}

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

    # ── Logging ───────────────────────────────────────────────────────────────
    _configure_logging(app)

    # ── Upload directories ────────────────────────────────────────────────────
    _ensure_upload_dirs(app)

    # ── Database seed ─────────────────────────────────────────────────────────
    with app.app_context():
        _init_db(app)

    return app


# ── Private helpers ───────────────────────────────────────────────────────────

def _configure_logging(app: Flask) -> None:
    if not app.debug and not app.testing:
        log_dir = os.path.join(os.path.dirname(app.root_path), 'logs')
        os.makedirs(log_dir, exist_ok=True)
        handler = RotatingFileHandler(
            os.path.join(log_dir, 'labmate.log'),
            maxBytes=10_240_000, backupCount=10
        )
        handler.setFormatter(logging.Formatter(
            '%(asctime)s %(levelname)s: %(message)s [in %(pathname)s:%(lineno)d]'
        ))
        handler.setLevel(logging.INFO)
        app.logger.addHandler(handler)
        app.logger.setLevel(logging.INFO)
        app.logger.info('LABMATE startup')


def _ensure_upload_dirs(app: Flask) -> None:
    project_root = os.path.dirname(app.root_path)   # one level above app/
    # Ensure instance/ exists so SQLite can create the database file
    os.makedirs(os.path.join(project_root, 'instance'), exist_ok=True)
    upload_root = app.config['UPLOAD_FOLDER']
    for sub in ('', 'bills', 'logos'):
        os.makedirs(os.path.join(upload_root, sub), exist_ok=True)
    os.makedirs(os.path.join(app.root_path, 'static', 'profile_pics'), exist_ok=True)


def _init_db(app: Flask) -> None:
    from app.models import User, Category, SystemSettings
    try:
        db.create_all()
        if not User.query.filter_by(email='admin@example.com').first():
            admin = User(name='Admin', email='admin@example.com', role='admin')
            admin.set_password('ChangeMe123!')
            db.session.add(admin)
            app.logger.info('Default admin user created')
        if Category.query.count() == 0:
            db.session.add_all([
                Category(name='Chemicals',    description='Laboratory chemicals and reagents'),
                Category(name='Glassware',    description='Laboratory glassware'),
                Category(name='Instruments',  description='Laboratory instruments and equipment'),
                Category(name='Consumables',  description='Consumable laboratory supplies'),
                Category(name='Safety',       description='Safety equipment and supplies'),
            ])
            app.logger.info('Default categories created')
        if not SystemSettings.query.first():
            db.session.add(SystemSettings())
            app.logger.info('Default system settings created')
        db.session.commit()
    except Exception as e:
        app.logger.error(f'Database init error: {e}')
        db.session.rollback()
