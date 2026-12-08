"""Platform super admin console (``/superadmin``).

A super admin is a ``Profile`` with ``is_super_admin`` set and no organisation
membership. They are created only with ``flask create-superadmin <email>``.

    decorators.py   super_admin_required (404 for everyone else)
    services.py     every console action, each written to AuditLog
    routes.py       thin request handlers
    totp.py         optional TOTP second factor
    cli.py          flask create-superadmin
"""
from flask import Blueprint

superadmin_bp = Blueprint('superadmin', __name__, url_prefix='/superadmin',
                          template_folder='templates', static_folder='static',
                          static_url_path='/static')


@superadmin_bp.app_context_processor
def _console_badges():
    """Sidebar counters, computed only when the console layout calls them."""
    def console_badges():
        from app.superadmin import services
        return {'vendors': services.pending_vendor_count(),
                'attention': services.needs_attention()['total']}
    return {'console_badges': console_badges}

@superadmin_bp.app_template_filter('audit_details')
def _audit_details(raw, limit: int = 6):
    """Audit JSON as [(key, value), ...] for display (never raises)."""
    import json
    try:
        data = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return [('details', str(raw)[:160])]
    if not isinstance(data, dict):
        return [('details', str(data)[:160])]
    out = []
    for key, value in data.items():
        if value in (None, '', {}, []):
            continue
        if isinstance(value, dict):
            value = ', '.join(f'{k}={v}' for k, v in value.items())
        out.append((key.replace('_', ' '), str(value)[:120]))
    return out[:limit]


from app.superadmin import routes  # noqa: E402,F401  (registers the views)

__all__ = ['superadmin_bp']
