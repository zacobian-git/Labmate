"""
app/routes/permission_mgmt.py
==============================
Admin-only Permission Management Blueprint with Bulk Updates,
Presets, Cloning, and Aggregated Statistics.

Endpoints
---------
GET  /admin/permissions                      → Enhanced Matrix UI Page
GET  /admin/api/permissions                  → JSON: all roles, permissions & metadata
POST /admin/api/permissions/bulk-update      → JSON: Atomic multi-role permissions update
POST /admin/api/permissions/role/<role>      → JSON: Replace permissions for a single role
POST /admin/api/permissions/preset/<role>/<preset> → JSON: Apply a preset to a role
POST /admin/api/permissions/copy             → JSON: Clone permissions from one role to another
POST /admin/api/permissions/reset/<role>     → JSON: Reset single role to static defaults
POST /admin/api/permissions/reset-all        → JSON: Reset all assignable roles to defaults
GET  /admin/api/permissions/stats            → JSON: Aggregated per-role counts + timestamps
"""

from __future__ import annotations

from flask import (Blueprint, current_app, g, jsonify, render_template,
                   request)
from app.auth import current_user, login_required
from app.decorators import admin_required
from app.extensions import db
from app.rbac import (
    ACTION_TYPES, ASSIGNABLE_ROLES, PERMISSION_GROUPS, PERMISSION_LABELS,
    PERMISSION_META, ROLE_COLORS, ROLE_DESCRIPTIONS, ROLE_ICONS,
    ROLE_LABELS, ROLE_PERMISSIONS, ROLE_PRESETS,
    apply_role_preset, bulk_update_role_permissions, copy_role_permissions,
    get_db_permissions, get_role_permission_stats,
    seed_permissions_to_db,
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
    raw: dict[str, set[str]] = {r: set() for r in ASSIGNABLE_ROLES}
    rows = RolePermission.query.filter(
        RolePermission.role.in_(ASSIGNABLE_ROLES)
    ).with_entities(RolePermission.role, RolePermission.permission).all()
    
    for role, perm in rows:
        raw[role].add(perm)
    return raw


# ── UI Route ───────────────────────────────────────────────────────────────────

@perm_mgmt_bp.route('/permissions')
@login_required
@admin_required
def permission_matrix():
    """Render the enhanced interactive permission management matrix page."""
    _ensure_db_seeded()

    role_perms = _load_all_role_permissions()
    stats = get_role_permission_stats()

    last_changed = {r: stats[r]["last_changed"] for r in ASSIGNABLE_ROLES}
    role_counts = {r: len(p) for r, p in role_perms.items()}

    # Serialized presets without non-serializable sets for template
    presets_display = {}
    for pk, pv in ROLE_PRESETS.items():
        presets_display[pk] = {
            "label": pv["label"],
            "description": pv["description"],
        }

    return render_template(
        'admin/permission_matrix.html',
        permission_groups=PERMISSION_GROUPS,
        permission_labels=PERMISSION_LABELS,
        permission_meta=PERMISSION_META,
        action_types=ACTION_TYPES,
        role_permissions=role_perms,
        role_labels=ROLE_LABELS,
        role_descriptions=ROLE_DESCRIPTIONS,
        role_colors=ROLE_COLORS,
        role_icons=ROLE_ICONS,
        assignable_roles=ASSIGNABLE_ROLES,
        role_counts=role_counts,
        total_perms=len(PERMISSION_META),
        last_changed=last_changed,
        role_presets=presets_display,
    )


# ── JSON API Endpoints ─────────────────────────────────────────────────────────

@perm_mgmt_bp.route('/api/permissions', methods=['GET'])
@login_required
@admin_required
def get_permissions_api():
    """Return all role permissions, metadata, and presets as structured JSON."""
    _ensure_db_seeded()
    role_perms = _load_all_role_permissions()
    stats = get_role_permission_stats()

    # Format presets with lists for JSON serialization
    presets_json = {}
    for pk, pv in ROLE_PRESETS.items():
        presets_json[pk] = {
            "label": pv["label"],
            "description": pv["description"],
            "permissions": sorted(pv["permissions"]) if "permissions" in pv else None,
        }

    return jsonify({
        'success': True,
        'permissions': {r: sorted(p) for r, p in role_perms.items()},
        'roles': ROLE_LABELS,
        'role_descriptions': ROLE_DESCRIPTIONS,
        'role_colors': ROLE_COLORS,
        'permission_meta': PERMISSION_META,
        'permission_groups': PERMISSION_GROUPS,
        'action_types': ACTION_TYPES,
        'stats': stats,
        'presets': presets_json,
        'total_permissions': len(PERMISSION_META),
    })


@perm_mgmt_bp.route('/api/permissions/bulk-update', methods=['POST'])
@login_required
@admin_required
def bulk_update_permissions():
    """
    Atomically update multiple roles in a single batch request.

    Request JSON format:
        {
          "changes": {
            "staff": ["inventory:view", "inventory:create", ...],
            "purchase_manager": ["purchase_order:view", ...]
          }
        }
    """
    body = request.get_json(silent=True)
    if not body or 'changes' not in body or not isinstance(body['changes'], dict):
        return jsonify({'success': False, 'error': 'Expected JSON with "changes" dictionary'}), 400

    changes = body['changes']
    if not changes:
        return jsonify({'success': True, 'message': 'No changes to apply', 'results': {}})

    try:
        org_id = g.org.id if g.get('org') else current_user.organization_id
        results = bulk_update_role_permissions(
            changes=changes,
            user_id=current_user.id,
            org_id=org_id,
            remote_ip=request.remote_addr,
        )
        updated_stats = get_role_permission_stats()

        return jsonify({
            'success': True,
            'message': f'Successfully updated permissions for {len(results)} role(s).',
            'results': results,
            'stats': updated_stats,
        })
    except ValueError as val_err:
        return jsonify({'success': False, 'error': str(val_err)}), 400
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error(f'Bulk permission update error: {exc}')
        return jsonify({'success': False, 'error': f'Failed to update permissions: {str(exc)}'}), 500


@perm_mgmt_bp.route('/api/permissions/role/<string:role>', methods=['POST'])
@login_required
@admin_required
def update_role_permissions(role: str):
    """
    Replace the complete permission set for a single role.
    (Kept for granular updates & backward compatibility).
    """
    if role not in ASSIGNABLE_ROLES:
        return jsonify({'success': False, 'error': f'Unknown role: {role}'}), 400

    body = request.get_json(silent=True)
    if body is None or 'permissions' not in body:
        return jsonify({'success': False, 'error': 'Request body must contain "permissions" array'}), 400

    try:
        org_id = g.org.id if g.get('org') else current_user.organization_id
        results = bulk_update_role_permissions(
            changes={role: body['permissions']},
            user_id=current_user.id,
            org_id=org_id,
            remote_ip=request.remote_addr,
        )
        role_result = results.get(role, {})
        updated_stats = get_role_permission_stats()

        return jsonify({
            'success': True,
            'role': role,
            'granted': role_result.get('granted', []),
            'revoked': role_result.get('revoked', []),
            'total': role_result.get('total', 0),
            'stats': updated_stats,
        })
    except ValueError as val_err:
        return jsonify({'success': False, 'error': str(val_err)}), 400
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error(f'Permission update failed for {role}: {exc}')
        return jsonify({'success': False, 'error': str(exc)}), 500


@perm_mgmt_bp.route('/api/permissions/preset/<string:role>/<string:preset>', methods=['POST'])
@login_required
@admin_required
def apply_preset(role: str, preset: str):
    """Apply a pre-configured template preset directly to a role."""
    try:
        org_id = g.org.id if g.get('org') else current_user.organization_id
        results = apply_role_preset(
            role=role,
            preset_name=preset,
            user_id=current_user.id,
            org_id=org_id,
            remote_ip=request.remote_addr,
        )
        current_perms = sorted(get_db_permissions(role))
        updated_stats = get_role_permission_stats()

        return jsonify({
            'success': True,
            'role': role,
            'preset': preset,
            'permissions': current_perms,
            'total': len(current_perms),
            'stats': updated_stats,
        })
    except ValueError as val_err:
        return jsonify({'success': False, 'error': str(val_err)}), 400
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 500


@perm_mgmt_bp.route('/api/permissions/copy', methods=['POST'])
@login_required
@admin_required
def copy_permissions():
    """Copy all permissions from source role to target role."""
    body = request.get_json(silent=True) or {}
    source_role = body.get('source_role')
    target_role = body.get('target_role')

    if not source_role or not target_role:
        return jsonify({'success': False, 'error': 'Both source_role and target_role are required'}), 400

    try:
        org_id = g.org.id if g.get('org') else current_user.organization_id
        results = copy_role_permissions(
            source_role=source_role,
            target_role=target_role,
            user_id=current_user.id,
            org_id=org_id,
            remote_ip=request.remote_addr,
        )
        current_perms = sorted(get_db_permissions(target_role))
        updated_stats = get_role_permission_stats()

        return jsonify({
            'success': True,
            'source_role': source_role,
            'target_role': target_role,
            'permissions': current_perms,
            'total': len(current_perms),
            'stats': updated_stats,
        })
    except ValueError as val_err:
        return jsonify({'success': False, 'error': str(val_err)}), 400
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 500


@perm_mgmt_bp.route('/api/permissions/reset/<string:role>', methods=['POST'])
@login_required
@admin_required
def reset_role_permissions(role: str):
    """Reset a single role's permissions to compiled factory defaults."""
    try:
        org_id = g.org.id if g.get('org') else current_user.organization_id
        results = apply_role_preset(
            role=role,
            preset_name="factory_default",
            user_id=current_user.id,
            org_id=org_id,
            remote_ip=request.remote_addr,
        )
        default_perms = sorted(ROLE_PERMISSIONS.get(role, set()))
        updated_stats = get_role_permission_stats()

        return jsonify({
            'success': True,
            'role': role,
            'permissions': default_perms,
            'total': len(default_perms),
            'stats': updated_stats,
        })
    except ValueError as val_err:
        return jsonify({'success': False, 'error': str(val_err)}), 400
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 500


@perm_mgmt_bp.route('/api/permissions/reset-all', methods=['POST'])
@login_required
@admin_required
def reset_all_permissions():
    """Reset all assignable roles to compiled factory defaults in one atomic operation."""
    try:
        org_id = g.org.id if g.get('org') else current_user.organization_id
        changes = {role: list(ROLE_PERMISSIONS.get(role, set())) for role in ASSIGNABLE_ROLES}
        
        results = bulk_update_role_permissions(
            changes=changes,
            user_id=current_user.id,
            org_id=org_id,
            remote_ip=request.remote_addr,
        )
        updated_stats = get_role_permission_stats()

        return jsonify({
            'success': True,
            'message': 'All roles have been reset to factory defaults.',
            'stats': updated_stats,
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 500


@perm_mgmt_bp.route('/api/permissions/stats', methods=['GET'])
@login_required
@admin_required
def permission_stats():
    """High-speed aggregated JSON stats used to refresh metrics."""
    stats = get_role_permission_stats()
    return jsonify({'success': True, 'stats': stats})
