"""
Root entry point — kept thin so `flask run` and direct `python app.py` both work.
The real application factory lives in app/__init__.py.
"""
import os
from app import create_app

# Create the Flask app instance (local development; production uses wsgi.py)
app = create_app(os.environ.get('FLASK_ENV', 'development'))

# For backwards compatibility
flask_app = app

if __name__ == '__main__':
    # Local development only. The debugger allows running code, so it is never
    # exposed beyond this machine unless HOST is set on purpose.
    app.run(debug=os.environ.get('FLASK_ENV', 'development') == 'development',
            host=os.environ.get('HOST', '127.0.0.1'), port=int(os.environ.get('PORT', 5000)))
