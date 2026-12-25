import os
import secrets
import tempfile
from datetime import timedelta
from pathlib import Path

import click
from dotenv import load_dotenv
from flask import Flask, g, jsonify, request, session, url_for
from flask_login import LoginManager, current_user
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect, generate_csrf
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError, SQLAlchemyError, TimeoutError as DatabaseTimeoutError
from werkzeug.exceptions import HTTPException

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "web.login"
migrate = Migrate()
csrf = CSRFProtect()


def create_app(test_config=None):
    load_dotenv()
    serverless = os.getenv("VERCEL") == "1"
    paths = {"instance_path": str(Path(tempfile.gettempdir()) / "workforce-hrms")} if serverless else {}
    app = Flask(__name__, instance_relative_config=True, **paths)
    secret = os.getenv("SECRET_KEY")
    if not secret and not test_config:
        raise RuntimeError("Set a strong SECRET_KEY and your MySQL DATABASE_URL in .env before starting WorkForce.")
    app.config.update(
        SECRET_KEY=secret or secrets.token_hex(32),
        SQLALCHEMY_DATABASE_URI=os.getenv("DATABASE_URL"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "true" if serverless else "false").lower() == "true",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=4 * 1024 * 1024 + 64 * 1024,
        MEDIA_STORAGE_BACKEND=os.getenv("MEDIA_STORAGE_BACKEND", "filesystem"),
        MEDIA_ROOT=os.getenv("MEDIA_ROOT") or str(Path(app.instance_path) / "media"),
        MEDIA_S3_BUCKET=os.getenv("MEDIA_S3_BUCKET", ""),
        MEDIA_S3_ENDPOINT_URL=os.getenv("MEDIA_S3_ENDPOINT_URL", ""),
        MEDIA_S3_REGION=os.getenv("MEDIA_S3_REGION", ""),
        MEDIA_S3_PREFIX=os.getenv("MEDIA_S3_PREFIX", "workforce/photos"),
        BLOB_READ_WRITE_TOKEN=os.getenv("BLOB_READ_WRITE_TOKEN", ""),
        BLOB_STORE_ID=os.getenv("BLOB_STORE_ID", ""),
        MEDIA_BLOB_PREFIX=os.getenv("MEDIA_BLOB_PREFIX", "workforce/photos"),
        DATABASE_REQUIRE_TLS=serverless or os.getenv("DATABASE_REQUIRE_TLS", "false").lower() == "true",
        DATABASE_SSL_CA_PEM=os.getenv("DATABASE_SSL_CA_PEM", ""),
        QR_EXPIRY_SECONDS=int(os.getenv("QR_EXPIRY_SECONDS", "300")),
        SCAN_COOLDOWN_SECONDS=int(os.getenv("SCAN_COOLDOWN_SECONDS", "60")),
        QR_BASE_URL=os.getenv("QR_BASE_URL", ""),
        REALTIME_HEARTBEAT_SECONDS=3,
        REALTIME_STREAM_SECONDS=30,
        REALTIME_TRANSPORT="poll" if serverless else "sse",
    )
    if test_config:
        app.config.update(test_config)
    for name in ("QR_EXPIRY_SECONDS", "SCAN_COOLDOWN_SECONDS"):
        if not isinstance(app.config[name], int) or isinstance(app.config[name], bool) or app.config[name] < 1:
            raise RuntimeError(f"{name} must be a positive number of seconds.")
    if not app.testing:
        if not (app.config["SQLALCHEMY_DATABASE_URI"] or "").startswith("mysql+pymysql://"):
            raise RuntimeError("Configure a MySQL DATABASE_URL in .env before starting WorkForce.")
        if secret == "replace-with-a-long-random-secret" or len(secret or "") < 32:
            raise RuntimeError("SECRET_KEY must be a random value of at least 32 characters.")
        if serverless:
            from .deployment import validate_serverless
            validate_serverless(app.config)
    if (app.config["SQLALCHEMY_DATABASE_URI"] or "").startswith("mysql+pymysql://"):
        engine_options = dict(app.config["SQLALCHEMY_ENGINE_OPTIONS"])
        engine_options.setdefault("pool_recycle", 1800)
        engine_options.setdefault("pool_timeout", 5)
        # The employee row lock serializes writes. Subsequent reads must see
        # commits made before that lock was acquired, including queued requests.
        engine_options.setdefault("isolation_level", "READ COMMITTED")
        connection_options = dict(engine_options.get("connect_args", {}))
        connection_options.setdefault("connect_timeout", 5)
        connection_options.setdefault("read_timeout", 10)
        connection_options.setdefault("write_timeout", 10)
        if app.config["DATABASE_REQUIRE_TLS"]:
            from .deployment import mysql_tls_context
            connection_options["ssl"] = mysql_tls_context(app.config["DATABASE_SSL_CA_PEM"])
        if serverless and not app.testing:
            engine_options.setdefault("pool_size", 2)
            engine_options.setdefault("max_overflow", 1)
        engine_options["connect_args"] = connection_options
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = engine_options
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    db.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)
    csrf.init_app(app)
    from .realtime import ChangeBroker
    app.extensions["workforce_realtime"] = ChangeBroker()

    from .models import User
    from .routes import web
    from .services import local_date, local_time
    app.register_blueprint(web)
    from .workflows import workflows
    app.register_blueprint(workflows)
    from .backup import register_backup_commands
    register_backup_commands(app)
    from .media import register_media
    register_media(app)
    from .sample_data import register_sample_commands
    register_sample_commands(app)
    from .local_setup import register_local_setup
    register_local_setup(app)

    @login_manager.user_loader
    def load_user(user_id):
        # Flask-Login also loads users while building template context. Once a
        # connection failure is known, render the retry page without another
        # lookup; the signed session remains intact for the next request.
        if getattr(g, "database_unavailable", False) or getattr(g, "rendering_error", False):
            return None
        user = db.session.get(User, int(user_id))
        return user if user and user.active else None

    @login_manager.unauthorized_handler
    def unauthorized():
        if request.path.startswith("/api/"):
            return jsonify(error="Please sign in again."), 401
        from flask import redirect, url_for
        return redirect(url_for("web.login"))

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.path.startswith(("/verify/", "/api/phone/")):
            # Keep signed QR paths out of referrers while supplying the origin
            # required by Flask-WTF's strict HTTPS CSRF checks on phone POSTs.
            response.headers["Referrer-Policy"] = "strict-origin"
            response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; font-src 'self'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        )
        # Static assets must remain available even if a signed-in user's database
        # connection fails. Checking current_user here would trigger another query.
        if request.endpoint != "static" or response.status_code >= 400:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(OperationalError)
    @app.errorhandler(InterfaceError)
    @app.errorhandler(DatabaseTimeoutError)
    def database_unavailable(error):
        g.database_unavailable = True
        try:
            db.session.rollback()
        except SQLAlchemyError:
            db.session.remove()
        original = getattr(error, "orig", None)
        arguments = getattr(original, "args", ())
        code = arguments[0] if arguments and isinstance(arguments[0], int) else "unavailable"
        app.logger.warning("Database request failed: %s (code %s)", type(error).__name__, code)
        message = "WorkForce cannot connect to the database right now. Start MySQL in XAMPP, then try again."
        if app.config["DATABASE_REQUIRE_TLS"]:
            message = "WorkForce cannot connect to the online database right now. Please try again shortly."
        if request.path.startswith("/api/"):
            response = jsonify(error=message, retryable=True)
        else:
            from flask import render_template
            response = app.make_response(render_template("database_unavailable.html", message=message, retry_url=url_for("web.login")))
        response.status_code = 503
        response.headers["Retry-After"] = "15"
        return response

    @app.errorhandler(IntegrityError)
    def integrity_error(error):
        db.session.rollback()
        return jsonify(error="That record already exists or changed. Refresh and try again."), 409

    @app.errorhandler(HTTPException)
    def http_error(error):
        g.rendering_error = True
        if request.path.startswith("/api/"):
            return jsonify(error=error.description), error.code
        from flask import render_template
        return render_template("error.html", error=error), error.code

    @app.context_processor
    def template_context():
        return {"csrf_token": generate_csrf(), "today": local_date(),
                "database_unavailable": getattr(g, "database_unavailable", False),
                "rendering_error": getattr(g, "rendering_error", False)}

    app.jinja_env.filters["localtime"] = local_time
    from .audit_display import audit_changes
    app.jinja_env.filters["audit_changes"] = audit_changes
    app.jinja_env.filters["money"] = lambda value: f"₱{float(value or 0):,.2f}"

    @app.cli.command("init-db")
    def init_db():
        """Create the initial schema on an empty configured database."""
        db.create_all()
        click.echo("WorkForce tables created. Use migrations for subsequent schema changes.")

    @app.cli.command("check-db")
    @click.option("--connection-only", is_flag=True, help="Check connectivity before applying schema migrations.")
    @click.option("--require-account", is_flag=True, help="Require at least one configured login account.")
    def check_db(connection_only, require_account):
        """Check the configured database before starting the local application."""
        try:
            row = db.session.execute(select(1) if connection_only else select(User.id).limit(1)).first()
            if require_account and (connection_only or row is None):
                if db.session.scalar(select(User.id).limit(1)) is None:
                    raise click.ClickException("This database has no login accounts. Run flask --app app setup-local, or create-admin if employee records already exist.")
        except (OperationalError, InterfaceError, DatabaseTimeoutError) as error:
            db.session.rollback()
            raise click.ClickException(
                "The WorkForce database is unavailable. Start MySQL in XAMPP and check "
                "the host and port in .env. On a new installation, run flask --app app db upgrade."
            ) from None
        click.echo(f"Database ready: {db.engine.url.host}:{db.engine.url.port or 3306}/{db.engine.url.database}")

    @app.cli.command("create-admin")
    @click.option("--email", prompt=True)
    @click.option("--name", prompt=True)
    @click.password_option()
    def create_admin(email, name, password):
        from werkzeug.security import generate_password_hash
        if len(password) < 12:
            raise click.ClickException("Use a password of at least 12 characters.")
        user = User(email=email.strip().lower(), name=name.strip(), role="super_admin", password_hash=generate_password_hash(password))
        db.session.add(user)
        db.session.commit()
        click.echo("Super Admin created.")

    return app
