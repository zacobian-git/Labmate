"""
Root entry point — kept thin so `flask run` and direct `python app.py` both work.
The real application factory lives in app/__init__.py.
"""
import os
from app import create_app

# Create the Flask app instance for Gunicorn
app = create_app(os.environ.get('FLASK_ENV', 'development'))

# For backwards compatibility
flask_app = app

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
