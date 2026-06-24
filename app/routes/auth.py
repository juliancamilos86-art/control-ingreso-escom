import logging
from flask import Blueprint, render_template, redirect, url_for, flash, request, session, abort
from flask_login import login_user, logout_user, login_required, current_user
from app import db, limiter
from app.models import User, AuditLog
from datetime import timedelta
import traceback

logger = logging.getLogger(__name__)
auth_bp = Blueprint('auth', __name__)


@auth_bp.route('/')
def index():
    if current_user.is_authenticated:
        return _redirect_by_role(current_user.role)
    return redirect(url_for('auth.login'))


@auth_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit("10 per minute")
def login():
    if current_user.is_authenticated:
        return _redirect_by_role(current_user.role)

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()[:150]
        password = request.form.get('password', '')
        remember = bool(request.form.get('remember'))
        ip = request.remote_addr

        user = None
        try:
            # ⭐ IMPORTANTE: Asegurar que la transacción esté limpia antes de consultar
            db.session.rollback()  # Limpia cualquier transacción anterior
            
            user = User.query.filter_by(email=email).first()
            
        except Exception as e:
            db.session.rollback()  # Restaurar la transacción en caso de error
            logger.error(f"Error en consulta de login: {e}")
            flash('Error al procesar la solicitud. Intenta de nuevo.', 'danger')
            return render_template('auth/login.html')

        # ── Account lockout check ──────────────────────────────────────────
        if user and user.is_locked():
            try:
                AuditLog.log('LOGIN_LOCKED', target=email, success=False,
                           detail='Account locked', user=user)
                db.session.commit()
            except:
                db.session.rollback()
            flash('Cuenta bloqueada temporalmente por múltiples intentos fallidos. '
                  'Intenta de nuevo en 15 minutos.', 'danger')
            return render_template('auth/login.html')

        # ── Credential validation ──────────────────────────────────────────
        if user and user.check_password(password) and user.activo:
            try:
                user.register_success_login(ip=ip)
                AuditLog.log('LOGIN_SUCCESS', target=email, success=True, user=user)
                db.session.commit()
                
                # Marcar sesión como permanente
                login_user(user, remember=remember, duration=timedelta(hours=1))
                session.permanent = True
                
                flash('Bienvenido al sistema.', 'success')
                nxt = request.args.get('next')
                if nxt and nxt.startswith('/') and not nxt.startswith('//'):
                    return redirect(nxt)
                return _redirect_by_role(user.role)
            except Exception as e:
                db.session.rollback()
                logger.error(f"Error al registrar login exitoso: {e}")
                flash('Error al procesar la solicitud. Intenta de nuevo.', 'danger')
                return render_template('auth/login.html')

        # ── Failed login ───────────────────────────────────────────────────
        if user:
            try:
                user.register_failed_login()
                AuditLog.log('LOGIN_FAILED', target=email, success=False,
                           detail=f'Attempt #{user.failed_logins}', user=user)
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                logger.error(f"Error al registrar login fallido: {e}")
        else:
            try:
                AuditLog.log('LOGIN_UNKNOWN', target=email, success=False)
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                logger.error(f"Error al registrar login desconocido: {e}")

        flash('Credenciales incorrectas o cuenta inactiva.', 'danger')
        logger.warning(f"Failed login attempt for {email} from {ip}")

    return render_template('auth/login.html')


@auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    try:
        AuditLog.log('LOGOUT', target=current_user.email)
        current_user.session_token = None
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error en logout: {e}")
    finally:
        logout_user()
        session.clear()
        flash('Sesión cerrada correctamente.', 'info')
        return redirect(url_for('auth.login'))


def _redirect_by_role(role):
    routes = {
        'admin':          'admin.dashboard',
        'control_ingreso':'control.scanner',
        'docente':        'docente.perfil',
        'alumno':         'alumno.perfil',
    }
    return redirect(url_for(routes.get(role, 'auth.login')))
