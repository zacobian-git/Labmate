"""
Real-time push notification broker using Server-Sent Events (SSE).
"""
import json
import logging
import queue
import threading
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from markupsafe import Markup

logger = logging.getLogger(__name__)


class NotificationBroker:
    """Thread-safe broker managing client queues for SSE real-time push."""

    def __init__(self):
        self._lock = threading.Lock()
        # Map: org_id -> dict of (user_id, client_id) -> (queue.Queue, role)
        self._listeners: Dict[str, Dict[str, Any]] = {}

    def subscribe(self, org_id: str, user_id: str, client_id: str, role: str) -> queue.Queue:
        """Subscribe a connected user client to the event stream."""
        q = queue.Queue(maxsize=100)
        with self._lock:
            if org_id not in self._listeners:
                self._listeners[org_id] = {}
            self._listeners[org_id][client_id] = {
                'queue': q,
                'user_id': str(user_id),
                'role': role
            }
        logger.debug("Subscribed client %s for user %s (org: %s, role: %s)", client_id, user_id, org_id, role)
        return q

    def unsubscribe(self, org_id: str, client_id: str):
        """Unsubscribe a client upon disconnect."""
        with self._lock:
            if org_id in self._listeners:
                self._listeners[org_id].pop(client_id, None)
                if not self._listeners[org_id]:
                    del self._listeners[org_id]
        logger.debug("Unsubscribed client %s (org: %s)", client_id, org_id)

    def publish(self, org_id: str, payload: Dict[str, Any],
                target_user_ids: Optional[List[str]] = None,
                target_roles: Optional[List[str]] = None):
        """
        Publish a notification event to matching subscribers in an organization.
        
        :param org_id: Organization ID (UUID str)
        :param payload: Dict with notification data (message, url, type, time)
        :param target_user_ids: If provided, only send to these user IDs (as strings)
        :param target_roles: If provided, only send to users with these roles
        """
        org_id_str = str(org_id)
        target_users = set(str(u) for u in target_user_ids) if target_user_ids else None
        target_role_set = set(target_roles) if target_roles else None

        # Format message as JSON string
        event_data = json.dumps(payload)
        sse_message = f"data: {event_data}\n\n"

        with self._lock:
            clients = list(self._listeners.get(org_id_str, {}).values())

        dispatched = 0
        for client in clients:
            user_match = True if target_users is None else (client['user_id'] in target_users)
            role_match = True if target_role_set is None else (client['role'] in target_role_set)

            if user_match and role_match:
                try:
                    client['queue'].put_nowait(sse_message)
                    dispatched += 1
                except queue.Full:
                    logger.warning("Queue full for client %s, dropping event", client['user_id'])

        logger.info("Published push notification in org %s to %d clients: %s", org_id_str, dispatched, payload.get('type'))


# Global broker singleton
broker = NotificationBroker()


# ── High-level Push Notification Helpers ─────────────────────────────────────

def push_new_request(item_request):
    """Push event when a new item request is submitted (broadcast to admins/managers)."""
    try:
        requester_name = item_request.requester_profile.full_name if item_request.requester_profile else 'A user'
        now = datetime.now(timezone.utc)
        payload = {
            'message': f'New item request: <strong>{item_request.item_name}</strong> by {requester_name}',
            'url': f'/requests/view/{item_request.id}',
            'time': now.strftime('%b %d, %H:%M'),
            'type': 'request'
        }
        broker.publish(
            org_id=str(item_request.organization_id),
            payload=payload,
            target_roles=['admin']
        )
    except Exception as e:
        logger.error("Failed to push new request notification: %s", e)


def push_status_change(item_request, new_status: str):
    """Push event when request status changes (targeted to requester)."""
    try:
        now = datetime.now(timezone.utc)
        status_types = {
            'approved': ('approved', f'Your request <strong>{item_request.item_name}</strong> was approved'),
            'denied':   ('denied',   f'Your request <strong>{item_request.item_name}</strong> was denied'),
            'received': ('received', f'Your request <strong>{item_request.item_name}</strong> has been received'),
            'ordered':  ('request',  f'Your request <strong>{item_request.item_name}</strong> has been ordered'),
        }
        notif_type, message = status_types.get(new_status, ('request', f'Your request status updated to {new_status}'))
        payload = {
            'message': message,
            'url': f'/requests/view/{item_request.id}',
            'time': now.strftime('%b %d, %H:%M'),
            'type': notif_type
        }
        broker.publish(
            org_id=str(item_request.organization_id),
            payload=payload,
            target_user_ids=[str(item_request.requester_id)]
        )
    except Exception as e:
        logger.error("Failed to push status change notification: %s", e)


def push_low_stock(item):
    """Push event when inventory drops below min stock level."""
    try:
        now = datetime.now(timezone.utc)
        payload = {
            # InventoryItem has no `unit` column; reading it raised and the
            # alert was silently dropped. Name is escaped: it is user input.
            'message': str(Markup('Low stock: <strong>{}</strong> ({} left)').format(
                item.item_name, f'{Decimal(str(item.quantity or 0)).normalize():f}')),
            'url': '/inventory/low-stock',
            'time': now.strftime('%b %d, %H:%M'),
            'type': 'low_stock'
        }
        broker.publish(
            org_id=str(item.organization_id),
            payload=payload,
            target_roles=['admin', 'user']
        )
    except Exception as e:
        logger.error("Failed to push low stock notification: %s", e)


def push_po_sent(po):
    """Push event when a purchase order is submitted/sent."""
    try:
        now = datetime.now(timezone.utc)
        payload = {
            'message': f'Purchase Order <strong>{po.po_number}</strong> has been sent to supplier',
            'url': f'/purchasing/purchase-orders/view/{po.id}',
            'time': now.strftime('%b %d, %H:%M'),
            'type': 'request'
        }
        broker.publish(
            org_id=str(po.organization_id),
            payload=payload,
            target_roles=['admin']
        )
    except Exception as e:
        logger.error("Failed to push PO sent notification: %s", e)
