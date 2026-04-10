"""
Root entry point — kept thin so `flask run` and direct `python app.py` both work.
The real application factory lives in app/__init__.py.
"""
import os
from app import create_app

flask_app = create_app(os.environ.get('FLASK_ENV', 'development'))

if __name__ == '__main__':
    flask_app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
