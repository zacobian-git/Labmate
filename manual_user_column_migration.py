import sqlite3

DB_PATH = 'instance/lab_inventory.db'
COLUMNS = [
    ("phone", "TEXT"),
    ("department", "TEXT"),
    ("designation", "TEXT"),
    ("bio", "TEXT")
]

def add_missing_columns():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(user);")
    existing = {row[1] for row in cursor.fetchall()}
    for col, col_type in COLUMNS:
        if col not in existing:
            print(f"Adding column {col} to user table...")
            cursor.execute(f"ALTER TABLE user ADD COLUMN {col} {col_type};")
    conn.commit()
    conn.close()
    print("Migration complete.")

if __name__ == "__main__":
    add_missing_columns()
