"""
Audit Logging Service for GxP Compliance.
Listens to SQLAlchemy events and reliably creates an entry in AuditLog for tracked operations.
"""
import json
from flask import request
from app.auth import current_user
from sqlalchemy import event
from sqlalchemy.orm import object_session
from app.extensions import db
from app.models import AuditLog, InventoryItem, PurchaseRecord, Bill, StockTransaction, Equipment

# Models to track automatically
TRACKED_MODELS = (InventoryItem, PurchaseRecord, Bill, StockTransaction, Equipment)

def _get_user_id():
    try:
        if current_user and current_user.is_authenticated:
            return current_user.id
    except RuntimeError:
        pass
    return None

def _get_ip():
    try:
        if request:
            return request.remote_addr
    except RuntimeError:
        pass
    return '127.0.0.1'

def log_audit_event(mapper, connection, target, action):
    # Avoid logging AuditLog itself or models outside the tracker
    if not isinstance(target, TRACKED_MODELS):
        return

    session = object_session(target)
    if not session:
        return

    from sqlalchemy.orm.attributes import get_history
    changes = {}
    if action == 'UPDATE':
        # Get history of changes
        for attr in mapper.column_attrs:
            hist = get_history(target, attr.key)
            if hist.has_changes():
                # For basic scalar columns
                old_val = hist.deleted[0] if hist.deleted else None
                new_val = hist.added[0] if hist.added else None
                changes[attr.key] = {'old': str(old_val), 'new': str(new_val)}
    
    elif action == 'INSERT':
        for attr in mapper.column_attrs:
            val = getattr(target, attr.key, None)
            if val is not None:
                changes[attr.key] = {'new': str(val)}
                
    elif action == 'DELETE':
        for attr in mapper.column_attrs:
            val = getattr(target, attr.key, None)
            if val is not None:
                changes[attr.key] = {'old': str(val)}

    if not changes and action == 'UPDATE':
        return # No actual columns were changed

    target_id_val = getattr(target, 'id', None)
    
    # Needs to be wrapped in its own execution context to avoid recursive flush problems
    connection.execute(
        AuditLog.__table__.insert(),
        {
            'user_id': _get_user_id(),
            'organization_id': getattr(target, 'organization_id', None),
            'action': action,
            'table_name': target.__class__.__name__,
            'record_id': str(target_id_val) if target_id_val else None,
            'new_data': json.dumps(changes),
            'ip_address': _get_ip()
        }
    )

def _after_insert(mapper, connection, target):
    log_audit_event(mapper, connection, target, 'INSERT')

def _after_update(mapper, connection, target):
    log_audit_event(mapper, connection, target, 'UPDATE')

def _after_delete(mapper, connection, target):
    log_audit_event(mapper, connection, target, 'DELETE')

def init_audit_hooks():
    for model in TRACKED_MODELS:
        event.listen(model, 'after_insert', _after_insert)
        event.listen(model, 'after_update', _after_update)
        event.listen(model, 'after_delete', _after_delete)
