"""Blueprint for Projects management."""
from flask import Blueprint, flash, render_template, request, jsonify, g, redirect, url_for
from app.auth import login_required, current_user
from app.decorators import ACCESS_DENIED_MESSAGE
from app.extensions import db
from app.models import Project, Profile

projects_bp = Blueprint('projects', __name__, url_prefix='/projects')

# Admins bypass the assignee filter and can see ALL projects.
_ADMIN_ROLES = {'super_admin', 'admin'}

@projects_bp.before_request
@login_required
def require_org():
    if not g.get('org'):
        return redirect(url_for('main.index'))

def _is_admin():
    return current_user.role in _ADMIN_ROLES


def _can_edit(project):
    """Admins edit any project; members edit projects they are assigned to."""
    return _is_admin() or any(a.id == current_user.id for a in project.assignees)


def _wants_json():
    return request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest' \
        or 'application/json' in (request.headers.get('Accept') or '')


def _org_members(ids):
    """Profiles among `ids` that belong to this organisation."""
    import uuid
    from app.models import Membership
    wanted = set()
    for uid in ids or []:
        try:
            wanted.add(uuid.UUID(str(uid)))
        except (ValueError, TypeError):
            continue
    if not wanted:
        return []
    return (Profile.query.join(Membership, Membership.user_id == Profile.id)
            .filter(Membership.organization_id == g.org.id, Profile.id.in_(wanted)).all())


@projects_bp.route('/')
def list_projects():
    """Top-level projects. Admins see every project; members see the ones they are assigned to."""
    from decimal import Decimal
    from sqlalchemy import func
    from app.models import Membership, NewItemRequest, PurchaseRecord, Task, TaskColumn

    base_query = Project.for_org(g.org.id).filter(Project.parent_id == None)  # noqa: E711
    if not _is_admin():
        base_query = base_query.filter(Project.assignees.any(Profile.id == current_user.id))
    projects = base_query.order_by(Project.name).all()

    ids = [p.id for p in projects]
    stats = {pid: {'tasks': 0, 'done': 0, 'overdue': 0, 'requests': 0, 'spend': Decimal('0')} for pid in ids}
    if ids:
        from datetime import datetime
        now = datetime.utcnow()
        rows = (db.session.query(Task.project_id, TaskColumn.name, Task.due_date)
                .join(TaskColumn, TaskColumn.id == Task.column_id)
                .filter(Task.project_id.in_(ids), Task.parent_task_id == None).all())  # noqa: E711
        for pid, col, due in rows:
            st = stats[pid]
            st['tasks'] += 1
            done = (col or '').strip().lower() in ('done', 'complete', 'completed')
            st['done'] += done
            if due and not done and due.replace(tzinfo=None) < now:
                st['overdue'] += 1
        for pid, n in (db.session.query(NewItemRequest.project_id, func.count(NewItemRequest.id))
                       .filter(NewItemRequest.project_id.in_(ids),
                               NewItemRequest.status.in_(('new', 'approved', 'ordered')))
                       .group_by(NewItemRequest.project_id)):
            stats[pid]['requests'] = n
        total_col = func.coalesce(PurchaseRecord.total, PurchaseRecord.total_amount, 0)
        for pid, total in (db.session.query(PurchaseRecord.project_id, func.sum(total_col))
                           .filter(PurchaseRecord.project_id.in_(ids), PurchaseRecord.status != 'cancelled')
                           .group_by(PurchaseRecord.project_id)):
            stats[pid]['spend'] = Decimal(str(total or 0))

    memberships = Membership.query.filter_by(organization_id=g.org.id).all()
    users = []
    for m in memberships:
        if m.profile:
            m.profile.role = m.role
            users.append(m.profile)
    users.sort(key=lambda u: (u.full_name or u.email or '').lower())
    from app.billing.features import has_feature
    return render_template('projects/list_projects.html', projects=projects, users=users,
                           stats=stats, is_admin=_is_admin(), tasks_enabled=has_feature('tasks'))


@projects_bp.route('/create', methods=['POST'])
def create_project():
    """Create a new project or sub-project."""
    from app.models import Membership
    if request.is_json:
        data = request.get_json() or {}
        name = data.get('name')
        description = data.get('description')
        parent_id = data.get('parent_id')
        assignee_ids = data.get('assignee_ids', [])
    else:
        name = request.form.get('name')
        description = request.form.get('description')
        parent_id = request.form.get('parent_id')
        assignee_ids = request.form.getlist('assignee_ids')

    if not name or not name.strip():
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
            return jsonify({'error': 'Name is required'}), 400
        from flask import flash
        flash('Project name is required.', 'danger')
        if parent_id:
            return redirect(url_for('tasks.board_view', project_id=parent_id))
        return redirect(url_for('projects.list_projects'))

    name = name.strip()[:200]
    parent = None
    if parent_id:
        try:
            parent = Project.for_org(g.org.id).filter_by(id=parent_id).first()
        except Exception:
            parent = None
        if parent is None or not _can_edit(parent):
            if _wants_json():
                return jsonify({'error': ACCESS_DENIED_MESSAGE}), 403
            return redirect(url_for('projects.list_projects'))
        parent_id = parent.id
    new_project = Project(
        organization_id=g.org.id,
        name=name,
        description=description.strip() if description else None,
        parent_id=parent_id if parent_id else None
    )
    db.session.add(new_project)
    
    # Create default columns for new taskboard
    db.session.flush() # Get the new_project ID
    from app.models import TaskColumn
    default_columns = ['To Do', 'In Progress', 'In Review', 'Done']
    for i, col_name in enumerate(default_columns):
        db.session.add(TaskColumn(
            organization_id=g.org.id,
            project_id=new_project.id,
            name=col_name,
            position=i
        ))

    # Assign members (only people in this organisation).
    members = _org_members(assignee_ids)
    if not members and parent is not None:
        members = list(parent.assignees)            # sub-projects inherit the team
    if not _is_admin() and all(m.id != current_user.id for m in members):
        members.append(db.session.get(Profile, current_user.id))   # or the creator would lose sight of it
    new_project.assignees = members

    db.session.commit()
    
    # Check if request is AJAX
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({
            'success': True,
            'id': str(new_project.id),
            'name': new_project.name,
            'message': 'Project created successfully.'
        }), 201

    from app.billing.features import has_feature
    if not has_feature('tasks'):
        flash(f'Project “{new_project.name}” created.', 'success')
        return redirect(url_for('projects.list_projects'))
    return redirect(url_for('tasks.board_view', project_id=new_project.id))

@projects_bp.route('/<uuid:project_id>', methods=['PUT', 'POST', 'PATCH'])
def update_project(project_id):
    from app.models import Membership
    project = Project.for_org(g.org.id).filter_by(id=project_id).first_or_404()
    if not _can_edit(project):
        return jsonify({'error': ACCESS_DENIED_MESSAGE}), 403

    data = request.get_json(silent=True) or request.form or {}
    if 'name' in data:
        name = (data['name'] or '').strip()
        if not name:
            return jsonify({'error': 'Name is required'}), 400
        project.name = name[:200]
    if 'description' in data:
        project.description = data['description'].strip() if data['description'] else None
        
    if 'assignee_ids' in data:
        ids = data.getlist('assignee_ids') if hasattr(data, 'getlist') else data['assignee_ids']
        if isinstance(ids, str):
            ids = [ids]
        project.assignees = _org_members(ids)

    db.session.commit()
    return jsonify({'success': True, 'message': 'Project updated successfully'})

@projects_bp.route('/<uuid:project_id>', methods=['DELETE'])
def delete_project(project_id):
    project = Project.for_org(g.org.id).filter_by(id=project_id).first_or_404()
    if not _is_admin():
        return jsonify({'error': 'Only administrators can delete projects.'}), 403
    from app.models import NewItemRequest, PurchaseRecord
    try:
        # Requests and purchase orders reference projects without ON DELETE, so
        # the database refuses the delete while any of them still point here.
        # Keep those records; just unlink them from the project.
        for model in (NewItemRequest, PurchaseRecord):
            model.query.filter(model.project_id == project.id) \
                .update({model.project_id: None}, synchronize_session=False)
        # Sub-projects survive as top-level projects.
        for child in list(project.sub_projects):
            child.parent_id = None
        db.session.delete(project)
        db.session.commit()
    except Exception:
        db.session.rollback()
        from flask import current_app
        current_app.logger.exception('Failed to delete project %s', project_id)
        return jsonify({'error': 'Could not delete the project. Please try again.'}), 500
    return jsonify({'success': True, 'message': 'Project deleted'})
