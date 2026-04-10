"""
WSGI entry point for production (Gunicorn / Render / uWSGI).
"""
from app import create_app

application = create_app('production')
app = application          # alias — some hosts look for 'app'
