import sqlite3
import os

def analyze_database(db_path):
    """Analyze SQLite database structure and check for issues"""
    print(f"Analyzing database: {db_path}")
    print("-" * 80)
    
    # Connect to the database
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    # Get all tables
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = [table[0] for table in cursor.fetchall()]
    print(f"Found {len(tables)} tables: {', '.join(tables)}")
    print("-" * 80)
    
    # Check each table structure
    for table in tables:
        print(f"\nTable: {table}")
        
        # Get table schema
        cursor.execute(f"PRAGMA table_info({table})")
        columns = cursor.fetchall()
        print(f"Columns: {len(columns)}")
        for col in columns:
            col_id, name, type_, notnull, default_value, pk = col
            print(f"  - {name}: {type_} {'NOT NULL' if notnull else 'NULL'} {'PRIMARY KEY' if pk else ''}")
        
        # Check foreign keys
        cursor.execute(f"PRAGMA foreign_key_list({table})")
        foreign_keys = cursor.fetchall()
        if foreign_keys:
            print(f"Foreign Keys: {len(foreign_keys)}")
            for fk in foreign_keys:
                id_, seq, table_name, from_, to_, on_update, on_delete, match = fk
                print(f"  - {from_} -> {table_name}({to_})")
        
        # Check indexes
        cursor.execute(f"PRAGMA index_list({table})")
        indexes = cursor.fetchall()
        if indexes:
            print(f"Indexes: {len(indexes)}")
            for idx in indexes:
                if len(idx) == 3:
                    seq, name, unique = idx
                else:
                    # Handle case where index info has different format
                    name = idx[1]
                    unique = False
                cursor.execute(f"PRAGMA index_info({name})")
                index_info = cursor.fetchall()
                columns = [info[2] for info in index_info]
                print(f"  - {name}: {'UNIQUE ' if unique else ''}({', '.join(columns)})")
        
        # Check row count
        cursor.execute(f"SELECT COUNT(*) FROM {table}")
        row_count = cursor.fetchone()[0]
        print(f"Row count: {row_count}")
    
    # Check for potential issues
    print("\n" + "-" * 80)
    print("Checking for potential issues:")
    
    # Check if foreign keys are enabled
    cursor.execute("PRAGMA foreign_keys")
    fk_enabled = cursor.fetchone()[0]
    print(f"Foreign keys {'ENABLED' if fk_enabled else 'DISABLED'}")
    
    # Check for missing indexes on foreign keys
    missing_indexes = []
    for table in tables:
        cursor.execute(f"PRAGMA foreign_key_list({table})")
        foreign_keys = cursor.fetchall()
        for fk in foreign_keys:
            id_, seq, table_name, from_, to_, on_update, on_delete, match = fk
            # Check if there's an index on this foreign key column
            cursor.execute(f"PRAGMA index_list({table})")
            indexes = cursor.fetchall()
            has_index = False
            for idx in indexes:
                if len(idx) == 3:
                    seq, name, unique = idx
                else:
                    # Handle case where index info has different format
                    name = idx[1]
                    unique = False
                cursor.execute(f"PRAGMA index_info({name})")
                index_info = cursor.fetchall()
                columns = [info[2] for info in index_info]
                if from_ in columns:
                    has_index = True
                    break
            if not has_index:
                missing_indexes.append((table, from_, table_name, to_))
    
    if missing_indexes:
        print("\nMissing indexes on foreign keys:")
        for table, from_, ref_table, to_ in missing_indexes:
            print(f"  - {table}.{from_} -> {ref_table}.{to_}")
    else:
        print("\nNo missing indexes on foreign keys found.")
    
    # Check for inconsistent foreign key relationships
    inconsistent_fks = []
    for table in tables:
        cursor.execute(f"PRAGMA foreign_key_list({table})")
        foreign_keys = cursor.fetchall()
        for fk in foreign_keys:
            id_, seq, ref_table, from_, to_, on_update, on_delete, match = fk
            # Check if the referenced table and column exist
            try:
                cursor.execute(f"SELECT {to_} FROM {ref_table} LIMIT 1")
            except sqlite3.OperationalError:
                inconsistent_fks.append((table, from_, ref_table, to_, "Referenced column not found"))
                continue
            
            # Check for orphaned foreign keys
            try:
                query = f"""
                SELECT COUNT(*) FROM {table} t 
                LEFT JOIN {ref_table} r ON t.{from_} = r.{to_} 
                WHERE t.{from_} IS NOT NULL AND r.{to_} IS NULL
                """
                cursor.execute(query)
                orphaned = cursor.fetchone()[0]
                if orphaned > 0:
                    inconsistent_fks.append((table, from_, ref_table, to_, f"{orphaned} orphaned references"))
            except sqlite3.OperationalError as e:
                inconsistent_fks.append((table, from_, ref_table, to_, f"Error checking: {str(e)}"))
    
    if inconsistent_fks:
        print("\nInconsistent foreign key relationships:")
        for table, from_, ref_table, to_, reason in inconsistent_fks:
            print(f"  - {table}.{from_} -> {ref_table}.{to_}: {reason}")
    else:
        print("\nNo inconsistent foreign key relationships found.")
    
    # Check for tables without primary keys
    tables_without_pk = []
    for table in tables:
        cursor.execute(f"PRAGMA table_info({table})")
        columns = cursor.fetchall()
        has_pk = False
        for col in columns:
            if col[5]:  # Primary key flag
                has_pk = True
                break
        if not has_pk:
            tables_without_pk.append(table)
    
    if tables_without_pk:
        print("\nTables without primary keys:")
        for table in tables_without_pk:
            print(f"  - {table}")
    else:
        print("\nAll tables have primary keys.")
    
    # Close connection
    conn.close()
    print("\nAnalysis complete.")

if __name__ == "__main__":
    db_path = "instance/lab_inventory.db"
    if os.path.exists(db_path):
        analyze_database(db_path)
    else:
        print(f"Database file not found: {db_path}")