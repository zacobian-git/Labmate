"""Blueprint for Projects management."""
from flask import Blueprint, render_template, request, jsonify, g, redirect, url_for
from app.auth import login_required, current_user
from app.extensions import db
from app.models import Project, Profile

projects_bp = Blueprint('projects', __name__, url_prefix='/projects')

# Roles that bypass the assignee filter and can see ALL projects
_ADMIN_ROLES = {'super_admin', 'admin', 'lab_manager'}

@projects_bp.before_request
@login_required
def require_org():
    if not g.get('org'):
        return redirect(url_for('main.index'))

@projects_bp.route('/')
def list_projects():
    """List all projects for the organization.

    Admins / lab_managers see every project.
    Everyone else only sees projects they are assigned to.
    """
    base_query = Project.for_org(g.org.id).filter(Project.parent_id == None)

    if current_user.role not in _ADMIN_ROLES:
        # Filter to only projects the current user is assigned to
        base_query = base_query.filter(
            Project.assignees.any(Profile.id == current_user.id)
        )

    projects = base_query.order_by(Project.name).all()
    from app.models import Membership
    memberships = Membership.query.filter_by(organization_id=g.org.id).all()
    users = []
    for m in memberships:
        if m.profile:
            m.profile.role = m.role
            users.append(m.profile)
    users.sort(key=lambda u: (u.full_name or u.email or '').lower())
    return render_template('projects/list_projects.html', projects=projects, users=users)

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

    name = name.strip()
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

    # Assign members to the project
    if assignee_ids:
        for uid in assignee_ids:
            try:
                import uuid
                u_uuid = uuid.UUID(str(uid)) if not isinstance(uid, uuid.UUID) else uid
            except (ValueError, TypeError):
                continue
            profile = db.session.get(Profile, u_uuid)
            if profile:
                mem = Membership.query.filter_by(user_id=profile.id, organization_id=g.org.id).first()
                if mem or profile.org_id == g.org.id:
                    new_project.assignees.append(profile)
    elif parent_id:
        # If sub-project and no specific assignees provided, inherit parent's assignees
        parent = db.session.get(Project, parent_id)
        if parent and parent.assignees:
            for member in parent.assignees:
                new_project.assignees.append(member)
        
    db.session.commit()
    
    # Check if request is AJAX
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({
            'success': True,
            'id': str(new_project.id),
            'name': new_project.name,
            'message': 'Project created successfully.'
        }), 201

    return redirect(url_for('tasks.board_view', project_id=new_project.id))

@projects_bp.route('/<uuid:project_id>', methods=['PUT', 'POST', 'PATCH'])
def update_project(project_id):
    from app.models import Membership
    project = Project.query.get_or_404(project_id)
    if project.organization_id != g.org.id:
        from flask import abort
        abort(403)
        
    data = request.get_json(silent=True) or request.form or {}
    if 'name' in data and data['name']:
        project.name = data['name'].strip()
    if 'description' in data:
        project.description = data['description'].strip() if data['description'] else None
        
    if 'assignee_ids' in data:
        project.assignees = []
        assignee_ids = data['assignee_ids']
        if isinstance(assignee_ids, str):
            assignee_ids = [assignee_ids]
        for uid in assignee_ids:
            try:
                import uuid
                u_uuid = uuid.UUID(str(uid)) if not isinstance(uid, uuid.UUID) else uid
            except (ValueError, TypeError):
                continue
            profile = db.session.get(Profile, u_uuid)
            if profile:
                mem = Membership.query.filter_by(user_id=profile.id, organization_id=g.org.id).first()
                if mem or profile.org_id == g.org.id:
                    project.assignees.append(profile)
                
    db.session.commit()
    return jsonify({'success': True, 'message': 'Project updated successfully'})

@projects_bp.route('/<uuid:project_id>', methods=['DELETE'])
def delete_project(project_id):
    project = Project.query.get_or_404(project_id)
    if project.organization_id != g.org.id:
        from flask import abort
        abort(403)
        
    db.session.delete(project)
    db.session.commit()
    return jsonify({'success': True, 'message': 'Project deleted'})
