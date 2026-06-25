from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from app import db, limiter
from app.models import Alumno, AuditLog
from app.utils import upload_to_cloudinary, delete_from_cloudinary, generate_qr_code, sanitize
from functools import wraps
from datetime import datetime, timedelta

alumno_bp = Blueprint('alumno', __name__)


def alumno_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != 'alumno':
            flash('Acceso denegado.', 'danger')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


@alumno_bp.route('/perfil')
@login_required
@alumno_required
def perfil():
    alumno = Alumno.query.filter_by(user_id=current_user.id).first()
    if not alumno:
        return redirect(url_for('alumno.completar_registro'))
    
    # Calcular fecha de vencimiento (1 año desde hoy)
    fecha_vence = datetime.now() + timedelta(days=365)
    
    return render_template('alumno/perfil.html', 
                           alumno=alumno, 
                           fecha_vence=fecha_vence)


@alumno_bp.route('/completar-registro', methods=['GET', 'POST'])
@login_required
@alumno_required
@limiter.limit("10 per hour")
def completar_registro():
    alumno = Alumno.query.filter_by(user_id=current_user.id).first()
    if alumno:
        return redirect(url_for('alumno.perfil'))

    if request.method == 'POST':
        try:
            nombres   = sanitize(request.form.get('nombres', ''))
            apellidos = sanitize(request.form.get('apellidos', ''))
            cedula    = sanitize(request.form.get('cedula', ''))
            celular   = sanitize(request.form.get('celular', ''), 20)
            programa  = sanitize(request.form.get('programa', ''))
            semestre  = sanitize(request.form.get('semestre', ''), 50)

            if not all([nombres, apellidos, cedula]):
                flash('Nombres, apellidos y cédula son obligatorios.', 'warning')
                return redirect(request.url)
            if Alumno.query.filter_by(cedula=cedula).first():
                flash('Esa cédula ya está registrada. Contacta al administrador.', 'warning')
                return redirect(request.url)

            foto_url, foto_public_id = None, None
            if 'foto' in request.files and request.files['foto'].filename:
                foto_url, foto_public_id = upload_to_cloudinary(request.files['foto'], folder='alumnos')

            alumno = Alumno(
                user_id=current_user.id,
                nombres=nombres, apellidos=apellidos, cedula=cedula,
                celular=celular, programa=programa, semestre=semestre,
                foto_url=foto_url, foto_public_id=foto_public_id,
            )
            db.session.add(alumno)
            db.session.flush()
            alumno.qr_code_url = generate_qr_code(alumno)
            AuditLog.log('ALUMNO_SELF_REGISTERED', target=cedula)
            db.session.commit()
            flash('¡Registro completado! Tu código QR ya está disponible.', 'success')
            return redirect(url_for('alumno.perfil'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error al guardar: {str(e)}', 'danger')

    return render_template('alumno/registro.html')


@alumno_bp.route('/editar', methods=['GET', 'POST'])
@login_required
@alumno_required
@limiter.limit("20 per hour")
def editar():
    alumno = Alumno.query.filter_by(user_id=current_user.id).first_or_404()
    if request.method == 'POST':
        try:
            alumno.nombres   = sanitize(request.form.get('nombres', ''))
            alumno.apellidos = sanitize(request.form.get('apellidos', ''))
            alumno.celular   = sanitize(request.form.get('celular', ''), 20)
            alumno.programa  = sanitize(request.form.get('programa', ''))
            alumno.semestre  = sanitize(request.form.get('semestre', ''), 50)

            if 'foto' in request.files and request.files['foto'].filename:
                if alumno.foto_public_id:
                    delete_from_cloudinary(alumno.foto_public_id)
                alumno.foto_url, alumno.foto_public_id = upload_to_cloudinary(
                    request.files['foto'], folder='alumnos')

            new_pass = request.form.get('new_password', '').strip()
            if new_pass:
                if len(new_pass) < 8:
                    flash('La contraseña debe tener mínimo 8 caracteres.', 'warning')
                    return redirect(request.url)
                cur_pass = request.form.get('current_password', '')
                if not current_user.check_password(cur_pass):
                    AuditLog.log('PASSWORD_CHANGE_FAILED', target=current_user.email, success=False)
                    db.session.commit()
                    flash('Contraseña actual incorrecta.', 'danger')
                    return redirect(request.url)
                current_user.set_password(new_pass)
                AuditLog.log('PASSWORD_CHANGED', target=current_user.email)

            AuditLog.log('ALUMNO_UPDATED', target=alumno.cedula)
            db.session.commit()
            flash('Perfil actualizado correctamente.', 'success')
            return redirect(url_for('alumno.perfil'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')

    return render_template('alumno/editar.html', alumno=alumno)


@alumno_bp.route('/mi-qr')
@login_required
@alumno_required
def mi_qr():
    alumno = Alumno.query.filter_by(user_id=current_user.id).first_or_404()
    return render_template('alumno/qr.html', alumno=alumno)
