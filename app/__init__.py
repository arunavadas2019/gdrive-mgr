"""Google Drive App Module and Flask Application Factory."""

import os
from flask import Flask, jsonify, request

import config


def create_app() -> Flask:
    """Create and configure the Flask application instance."""
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    app = Flask(
        __name__,
        template_folder=os.path.join(root_dir, 'templates'),
        static_folder=os.path.join(root_dir, 'static'),
    )
    app.secret_key = os.environ.get('FLASK_SECRET_KEY') or os.urandom(24)

    os.makedirs(config.DOWNLOADS_ROOT, exist_ok=True)

    from app.routes import bp as main_bp
    app.register_blueprint(main_bp)

    @app.errorhandler(404)
    def not_found(error):
        if request.path.startswith('/api/'):
            return jsonify({'error': 'Not found'}), 404
        return 'Not found', 404

    @app.errorhandler(500)
    def internal_error(error):
        if request.path.startswith('/api/'):
            return jsonify({'error': 'Internal server error'}), 500
        return 'Internal server error', 500

    return app
