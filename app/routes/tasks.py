"""Blueprint for Kanban Task Management API and views."""
import datetime
from flask import Blueprint, jsonify, request, g, render_template, abort
from app.auth import login_required, current_user
from app.decorators import ACCESS_DENIED_MESSAGE
from app.extensions import db
from app.models import Project
from app.models import (Task, TaskColumn, TaskActivityLog)

tasks_bp = Blueprint('tasks', __name__, url_prefix='/projects/<uuid:project_id>/tasks')

# Admins bypass the assignee filter and can see ALL projects.
_ADMIN_ROLES = {'super_admin', 'admin'}

@tasks_bp.before_request
@login_required
def require_project_access():
    """Ensure the user has access to the project.
    
    Admins can access any project in their org.
    Everyone else must be in the project's assignee list.
    """
    from app.billing.features import blocked_response, has_feature
    if not has_feature('tasks'):
        return blocked_response('tasks')

    # Getting project_id from view_args
    project_id = request.view_args.get('project_id')
    if not project_id:
        return
    project = Project.query.get_or_404(project_id)
    if project.organization_id != g.org.id:
        if request.method == 'DELETE':
            return jsonify({'error': ACCESS_DENIED_MESSAGE}), 403
        abort(403)

    # Non-admin users must be an assignee of the project
    if current_user.role not in _ADMIN_ROLES:
        assignee_ids = [str(a.id) for a in project.assignees]
        if str(current_user.id) not in assignee_ids:
            if request.method == 'DELETE':
                return jsonify({'error': ACCESS_DENIED_MESSAGE}), 403
            abort(403)

    g.project = project

# ── Views ────────────────────────────────────────────────────────────────────

@tasks_bp.route('/board')
def board_view(project_id):
    """Render the main Kanban board view."""
    from app.models import Membership
    memberships = Membership.query.filter_by(organization_id=g.org.id).all()
    users = []
    for m in memberships:
        if m.profile:
            m.profile.role = m.role
            users.append(m.profile)
    users.sort(key=lambda u: (u.full_name or u.email or '').lower())
    return render_template('projects/board.html', project=g.project, users=users)

@tasks_bp.route('/list')
def list_view(project_id):
    """All tasks of the project as a sortable, filterable table."""
    from datetime import datetime
    from app.models import NewItemRequest, PurchaseRecord, Task, TaskColumn
    project = g.project
    columns = (TaskColumn.for_org(g.org.id).filter_by(project_id=project.id)
               .order_by(TaskColumn.position).all())
    tasks = (Task.for_org(g.org.id).filter_by(project_id=project.id, parent_task_id=None)
             .order_by(Task.due_date.is_(None), Task.due_date, Task.position).all())
    done_ids = {c.id for c in columns if (c.name or '').strip().lower() in ('done', 'complete', 'completed')}
    now = datetime.utcnow()
    for t in tasks:
        t.is_done = t.column_id in done_ids
        t.is_overdue = bool(t.due_date and not t.is_done and t.due_date.replace(tzinfo=None) < now)
    requests_ = (NewItemRequest.for_org(g.org.id).filter_by(project_id=project.id)
                 .order_by(NewItemRequest.date_requested.desc()).limit(10).all())
    orders = (PurchaseRecord.for_org(g.org.id).filter_by(project_id=project.id)
              .order_by(PurchaseRecord.created_at.desc()).limit(10).all())
    return render_template('projects/list.html', project=project, tasks=tasks, columns=columns,
                           requests=requests_, orders=orders,
                           summary={'total': len(tasks), 'done': sum(t.is_done for t in tasks),
                                    'overdue': sum(t.is_overdue for t in tasks),
                                    'mine': sum(1 for t in tasks if any(a.id == current_user.id for a in t.assignees))})

# ── API Endpoints ────────────────────────────────────────────────────────────

@tasks_bp.route('/api/board-data', methods=['GET'])
def get_board_data(project_id):
    """Fetch columns and tasks for the Kanban board."""
    columns = TaskColumn.query.filter_by(project_id=project_id).order_by(TaskColumn.position).all()
    tasks = Task.query.filter_by(project_id=project_id).all()
    
    # Return formatted JSON
    return jsonify({
        'columns': [{
            'id': str(col.id),
            'name': col.name,
            'position': col.position
        } for col in columns],
        'tasks': [{
            'id': str(task.id),
            'column_id': str(task.column_id),
            'title': task.title,
            'description': task.description,
            'priority': task.priority,
            'due_date': task.due_date.isoformat() if task.due_date else None,
            'position': task.position,
            'assignees': [{'id': str(a.id), 'name': a.full_name} for a in task.assignees],
            'tags': [{'id': str(t.id), 'name': t.name, 'color': t.color} for t in task.tags]
        } for task in tasks]
    })

@tasks_bp.route('/api/columns', methods=['POST'])
def create_column(project_id):
    data = request.json
    col = TaskColumn(
        project_id=project_id,
        organization_id=g.org.id,
        name=data['name'],
        position=data.get('position', 0)
    )
    db.session.add(col)
    db.session.commit()
    return jsonify({'id': str(col.id), 'name': col.name, 'position': col.position}), 201

@tasks_bp.route('/api/columns/<uuid:column_id>', methods=['DELETE'])
def delete_column(project_id, column_id):
    col = TaskColumn.query.get_or_404(column_id)
    if col.project_id != g.project.id:
        abort(403)
    db.session.delete(col)
    db.session.commit()
    return jsonify({'success': True}), 200

@tasks_bp.route('/api/tasks', methods=['POST'])
def create_task(project_id):
    data = request.json
    task = Task(
        project_id=project_id,
        organization_id=g.org.id,
        column_id=data['column_id'],
        title=data['title'],
        description=data.get('description', ''),
        priority=data.get('priority', 'normal'),
        position=data.get('position', 0.0),
        created_by=current_user.id
    )
    if 'due_date' in data and data['due_date']:
        task.due_date = datetime.datetime.fromisoformat(data['due_date'].replace('Z', '+00:00'))
        
    db.session.add(task)
    db.session.flush() # get task.id
    
    # Add activity log
    log = TaskActivityLog(
        task_id=task.id,
        organization_id=g.org.id,
        profile_id=current_user.id,
        action='created'
    )
    db.session.add(log)
    db.session.commit()
    
    return jsonify({'id': str(task.id), 'title': task.title}), 201

@tasks_bp.route('/api/tasks/<uuid:task_id>', methods=['PATCH'])
def update_task(project_id, task_id):
    task = Task.query.get_or_404(task_id)
    if task.project_id != g.project.id:
        abort(403)
        
    data = request.json
    
    # Track changes for activity log
    changes = []
    if 'title' in data and data['title'] != task.title:
        changes.append(('title', task.title, data['title']))
        task.title = data['title']
    if 'description' in data and data['description'] != task.description:
        task.description = data['description']
    if 'priority' in data and data['priority'] != task.priority:
        changes.append(('priority', task.priority, data['priority']))
        task.priority = data['priority']
        
    if 'due_date' in data:
        old_val = task.due_date.isoformat() if task.due_date else None
        if data['due_date'] != old_val:
            changes.append(('due_date', old_val, data['due_date']))
            if data['due_date']:
                task.due_date = datetime.datetime.fromisoformat(data['due_date'].replace('Z', '+00:00'))
            else:
                task.due_date = None

    if 'assignee_ids' in data:
        from app.models import Profile, Membership
        import uuid
        task.assignees = []
        for uid in data['assignee_ids']:
            try:
                u_uuid = uuid.UUID(str(uid)) if not isinstance(uid, uuid.UUID) else uid
            except (ValueError, TypeError):
                continue
            profile = db.session.get(Profile, u_uuid)
            if profile:
                mem = Membership.query.filter_by(user_id=profile.id, organization_id=g.org.id).first()
                if mem or profile.org_id == g.org.id:
                    task.assignees.append(profile)
        
    for field, old, new in changes:
        log = TaskActivityLog(
            task_id=task.id,
            organization_id=g.org.id,
            profile_id=current_user.id,
            action=f'{field}_changed',
            old_value=old,
            new_value=new
        )
        db.session.add(log)
        
    db.session.commit()
    return jsonify({'status': 'ok'})

@tasks_bp.route('/api/tasks/<uuid:task_id>', methods=['DELETE'])
def delete_task(project_id, task_id):
    task = Task.query.get_or_404(task_id)
    if task.project_id != g.project.id:
        abort(403)
        
    db.session.delete(task)
    db.session.commit()
    return jsonify({'status': 'ok', 'message': 'Task deleted'})

@tasks_bp.route('/api/tasks/<uuid:task_id>/move', methods=['PATCH'])
def move_task(project_id, task_id):
    """Reorder task within same column or across columns."""
    task = Task.query.get_or_404(task_id)
    if task.project_id != g.project.id:
        abort(403)
        
    data = request.json
    new_column_id = data.get('column_id')
    new_position = data.get('position')
    
    if new_column_id is None or new_position is None:
        return jsonify({'error': 'column_id and position are required'}), 400
        
    old_column_id = str(task.column_id)
    task.column_id = new_column_id
    task.position = float(new_position)
    
    if old_column_id != new_column_id:
        log = TaskActivityLog(
            task_id=task.id,
            organization_id=g.org.id,
            profile_id=current_user.id,
            action='status_changed',
            old_value=old_column_id,
            new_value=new_column_id
        )
        db.session.add(log)
        
    db.session.commit()
    return jsonify({'status': 'ok', 'new_position': task.position})
