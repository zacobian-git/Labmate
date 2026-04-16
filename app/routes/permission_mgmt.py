"""
app/routes/permission_mgmt.py
==============================
Admin-only Permission Management Blueprint.

Endpoints
---------
GET  /admin/permissions                  → matrix UI page
GET  /admin/api/permissions              → JSON: all role→perms
POST /admin/api/permissions/role/<role>  → replace permission set for a role
POST /admin/api/permissions/reset/<role> → reset role to static defaults
GET  /admin/api/permissions/stats        → JSON: per-role counts + last-changed
"""
from __future__ import annotations
from datetime import datetime
import uuid

from flask import (Blueprint, abort, current_app, g, jsonify,
                   render_template, request)
from app.auth import current_user, login_required

from app.decorators import admin_required
from app.extensions import db
from app.rbac import (
    ASSIGNABLE_ROLES, PERMISSION_GROUPS, PERMISSION_LABELS,
    ROLE_COLORS, ROLE_LABELS, ROLE_PERMISSIONS,
    invalidate_permission_cache, seed_permissions_to_db,
)

perm_mgmt_bp = Blueprint('perm_mgmt', __name__, url_prefix='/admin')

# ── Helpers ────────────────────────────────────────────────────────────────────

def _ensure_db_seeded() -> None:
    """Seed DB from static config if the table is empty."""
    from app.models import RolePermission
    if RolePermission.query.count() == 0:
        seed_permissions_to_db(granted_by_id=current_user.id
                               if current_user.is_authenticated else None)


def _load_all_role_permissions() -> dict[str, set[str]]:
    """Return {role: set_of_permissions} for all assignable roles from DB."""
    from app.models import RolePermission
    raw: dict[str, set] = {r: set() for r in ASSIGNABLE_ROLES}
    for row in RolePermission.query.filter(
            RolePermission.role.in_(ASSIGNABLE_ROLES)).all():
        raw[row.role].add(row.permission)
    return raw


def _log_permission_change(role: str, granted: set, revoked: set) -> None:
    """Write to AuditLog (best-effort; never raises)."""
    try:
        from app.models import AuditLog
        if not (granted or revoked):
            return
        
        org_id = g.org.id if g.get('org') else current_user.organization_id
        
        db.session.add(AuditLog(
            organization_id=org_id,
            user_id=current_user.id,
            action='update_permissions',
            table_name='role',
            record_id=role,
            new_data=(
                f"Granted: {sorted(granted) or 'none'}. "
                f"Revoked: {sorted(revoked) or 'none'}."
            ),
            ip_address=request.remote_addr,
        ))
        db.session.commit()
    except Exception as exc:
        current_app.logger.warning(f'Permission audit log failed: {exc}')


# ── UI Route ───────────────────────────────────────────────────────────────────

@perm_mgmt_bp.route('/permissions')
@login_required
@admin_required
def permission_matrix():
    """Render the permission management matrix page."""
    _ensure_db_seeded()

    from app.models import RolePermission
    role_perms = _load_all_role_permissions()

    # Last-changed timestamps per role
    last_changed: dict[str, str] = {}
    for role in ASSIGNABLE_ROLES:
        latest = (RolePermission.query
                  .filter_by(role=role)
                  .order_by(RolePermission.granted_at.desc())
                  .first())
        last_changed[role] = (
            latest.granted_at.strftime('%d %b %Y, %H:%M')
            if latest else 'Factory default'
        )

    return render_template(
        'admin/permission_matrix.html',
        permission_groups=PERMISSION_GROUPS,
        permission_labels=PERMISSION_LABELS,
        role_permissions=role_perms,
        role_labels=ROLE_LABELS,
        role_colors=ROLE_COLORS,
        assignable_roles=ASSIGNABLE_ROLES,
        role_counts={r: len(p) for r, p in role_perms.items()},
        total_perms=len(PERMISSION_LABELS),
        last_changed=last_changed,
    )


# ── JSON API ───────────────────────────────────────────────────────────────────

@perm_mgmt_bp.route('/api/permissions', methods=['GET'])
@login_required
@admin_required
def get_permissions_api():
    """Return all role permissions as JSON."""
    _ensure_db_seeded()
    role_perms = _load_all_role_permissions()
    return jsonify({
        'success': True,
        'permissions': {r: sorted(p) for r, p in role_perms.items()},
        'roles': ROLE_LABELS,
    })


@perm_mgmt_bp.route('/api/permissions/role/<string:role>', methods=['POST'])
@login_required
@admin_required
def update_role_permissions(role: str):
    """
    Replace the complete permission set for *role*.

    Request body (JSON):
        { "permissions": ["inventory:view", "inventory:create", ...] }

    Response (JSON):
        {
          "success": true,
          "role": "staff",
          "granted": [...],
          "revoked": [...],
          "total": 8
        }
    """
    if role not in ASSIGNABLE_ROLES:
        return jsonify({'success': False, 'error': f'Unknown role: {role}'}), 400

    body = request.get_json(silent=True)
    if body is None:
        return jsonify({'success': False, 'error': 'Request body must be JSON'}), 400

    new_perms = set(body.get('permissions', []))

    # Validate every permission string is known
    all_known = set(PERMISSION_LABELS.keys())
    unknown   = new_perms - all_known
    if unknown:
        return jsonify({
            'success': False,
            'error': f'Unknown permission strings: {sorted(unknown)}',
        }), 400

    # Safety guard: never strip ALL permissions from admin
    if role == 'admin' and not new_perms:
        return jsonify({
            'success': False,
            'error': 'Cannot remove all permissions from the Admin role. '
                     'At least one permission must remain.',
        }), 400

    from app.models import RolePermission
    try:
        old_perms = set(
            r.permission for r in RolePermission.query.filter_by(role=role).all()
        )
        granted = new_perms - old_perms
        revoked = old_perms - new_perms

        # Delete revoked rows
        if revoked:
            (RolePermission.query
             .filter_by(role=role)
             .filter(RolePermission.permission.in_(revoked))
             .delete(synchronize_session='fetch'))

        # Insert granted rows
        for perm in granted:
            db.session.add(RolePermission(
                role=role,
                permission=perm,
                granted_by=current_user.id,
                granted_at=datetime.utcnow(),
            ))

        db.session.commit()
        invalidate_permission_cache()    # flush request-level cache
        _log_permission_change(role, granted, revoked)

        return jsonify({
            'success': True,
            'role': role,
            'granted': sorted(granted),
            'revoked': sorted(revoked),
            'total': len(new_perms),
        })

    except Exception as exc:
        db.session.rollback()
        current_app.logger.error(f'Permission update failed for {role}: {exc}')
        return jsonify({'success': False, 'error': str(exc)}), 500


@perm_mgmt_bp.route('/api/permissions/reset/<string:role>', methods=['POST'])
@login_required
@admin_required
def reset_role_permissions(role: str):
    """Reset *role* permissions to the compiled-in static defaults."""
    if role not in ASSIGNABLE_ROLES:
        return jsonify({'success': False, 'error': f'Unknown role: {role}'}), 400

    from app.models import RolePermission
    default_perms = ROLE_PERMISSIONS.get(role, set())
    try:
        RolePermission.query.filter_by(role=role).delete()
        for perm in default_perms:
            db.session.add(RolePermission(
                role=role,
                permission=perm,
                granted_by=current_user.id,
                granted_at=datetime.utcnow(),
            ))
        db.session.commit()
        invalidate_permission_cache()

        return jsonify({
            'success': True,
            'role': role,
            'permissions': sorted(default_perms),
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 500


@perm_mgmt_bp.route('/api/permissions/stats', methods=['GET'])
@login_required
@admin_required
def permission_stats():
    """Quick JSON stats used to update the header badges after a save."""
    from app.models import RolePermission
    result = {}
    for role in ASSIGNABLE_ROLES:
        count   = RolePermission.query.filter_by(role=role).count()
        latest  = (RolePermission.query
                   .filter_by(role=role)
                   .order_by(RolePermission.granted_at.desc())
                   .first())
        result[role] = {
            'count':        count,
            'last_changed': (latest.granted_at.strftime('%d %b %Y, %H:%M')
                             if latest else 'Factory default'),
        }
    return jsonify({'success': True, 'stats': result})
