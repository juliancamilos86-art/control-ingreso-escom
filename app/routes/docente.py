from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from app import db, limiter
from app.models import Docente, AuditLog
from app.utils import upload_to_cloudinary, delete_from_cloudinary, sanitize, generate_qr_code_docente
from functools import wraps
from datetime import datetime, timedelta

docente_bp = Blueprint('docente', __name__)


def docente_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != 'docente':
            flash('Acceso denegado.', 'danger')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


@docente_bp.route('/perfil')
@login_required
@docente_required
def perfil():
    docente = Docente.query.filter_by(user_id=current_user.id).first()
    if not docente:
        return redirect(url_for('docente.completar_registro'))
    
    # Calcular fecha de vencimiento (1 año desde hoy)
    fecha_vence = datetime.now() + timedelta(days=365)
    
    return render_template('docente/perfil.html', 
                           docente=docente, 
                           fecha_vence=fecha_vence)


@docente_bp.route('/completar-registro', methods=['GET', 'POST'])
@login_required
@docente_required
@limiter.limit("10 per hour")
def completar_registro():
    docente = Docente.query.filter_by(user_id=current_user.id).first()
    if docente:
        return redirect(url_for('docente.perfil'))

    if request.method == 'POST':
        try:
            nombres       = sanitize(request.form.get('nombres', ''))
            apellidos     = sanitize(request.form.get('apellidos', ''))
            cedula        = sanitize(request.form.get('cedula', ''))
            celular       = sanitize(request.form.get('celular', ''), 20)
            area          = sanitize(request.form.get('area', ''))
            grado_militar = sanitize(request.form.get('grado_militar', ''), 50)

            if not all([nombres, apellidos, cedula]):
                flash('Nombres, apellidos y cédula son obligatorios.', 'warning')
                return redirect(request.url)
            if Docente.query.filter_by(cedula=cedula).first():
                flash('Esa cédula ya está registrada.', 'warning')
                return redirect(request.url)

            foto_url, foto_public_id = None, None
            if 'foto' in request.files and request.files['foto'].filename:
                foto_url, foto_public_id = upload_to_cloudinary(request.files['foto'], folder='docentes')

            docente = Docente(
                user_id=current_user.id,
                nombres=nombres, apellidos=apellidos, cedula=cedula,
                celular=celular, area=area, grado_militar=grado_militar,
                foto_url=foto_url, foto_public_id=foto_public_id,
            )
            db.session.add(docente)
            AuditLog.log('DOCENTE_SELF_REGISTERED', target=cedula)
            db.session.commit()
            flash('Registro completado.', 'success')
            return redirect(url_for('docente.perfil'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')

    return render_template('docente/registro.html')


@docente_bp.route('/editar', methods=['GET', 'POST'])
@login_required
@docente_required
@limiter.limit("20 per hour")
def editar():
    docente = Docente.query.filter_by(user_id=current_user.id).first_or_404()
    if request.method == 'POST':
        try:
            docente.nombres       = sanitize(request.form.get('nombres', ''))
            docente.apellidos     = sanitize(request.form.get('apellidos', ''))
            docente.celular       = sanitize(request.form.get('celular', ''), 20)
            docente.area          = sanitize(request.form.get('area', ''))
            docente.grado_militar = sanitize(request.form.get('grado_militar', ''), 50)

            if 'foto' in request.files and request.files['foto'].filename:
                if docente.foto_public_id:
                    delete_from_cloudinary(docente.foto_public_id)
                docente.foto_url, docente.foto_public_id = upload_to_cloudinary(
                    request.files['foto'], folder='docentes')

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

            AuditLog.log('DOCENTE_UPDATED', target=docente.cedula)
            db.session.commit()
            flash('Perfil actualizado.', 'success')
            return redirect(url_for('docente.perfil'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')
    
    return render_template('docente/editar.html', docente=docente)


@docente_bp.route('/generar-qr', methods=['GET', 'POST'])
@login_required
@docente_required
def generar_qr():
    """Genera el código QR para el docente"""
    docente = Docente.query.filter_by(user_id=current_user.id).first()
    if not docente:
        flash('No se encontró tu perfil de docente.', 'danger')
        return redirect(url_for('docente.perfil'))
    
    if not docente.qr_code_url:
        docente.qr_code_url = generate_qr_code_docente(docente)
        db.session.commit()
        flash('✅ QR generado correctamente!', 'success')
    else:
        flash('Ya tienes un QR generado.', 'info')
    
    return redirect(url_for('docente.perfil'))
