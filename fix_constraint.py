from app import create_app, db
from sqlalchemy import text

app = create_app('development')
with app.app_context():
    db.session.execute(text("ALTER TABLE new_item_requests DROP CONSTRAINT new_item_requests_status_check;"))
    db.session.execute(text("ALTER TABLE new_item_requests ADD CONSTRAINT new_item_requests_status_check CHECK (status IN ('new', 'approved', 'ordered', 'received', 'denied', 'completed'));"))
    db.session.commit()
    print("Constraint updated!")
