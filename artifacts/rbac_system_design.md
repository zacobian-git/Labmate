# Robust Role-Based Access Control (RBAC) for Flask

Building a production-grade RBAC system requires separating the concepts of **Roles** (what a user is) and **Permissions** (what a user can do). Below is a complete, scalable design utilizing Flask, SQLAlchemy, and Flask-Login.

## 1. System Architecture

Instead of hardcoding route logic (e.g., `if user.role == 'admin'`), we use a bitset or relational permission mapping. For this design, I've opted for a **Permission Flag (Bitmask) mapping** as it's highly scalable, extremely fast in memory/DB queries, and simplifies decorators.

### **Permission Hierarchy**
```python
class Permission:
    READ_INVENTORY      = 1   # 0b00000001
    CREATE_PO           = 2   # 0b00000010
    MANAGE_INSTRUMENTS  = 4   # 0b00000100
    ACCESS_BILLING      = 8   # 0b00001000
    MANAGE_USERS        = 16  # 0b00010000
    ADMIN               = 32  # 0b00100000
```

### **Role Definitions**
*   **Viewer**: `READ_INVENTORY`
*   **Staff**: `READ_INVENTORY | CREATE_PO | MANAGE_INSTRUMENTS`
*   **Lab Manager**: `Staff + ACCESS_BILLING`
*   **Admin**: `Lab Manager + MANAGE_USERS + ADMIN`

---

## 2. Implementation: Database Models (`models.py`)

```python
from flask_login import UserMixin
from app.extensions import db

class Permission:
    READ_INVENTORY     = 1
    CREATE_PO          = 2
    MANAGE_INSTRUMENTS = 4
    ACCESS_BILLING     = 8
    MANAGE_USERS       = 16
    ADMIN              = 32

class Role(db.Model):
    __tablename__ = 'roles'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(64), unique=True, nullable=False)
    default = db.Column(db.Boolean, default=False, index=True)
    permissions = db.Column(db.Integer, nullable=False, default=0)
    
    users = db.relationship('User', backref='role', lazy='dynamic')

    @staticmethod
    def insert_roles():
        """Idempotent function to seed roles into the database."""
        roles = {
            'Viewer': [Permission.READ_INVENTORY],
            'Staff': [Permission.READ_INVENTORY, 
                      Permission.CREATE_PO, 
                      Permission.MANAGE_INSTRUMENTS],
            'Lab Manager': [Permission.READ_INVENTORY, 
                            Permission.CREATE_PO, 
                            Permission.MANAGE_INSTRUMENTS, 
                            Permission.ACCESS_BILLING],
            'Admin': [Permission.READ_INVENTORY, 
                      Permission.CREATE_PO, 
                      Permission.MANAGE_INSTRUMENTS, 
                      Permission.ACCESS_BILLING, 
                      Permission.MANAGE_USERS, 
                      Permission.ADMIN]
        }
        
        for r_name, permissions in roles.items():
            role = Role.query.filter_by(name=r_name).first()
            if role is None:
                role = Role(name=r_name)
            
            role.permissions = sum(permissions) # Combine bitwise flags using sum
            role.default = (r_name == 'Viewer') # Default role
            db.session.add(role)
        db.session.commit()

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    role_id = db.Column(db.Integer, db.ForeignKey('roles.id'))
    
    def __init__(self, **kwargs):
        super(User, self).__init__(**kwargs)
        if self.role is None:
            # Assign default role if none specified
            self.role = Role.query.filter_by(default=True).first()

    def can(self, perm):
        """Check if user has a specific permission."""
        return self.role is not None and (self.role.permissions & perm) == perm

    def is_admin(self):
        return self.can(Permission.ADMIN)
```

---

## 3. Implementation: RBAC Decorators (`decorators.py`)

These modular decorators will enforce granular access control at the route level. By relying on Flask-Login's `current_user`, we can seamlessly integrate authentication and authorization.

```python
from functools import wraps
from flask import abort
from flask_login import current_user
from app.models import Permission

def permission_required(permission):
    """
    Decorator to restrict access to users with a specific permission flag.
    Throws a 403 Forbidden if access is denied.
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(401) # Unauthorized
            if not current_user.can(permission):
                abort(403) # Forbidden
            return f(*args, **kwargs)
        return decorated_function
    return decorator

# Convenience decorators
def admin_required(f):
    return permission_required(Permission.ADMIN)(f)

def billing_access_required(f):
    return permission_required(Permission.ACCESS_BILLING)(f)
```

---

## 4. Implementation: Protecting Routes (`views.py`)

Using Blueprints, you can now aggressively secure your endpoints with high readability.

```python
from flask import Blueprint, render_template
from flask_login import login_required
from app.decorators import permission_required, admin_required
from app.models import Permission

inventory_bp = Blueprint('inventory', __name__)
admin_bp = Blueprint('admin', __name__)

# ----------------- INVENTORY ROUTES ----------------- #

@inventory_bp.route('/inventory')
@login_required
@permission_required(Permission.READ_INVENTORY)
def view_inventory():
    """All authenticated roles can reach this."""
    return render_template('inventory.html')

@inventory_bp.route('/instruments/add', methods=['POST'])
@login_required
@permission_required(Permission.MANAGE_INSTRUMENTS)
def add_instrument():
    """Only Staff, Lab Managers, and Admins can reach this."""
    # Logic to add instrument...
    return "Instrument Added"

# ----------------- BILLING & REPORTS ----------------- #

@inventory_bp.route('/billing/reports')
@login_required
@permission_required(Permission.ACCESS_BILLING)
def financial_reports():
    """Only Lab Managers and Admins can reach this (Staff/Viewers get 403)."""
    return render_template('billing_reports.html')

# ----------------- ADMIN ROUTES ----------------- #

@admin_bp.route('/users/manage')
@login_required
@admin_required
def manage_users():
    """STRICT: Only the Admin can access user management."""
    return render_template('admin/users.html')

```

---

## 5. UI Integration / Template Level

You can also expose user permission checks into your Jinja2 templates via Flask's context processors or just accessing `current_user` directly to dynamically hide UI elements that a user does minimal permissions for.

```html
<!-- Inside base.html or a sidebar component -->
<nav>
    <a href="/inventory">View Inventory</a>
    
    {% if current_user.can(Permission.CREATE_PO) %}
        <a href="/po/create">Create Purchase Order</a>
    {% endif %}
    
    {% if current_user.can(Permission.ACCESS_BILLING) %}
        <a href="/billing/reports">Financial Reports</a>
    {% endif %}

    {% if current_user.is_admin() %}
        <a href="/users/manage">Manage Users</a>
    {% endif %}
</nav>
```

To make the `Permission` enum available globally in Jinja templates so you don't have to pass it into every rendered view, register it in your application factory:

```python
# app/__init__.py
from app.models import Permission

def create_app():
    # ...
    @app.context_processor
    def inject_permissions():
        return dict(Permission=Permission)
    # ...
```

---

## Technical Summary of this Architecture

1. **Efficiency**: Checking permissions utilizes a highly-optimized bitwise `AND` operation (`target.permissions & flag == flag`). Instead of complex expensive database `JOINs` checking multiple capability tables per request, the integer check takes microseconds.
2. **Dynamic Modification**: An Admin can modify the `permissions` integer on the `roles` table during application runtime, and all Users tied to that Role are instantly updated without restarting the server.
3. **Clean Code**: Routes maintain single responsibility and business logic isn't cluttered with `if user.role == 'X'`. You abstract authorization to `@permission_required`.
4. **Scalability**: Want to add a new `APPROVE_BUDGET = 64` permission? Just add it to the Enum, add it to the admin/lab manager role masks via sum, and tag the appropriate routes.
