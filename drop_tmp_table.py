from sqlalchemy import create_engine, text
import os

# List both possible database paths
DB_PATHS = [
    'lab_inventory.db',
    os.path.join('instance', 'lab_inventory.db'),
]

def drop_tmp_table():
    for db_path in DB_PATHS:
        if os.path.exists(db_path):
            print(f"Checking {db_path}...")
            engine = create_engine(f'sqlite:///{db_path}')
            with engine.connect() as conn:
                conn.execute(text('DROP TABLE IF EXISTS _alembic_tmp_bill'))
                print(f'Dropped _alembic_tmp_bill in {db_path} if it existed.')
        else:
            print(f"{db_path} does not exist.")

if __name__ == '__main__':
    drop_tmp_table()
