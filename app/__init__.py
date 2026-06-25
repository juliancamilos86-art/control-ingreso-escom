import os
import logging
from datetime import timedelta, datetime
from flask import Flask, render_template
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
from flask_wtf.csrf import CSRFProtect
import cloudinary
import pytz

# ─── Zona horaria Colombia ────────────────────────────────────────────────────
COLOMBIA_TZ = pytz.timezone('America/Bogota')

# ─── Extensions ───────────────────────────────────────────────────────────────
db = SQLAlchemy()
login_manager = LoginManager()
migrate = Migrate()
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["200 per day", "50 per hour"],
    storage_uri="memory://",
)
csrf = CSRFProtect()

# ─── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s'
)
logger = logging.getLogger(__name__)


def create_app():
    app = Flask(__name__, 
                static_folder='../static',
                static_url_path='/static')

    # ── Load env from .env file if present (works locally without .env too) ──
    _load_env()

    # ── Config ────────────────────────────────────────────────────────────────
    secret_key = os.environ.get('SECRET_KEY')
    if not secret_key:
        if os.environ.get('FLASK_ENV') == 'production':
            raise RuntimeError("SECRET_KEY must be set in production!")
        secret_key = 'dev-insecure-key-SET-IN-DOT-ENV-FILE'
        logger.warning("⚠️  Using insecure dev SECRET_KEY. Create a .env file!")

    app.config.update(
        SECRET_KEY=secret_key,
        # ── DB ────────────────────────────────────────────────────────────────
        SQLALCHEMY_DATABASE_URI=_get_db_url(),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={
            'pool_pre_ping': True,
            'pool_recycle': 300,
            'pool_timeout': 20,
            'pool_size': 5,
            'max_overflow': 10,
            'connect_args': {'sslmode': 'require'} if _is_postgres() else {},
        },
        # ── Session security ──────────────────────────────────────────────────
        SESSION_COOKIE_SECURE=os.environ.get('FLASK_ENV') == 'production',
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        PERMANENT_SESSION_LIFETIME=timedelta(hours=1),
        # ── CSRF ──────────────────────────────────────────────────────────────
        WTF_CSRF_ENABLED=True,
        WTF_CSRF_TIME_LIMIT=3600,
        # ── Uploads ───────────────────────────────────────────────────────────
        MAX_CONTENT_LENGTH=8 * 1024 * 1024,
        # ── Session adicional ─────────────────────────────────────────────────
        SESSION_REFRESH_EACH_REQUEST=True,
        SESSION_PERMANENT=True,
    )

    # ── Cloudinary ────────────────────────────────────────────────────────────
    cloudinary.config(
        cloud_name=os.environ.get('CLOUDINARY_CLOUD_NAME', ''),
        api_key=os.environ.get('CLOUDINARY_API_KEY', ''),
        api_secret=os.environ.get('CLOUDINARY_API_SECRET', ''),
        secure=True
    )

    # ── Init extensions ───────────────────────────────────────────────────────
    db.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)
    limiter.init_app(app)

    # ── Security headers (Talisman) ───────────────────────────────────────────
    is_prod = os.environ.get('FLASK_ENV') == 'production'
    Talisman(
        app,
        force_https=is_prod,
        strict_transport_security=is_prod,
        content_security_policy={
            'default-src': ["'self'"],
            'script-src': ["'self'", "'unsafe-inline'",
                           "cdn.jsdelivr.net", "cdnjs.cloudflare.com"],
            'style-src': ["'self'", "'unsafe-inline'", "cdn.jsdelivr.net"],
            'img-src': ["'self'", "data:", "res.cloudinary.com", "*.cloudinary.com"],
            'font-src': ["'self'", "cdn.jsdelivr.net"],
            'media-src': ["'self'", "blob:"],
            'connect-src': ["'self'"],
            'frame-ancestors': ["'none'"],
        } if is_prod else False,
        referrer_policy='strict-origin-when-cross-origin',
        x_content_type_options=True,
        x_xss_protection=True,
    )

    # ── Login manager ─────────────────────────────────────────────────────────
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Debes iniciar sesión para acceder.'
    login_manager.login_message_category = 'warning'
    login_manager.session_protection = 'strong'

    # ── Blueprints ────────────────────────────────────────────────────────────
    from app.routes.auth import auth_bp
    from app.routes.admin import admin_bp
    from app.routes.alumno import alumno_bp
    from app.routes.docente import docente_bp
    from app.routes.control import control_bp
    from app.routes.registro_publico import registro_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp, url_prefix='/admin')
    app.register_blueprint(alumno_bp, url_prefix='/alumno')
    app.register_blueprint(docente_bp, url_prefix='/docente')
    app.register_blueprint(control_bp, url_prefix='/control')
    app.register_blueprint(registro_bp)

    # Exempt JSON API from CSRF (protected by login session + HMAC QR validation)
    csrf.exempt(control_bp)
    csrf.exempt(registro_bp)

    # ─── Antes de cada request: limpiar transacciones ──────────────────────
    @app.before_request
    def before_request():
        """Asegura que la transacción esté limpia antes de cada request"""
        db.session.rollback()

    # ─── Después de cada request: cerrar sesión ─────────────────────────────
    @app.teardown_appcontext
    def shutdown_session(exception=None):
        """Cierra la sesión al final de cada request"""
        if exception:
            db.session.rollback()
        db.session.remove()

    # ── Filtro para formatear fechas con zona horaria Colombia ──────────────
    @app.template_filter('datetime_col')
    def format_datetime_col(value):
        """Formatea una fecha a la zona horaria de Colombia"""
        if value is None:
            return ''
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = pytz.UTC.localize(value)
            colombia_time = value.astimezone(COLOMBIA_TZ)
            return colombia_time.strftime('%d/%m/%Y %H:%M')
        return str(value)

    @app.template_filter('datetime_hour')
    def format_datetime_hour(value):
        """Formatea solo la hora en formato 24h (militar) para Colombia"""
        if value is None:
            return ''
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = pytz.UTC.localize(value)
            colombia_time = value.astimezone(COLOMBIA_TZ)
            return colombia_time.strftime('%H:%M')
        return str(value)

    @app.template_filter('datetime_short')
    def format_datetime_short(value):
        """Formatea fecha corta con hora en formato 24h para Colombia"""
        if value is None:
            return ''
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = pytz.UTC.localize(value)
            colombia_time = value.astimezone(COLOMBIA_TZ)
            return colombia_time.strftime('%d/%m %H:%M')
        return str(value)

    # ── Filtro para agregar años a una fecha ─────────────────────────────────
    @app.template_filter('add_years')
    def add_years_filter(value, years=1):
        """Agrega años a una fecha"""
        if value is None:
            value = datetime.now(COLOMBIA_TZ)
        return value + timedelta(days=365 * years)

    # ── Contexto global para la zona horaria ─────────────────────────────────
    @app.context_processor
    def inject_colombia_time():
        return {
            'colombia_tz': COLOMBIA_TZ,
            'now_colombia': datetime.now(COLOMBIA_TZ)
        }

    # ── Error handlers ────────────────────────────────────────────────────────
    @app.errorhandler(403)
    def forbidden(e):
        return render_template('errors/403.html'), 403

    @app.errorhandler(404)
    def not_found(e):
        return render_template('errors/404.html'), 404

    @app.errorhandler(429)
    def too_many(e):
        return render_template('errors/429.html'), 429

    @app.errorhandler(500)
    def server_error(e):
        logger.error(f"500 error: {e}")
        return render_template('errors/500.html'), 500

    logger.info("✅ App created successfully")
    return app


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _load_env():
    """Load .env file manually — works even without python-dotenv installed."""
    env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), '.env')
    if os.path.exists(env_path):
        with open(env_path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                key, _, val = line.partition('=')
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
        logger.info("✅ .env loaded")
    else:
        logger.warning("⚠️  No .env file found — using OS environment variables")


def _get_db_url():
    url = os.environ.get('DATABASE_URL', '')
    if url.startswith('postgres://'):
        url = url.replace('postgres://', 'postgresql://', 1)
    if not url:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        url = f"sqlite:///{os.path.join(base, 'dev.db')}"
        logger.warning("⚠️  DATABASE_URL not set — using local SQLite (dev.db)")
    return url


def _is_postgres():
    return 'postgresql' in os.environ.get('DATABASE_URL', '')
