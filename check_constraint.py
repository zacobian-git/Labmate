from app import create_app, db
from sqlalchemy import text

app = create_app('development')
with app.app_context():
    result = db.session.execute(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'new_item_requests_status_check';")).scalar()
    print("CONSTRAINT:", result)
