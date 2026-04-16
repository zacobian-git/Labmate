#!/usr/bin/env python
"""Check database schema"""
import psycopg2
import os
from dotenv import load_dotenv

load_dotenv()
conn = psycopg2.connect(os.getenv('DATABASE_URL'))
cur = conn.cursor()

# Check inventory_items columns
query = """
SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_name = 'inventory_items'
ORDER BY ordinal_position
"""

cur.execute(query)

print('inventory_items columns:')
print('=' * 60)
cols = cur.fetchall()
for col in cols:
    nullable = 'NULL' if col[2] == 'YES' else 'NOT NULL'
    print(f'{col[0]:25} {col[1]:15} {nullable}')

print(f'\nTotal columns: {len(cols)}')
conn.close()
