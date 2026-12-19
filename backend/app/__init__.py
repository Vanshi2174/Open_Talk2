import os
import re
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from flask_sock import Sock
from werkzeug.middleware.proxy_fix import ProxyFix

from app.auth.csrf import check_csrf
from app.auth.routes import auth_bp
from app.config import Config
from app.models.base import db
from app.models.session import PracticeSession  # noqa: F401
from app.models.trainer_session import TrainerSession  # noqa: F401
from app.routes.health import health_bp
from app.routes.sessions import sessions_bp
from app.routes.trainer import register_trainer_websocket, trainer_bp


def create_app(config_object: type[Config] | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(config_object or Config)

    # Trust reverse proxy headers (Railway, Render, Nginx, etc.) for HTTPS/Host
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)  # type: ignore[method-assign]

    # Initialize extensions
    db.init_app(app)
    sock = Sock(app)

    allowed_origins = list(
        set(
            app.config.get("ALLOWED_ORIGINS", [])
            + [o.strip() for o in app.config.get("FRONTEND_ORIGIN", "").split(",") if o.strip()]
        )
    )
    railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
    if railway_domain:
        origin_url = f"https://{railway_domain}"
        if origin_url not in allowed_origins:
            allowed_origins.append(origin_url)

    if app.debug or os.getenv("FLASK_ENV") == "development" or app.config.get("ENV") == "development":
        allowed_origins.append(re.compile(r"^https?://(localhost|127\.0\.0\.1|.*\.loca\.lt|.*\.ngrok.*)(:\d+)?$"))

    CORS(
        app,
        origins=allowed_origins,
        supports_credentials=True,
    )

    # CSRF protection
    @app.before_request
    def handle_csrf():
        return check_csrf()

    # Blueprints
    app.register_blueprint(health_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(sessions_bp)
    app.register_blueprint(trainer_bp)

    # Register WebSocket handler
    register_trainer_websocket(sock, app)

    # Create tables
    with app.app_context():
        db.create_all()

    # Serve built React/Vite SPA when present (single-origin production deploy)
    frontend_dist = Path(app.config.get("FRONTEND_DIST_DIR", ""))

    @app.get("/")
    def serve_root():
        index_file = frontend_dist / "index.html"
        if index_file.is_file():
            return send_from_directory(frontend_dist, "index.html")
        return jsonify({"status": "ok", "service": "open-talk-api"}), 200

    @app.get("/<path:path>")
    def serve_spa(path: str):
        if path == "api" or path.startswith("api/"):
            return jsonify({"error": "not_found", "message": "Resource not found."}), 404
        if frontend_dist.is_dir():
            dist_root = frontend_dist.resolve()
            candidate = (dist_root / path).resolve()
            try:
                candidate.relative_to(dist_root)
            except ValueError:
                return jsonify({"error": "not_found", "message": "Resource not found."}), 404
            if candidate.is_file():
                return send_from_directory(dist_root, path)
            index_file = dist_root / "index.html"
            if index_file.is_file():
                return send_from_directory(dist_root, "index.html")
        return jsonify({"error": "not_found", "message": "Resource not found."}), 404

    @app.errorhandler(400)
    def bad_request(error):
        message = getattr(error, "description", "Bad request.")
        return jsonify({"error": "bad_request", "message": message}), 400

    @app.errorhandler(401)
    def unauthorized(error):
        message = getattr(error, "description", "Unauthorized.")
        return jsonify({"error": "unauthorized", "message": message}), 401

    @app.errorhandler(403)
    def forbidden(error):
        message = getattr(error, "description", "Forbidden.")
        return jsonify({"error": "forbidden", "message": message}), 403

    @app.errorhandler(404)
    def not_found(_error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "not_found", "message": "Resource not found."}), 404
        index_file = frontend_dist / "index.html"
        if index_file.is_file():
            return send_from_directory(frontend_dist, "index.html")
        return jsonify({"error": "not_found", "message": "Resource not found."}), 404

    @app.errorhandler(405)
    def method_not_allowed(_error):
        return jsonify(
            {"error": "method_not_allowed", "message": "Method not allowed."}
        ), 405

    @app.errorhandler(500)
    def server_error(_error):
        db.session.rollback()
        return jsonify(
            {"error": "server_error", "message": "An unexpected error occurred."}
        ), 500

    return app
