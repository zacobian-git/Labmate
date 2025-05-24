from app import app, db
from sqlalchemy import text

with app.app_context():
    db.create_all()
    # --- Begin migration for new user columns ---
    conn = db.engine.connect()
    columns_to_add = [
        ("phone", "TEXT"),
        ("department", "TEXT"),
        ("designation", "TEXT"),
        ("bio", "TEXT")
    ]
    # Get existing columns
    existing_columns = set()
    result = conn.execute(text("PRAGMA table_info(user);"))
    for row in result:
        existing_columns.add(row[1])
    # Add missing columns
    for col, col_type in columns_to_add:
        if col not in existing_columns:
            conn.execute(text(f"ALTER TABLE user ADD COLUMN {col} {col_type};"))
            print(f"Added column '{col}' to user table.")
    conn.close()
    print("Database schema updated successfully!")
