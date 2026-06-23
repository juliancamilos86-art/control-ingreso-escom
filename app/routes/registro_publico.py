import os
from flask import Blueprint, render_template, redirect, url_for, flash, request
from app import db, limiter
from app.models import User, Alumno, Docente, AuditLog
from app.utils import upload_to_cloudinary, generate_qr_code, sanitize
import logging

logger = logging.getLogger(__name__)

registro_bp = Blueprint('registro_publico', __name__)


# ─── ALUMNO ────────────────────────────────────────────────────────────────────

@registro_bp.route('/registro/alumno/<clave>', methods=['GET', 'POST'])
@limiter.limit("30 per hour")
def registro_alumno(clave):
    clave_correcta = os.environ.get('REGISTRO_ALUMNO_CLAVE', '')
    
    # ⭐ LOG PARA DEPURAR EN RENDER
    logger.info(f"🔍 DEBUG ALUMNO: clave_recibida='{clave}', clave_correcta='{clave_correcta}'")
    
    if not clave_correcta or clave != clave_correcta:
        logger.warning(f"❌ Clave inválida para alumno: recibida='{clave}', esperada='{clave_correcta}'")
        return render_template('registro_publico/invalido.html'), 404

    if request.method == 'POST':
        try:
            email     = sanitize(request.form.get('email', '').lower(), 150)
            password  = request.form.get('password', '')
            password2 = request.form.get('password2', '')
            nombres   = sanitize(request.form.get('nombres', ''))
            apellidos = sanitize(request.form.get('apellidos', ''))
            cedula    = sanitize(request.form.get('cedula', ''))
            celular   = sanitize(request.form.get('celular', ''), 20)
            programa  = sanitize(request.form.get('programa', ''))
            semestre  = sanitize(request.form.get('semestre', ''), 50)

            if not all([email, password, nombres, apellidos, cedula]):
                flash('Todos los campos marcados con * son obligatorios.', 'warning')
                return redirect(request.url)
            if len(password) < 8:
                flash('La contraseña debe tener mínimo 8 caracteres.', 'warning')
                return redirect(request.url)
            if password != password2:
                flash('Las contraseñas no coinciden.', 'warning')
                return redirect(request.url)
            if User.query.filter_by(email=email).first():
                flash('Ese correo ya está registrado. Si ya tienes cuenta, inicia sesión.', 'warning')
                return redirect(request.url)
            if Alumno.query.filter_by(cedula=cedula).first():
                flash('Esa cédula ya está registrada en el sistema.', 'warning')
                return redirect(request.url)

            user = User(email=email, role='alumno', activo=True)
            user.set_password(password)
            db.session.add(user)
            db.session.flush()

            foto_url, foto_public_id = None, None
            if 'foto' in request.files and request.files['foto'].filename:
                foto_url, foto_public_id = upload_to_cloudinary(request.files['foto'], folder='alumnos')

            alumno = Alumno(
                user_id=user.id, nombres=nombres, apellidos=apellidos,
                cedula=cedula, celular=celular, programa=programa,
                semestre=semestre, foto_url=foto_url, foto_public_id=foto_public_id,
            )
            db.session.add(alumno)
            db.session.flush()
            alumno.qr_code_url = generate_qr_code(alumno)

            AuditLog.log('ALUMNO_AUTOREGISTRO', target=cedula)
            db.session.commit()

            flash('¡Cuenta creada correctamente! Ya puedes iniciar sesión.', 'success')
            return redirect(url_for('auth.login'))

        except Exception as e:
            db.session.rollback()
            flash(f'Error al registrar: {str(e)}', 'danger')

    return render_template('registro_publico/alumno.html', clave=clave)


# ─── DOCENTE ───────────────────────────────────────────────────────────────────

@registro_bp.route('/registro/docente/<clave>', methods=['GET', 'POST'])
@limiter.limit("30 per hour")
def registro_docente(clave):
    clave_correcta = os.environ.get('REGISTRO_DOCENTE_CLAVE', '')
    
    # ⭐ LOG PARA DEPURAR EN RENDER
    logger.info(f"🔍 DEBUG DOCENTE: clave_recibida='{clave}', clave_correcta='{clave_correcta}'")
    
    if not clave_correcta or clave != clave_correcta:
        logger.warning(f"❌ Clave inválida para docente: recibida='{clave}', esperada='{clave_correcta}'")
        return render_template('registro_publico/invalido.html'), 404

    if request.method == 'POST':
        try:
            email         = sanitize(request.form.get('email', '').lower(), 150)
            password      = request.form.get('password', '')
            password2     = request.form.get('password2', '')
            nombres       = sanitize(request.form.get('nombres', ''))
            apellidos     = sanitize(request.form.get('apellidos', ''))
            cedula        = sanitize(request.form.get('cedula', ''))
            celular       = sanitize(request.form.get('celular', ''), 20)
            area          = sanitize(request.form.get('area', ''))
            grado_militar = sanitize(request.form.get('grado_militar', ''), 50)

            if not all([email, password, nombres, apellidos, cedula]):
                flash('Todos los campos marcados con * son obligatorios.', 'warning')
                return redirect(request.url)
            if len(password) < 8:
                flash('La contraseña debe tener mínimo 8 caracteres.', 'warning')
                return redirect(request.url)
            if password != password2:
                flash('Las contraseñas no coinciden.', 'warning')
                return redirect(request.url)
            if User.query.filter_by(email=email).first():
                flash('Ese correo ya está registrado. Si ya tienes cuenta, inicia sesión.', 'warning')
                return redirect(request.url)
            if Docente.query.filter_by(cedula=cedula).first():
                flash('Esa cédula ya está registrada en el sistema.', 'warning')
                return redirect(request.url)

            user = User(email=email, role='docente', activo=True)
            user.set_password(password)
            db.session.add(user)
            db.session.flush()

            foto_url, foto_public_id = None, None
            if 'foto' in request.files and request.files['foto'].filename:
                foto_url, foto_public_id = upload_to_cloudinary(request.files['foto'], folder='docentes')

            docente = Docente(
                user_id=user.id, nombres=nombres, apellidos=apellidos,
                cedula=cedula, celular=celular, area=area,
                grado_militar=grado_militar, foto_url=foto_url, foto_public_id=foto_public_id,
            )
            db.session.add(docente)

            AuditLog.log('DOCENTE_AUTOREGISTRO', target=cedula)
            db.session.commit()

            flash('¡Cuenta creada correctamente! Ya puedes iniciar sesión.', 'success')
            return redirect(url_for('auth.login'))

        except Exception as e:
            db.session.rollback()
            flash(f'Error al registrar: {str(e)}', 'danger')

    return render_template('registro_publico/docente.html', clave=clave)
