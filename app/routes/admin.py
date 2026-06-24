import logging
from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from functools import wraps
from app import db, limiter
from app.models import User, Alumno, Docente, RegistroIngreso, RegistroIngresoDocente, AuditLog
from app.utils import upload_to_cloudinary, generate_qr_code, generate_qr_code_docente, delete_from_cloudinary, sanitize
from datetime import datetime

logger = logging.getLogger(__name__)
admin_bp = Blueprint('admin', __name__)


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != 'admin':
            AuditLog.log('UNAUTHORIZED_ADMIN_ACCESS', target=request.path, success=False)
            db.session.commit()
            flash('Acceso denegado. Solo administradores.', 'danger')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


def role_required(role):
    """Decorador para verificar rol específico"""
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if not current_user.is_authenticated or current_user.role != role:
                flash('Acceso denegado. No tienes permisos suficientes.', 'danger')
                return redirect(url_for('auth.login'))
            return f(*args, **kwargs)
        return decorated
    return decorator


# ── Dashboard ──────────────────────────────────────────────────────────────────
@admin_bp.route('/dashboard')
@login_required
@admin_required
def dashboard():
    total_alumnos  = Alumno.query.count()
    total_docentes = Docente.query.count()
    total_usuarios = User.query.count()
    ingresos_hoy   = RegistroIngreso.query.filter(
        db.func.date(RegistroIngreso.fecha_ingreso) == datetime.utcnow().date()
    ).count()
    ultimos_ingresos = (RegistroIngreso.query
                        .order_by(RegistroIngreso.fecha_ingreso.desc())
                        .limit(10).all())
    return render_template('admin/dashboard.html',
                           total_alumnos=total_alumnos,
                           total_docentes=total_docentes,
                           total_usuarios=total_usuarios,
                           ingresos_hoy=ingresos_hoy,
                           ultimos_ingresos=ultimos_ingresos)


# ── ALUMNOS ────────────────────────────────────────────────────────────────────
@admin_bp.route('/alumnos')
@login_required
@admin_required
def listar_alumnos():
    alumnos = Alumno.query.all()
    return render_template('admin/alumnos.html', alumnos=alumnos)


@admin_bp.route('/alumnos/nuevo', methods=['GET', 'POST'])
@login_required
@admin_required
@limiter.limit("30 per hour")
def nuevo_alumno():
    if request.method == 'POST':
        try:
            email     = sanitize(request.form.get('email', '').lower(), 150)
            password  = request.form.get('password', '')
            nombres   = sanitize(request.form.get('nombres', ''))
            apellidos = sanitize(request.form.get('apellidos', ''))
            cedula    = sanitize(request.form.get('cedula', ''))
            celular   = sanitize(request.form.get('celular', ''), 20)
            programa  = sanitize(request.form.get('programa', ''))
            semestre  = sanitize(request.form.get('semestre', ''), 50)

            if len(password) < 8:
                flash('La contraseña debe tener mínimo 8 caracteres.', 'warning')
                return redirect(request.url)
            if User.query.filter_by(email=email).first():
                flash('El correo ya está registrado.', 'warning')
                return redirect(request.url)
            if Alumno.query.filter_by(cedula=cedula).first():
                flash('La cédula ya está registrada.', 'warning')
                return redirect(request.url)

            user = User(email=email, role='alumno')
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
            AuditLog.log('ADMIN_CREATE_ALUMNO', target=cedula)
            db.session.commit()
            flash(f'Alumno {nombres} {apellidos} creado correctamente.', 'success')
            return redirect(url_for('admin.listar_alumnos'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')
    return render_template('admin/form_alumno.html', alumno=None)


@admin_bp.route('/alumnos/<int:alumno_id>/editar', methods=['GET', 'POST'])
@login_required
@admin_required
def editar_alumno(alumno_id):
    alumno = Alumno.query.get_or_404(alumno_id)
    if request.method == 'POST':
        try:
            alumno.nombres   = sanitize(request.form.get('nombres', ''))
            alumno.apellidos = sanitize(request.form.get('apellidos', ''))
            alumno.celular   = sanitize(request.form.get('celular', ''), 20)
            alumno.programa  = sanitize(request.form.get('programa', ''))
            alumno.semestre  = sanitize(request.form.get('semestre', ''), 50)
            alumno.estado    = request.form.get('estado', 'Activo')

            if 'foto' in request.files and request.files['foto'].filename:
                if alumno.foto_public_id:
                    delete_from_cloudinary(alumno.foto_public_id)
                alumno.foto_url, alumno.foto_public_id = upload_to_cloudinary(
                    request.files['foto'], folder='alumnos')

            new_pass = request.form.get('new_password', '').strip()
            if new_pass:
                if len(new_pass) < 8:
                    flash('Contraseña mínimo 8 caracteres.', 'warning')
                    return redirect(request.url)
                alumno.user.set_password(new_pass)

            AuditLog.log('ADMIN_UPDATE_ALUMNO', target=alumno.cedula)
            db.session.commit()
            flash('Alumno actualizado correctamente.', 'success')
            return redirect(url_for('admin.listar_alumnos'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')
    return render_template('admin/form_alumno.html', alumno=alumno)


@admin_bp.route('/alumnos/<int:alumno_id>/eliminar', methods=['POST'])
@login_required
@admin_required
def eliminar_alumno(alumno_id):
    alumno = Alumno.query.get_or_404(alumno_id)
    try:
        if alumno.foto_public_id:
            delete_from_cloudinary(alumno.foto_public_id)
        AuditLog.log('ADMIN_DELETE_ALUMNO', target=alumno.cedula)
        db.session.delete(alumno.user)
        db.session.commit()
        flash('Alumno eliminado.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {str(e)}', 'danger')
    return redirect(url_for('admin.listar_alumnos'))


# ── DOCENTES ───────────────────────────────────────────────────────────────────
@admin_bp.route('/docentes')
@login_required
@admin_required
def listar_docentes():
    docentes = Docente.query.all()
    return render_template('admin/docentes.html', docentes=docentes)


@admin_bp.route('/docentes/nuevo', methods=['GET', 'POST'])
@login_required
@admin_required
def nuevo_docente():
    if request.method == 'POST':
        try:
            email         = sanitize(request.form.get('email', '').lower(), 150)
            password      = request.form.get('password', '')
            nombres       = sanitize(request.form.get('nombres', ''))
            apellidos     = sanitize(request.form.get('apellidos', ''))
            cedula        = sanitize(request.form.get('cedula', ''))
            celular       = sanitize(request.form.get('celular', ''), 20)
            area          = sanitize(request.form.get('area', ''))
            grado_militar = sanitize(request.form.get('grado_militar', ''), 50)

            if len(password) < 8:
                flash('Contraseña mínimo 8 caracteres.', 'warning')
                return redirect(request.url)
            if User.query.filter_by(email=email).first():
                flash('El correo ya está registrado.', 'warning')
                return redirect(request.url)
            if Docente.query.filter_by(cedula=cedula).first():
                flash('La cédula ya está registrada.', 'warning')
                return redirect(request.url)

            user = User(email=email, role='docente')
            user.set_password(password)
            db.session.add(user)
            db.session.flush()

            foto_url, foto_public_id = None, None
            if 'foto' in request.files and request.files['foto'].filename:
                foto_url, foto_public_id = upload_to_cloudinary(request.files['foto'], folder='docentes')

            docente = Docente(
                user_id=user.id, nombres=nombres, apellidos=apellidos,
                cedula=cedula, celular=celular, area=area, grado_militar=grado_militar,
                foto_url=foto_url, foto_public_id=foto_public_id,
            )
            db.session.add(docente)
            AuditLog.log('ADMIN_CREATE_DOCENTE', target=cedula)
            db.session.commit()
            flash(f'Docente {nombres} {apellidos} creado.', 'success')
            return redirect(url_for('admin.listar_docentes'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')
    return render_template('admin/form_docente.html', docente=None)


@admin_bp.route('/docentes/<int:docente_id>/editar', methods=['GET', 'POST'])
@login_required
@admin_required
def editar_docente(docente_id):
    docente = Docente.query.get_or_404(docente_id)
    if request.method == 'POST':
        try:
            docente.nombres       = sanitize(request.form.get('nombres', ''))
            docente.apellidos     = sanitize(request.form.get('apellidos', ''))
            docente.celular       = sanitize(request.form.get('celular', ''), 20)
            docente.area          = sanitize(request.form.get('area', ''))
            docente.grado_militar = sanitize(request.form.get('grado_militar', ''), 50)
            docente.estado        = request.form.get('estado', 'Activo')

            if 'foto' in request.files and request.files['foto'].filename:
                if docente.foto_public_id:
                    delete_from_cloudinary(docente.foto_public_id)
                docente.foto_url, docente.foto_public_id = upload_to_cloudinary(
                    request.files['foto'], folder='docentes')

            new_pass = request.form.get('new_password', '').strip()
            if new_pass:
                if len(new_pass) < 8:
                    flash('Contraseña mínimo 8 caracteres.', 'warning')
                    return redirect(request.url)
                docente.user.set_password(new_pass)

            AuditLog.log('ADMIN_UPDATE_DOCENTE', target=docente.cedula)
            db.session.commit()
            flash('Docente actualizado.', 'success')
            return redirect(url_for('admin.listar_docentes'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')
    return render_template('admin/form_docente.html', docente=docente)


@admin_bp.route('/docentes/<int:docente_id>/eliminar', methods=['POST'])
@login_required
@admin_required
def eliminar_docente(docente_id):
    docente = Docente.query.get_or_404(docente_id)
    try:
        if docente.foto_public_id:
            delete_from_cloudinary(docente.foto_public_id)
        AuditLog.log('ADMIN_DELETE_DOCENTE', target=docente.cedula)
        db.session.delete(docente.user)
        db.session.commit()
        flash('Docente eliminado.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {str(e)}', 'danger')
    return redirect(url_for('admin.listar_docentes'))


# ⭐ GENERAR QR PARA DOCENTE
@admin_bp.route('/docente/<int:docente_id>/generar-qr', methods=['POST'])
@login_required
@admin_required
def generar_qr_docente(docente_id):
    """Genera QR para un docente específico"""
    docente = Docente.query.get_or_404(docente_id)
    
    try:
        docente.qr_code_url = generate_qr_code_docente(docente)
        db.session.commit()
        flash(f'✅ QR generado para {docente.nombre_completo}', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'❌ Error al generar QR: {str(e)}', 'danger')
    
    return redirect(url_for('admin.listar_docentes'))


# ── CONTROL INGRESO USERS ──────────────────────────────────────────────────────
@admin_bp.route('/control-ingreso')
@login_required
@admin_required
def listar_control():
    usuarios = User.query.filter_by(role='control_ingreso').all()
    return render_template('admin/control_ingreso.html', usuarios=usuarios)


@admin_bp.route('/control-ingreso/nuevo', methods=['GET', 'POST'])
@login_required
@admin_required
def nuevo_control():
    if request.method == 'POST':
        try:
            email    = sanitize(request.form.get('email', '').lower(), 150)
            password = request.form.get('password', '')
            if len(password) < 8:
                flash('Contraseña mínimo 8 caracteres.', 'warning')
                return redirect(request.url)
            if User.query.filter_by(email=email).first():
                flash('El correo ya está registrado.', 'warning')
                return redirect(request.url)
            user = User(email=email, role='control_ingreso')
            user.set_password(password)
            db.session.add(user)
            AuditLog.log('ADMIN_CREATE_CONTROL_USER', target=email)
            db.session.commit()
            flash('Usuario de control creado.', 'success')
            return redirect(url_for('admin.listar_control'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')
    return render_template('admin/form_control.html')


@admin_bp.route('/control-ingreso/<int:user_id>/toggle', methods=['POST'])
@login_required
@admin_required
def toggle_control(user_id):
    user = User.query.get_or_404(user_id)
    user.activo = not user.activo
    AuditLog.log('ADMIN_TOGGLE_USER', target=user.email,
                 detail=f'activo={user.activo}')
    db.session.commit()
    flash(f'Usuario {"activado" if user.activo else "desactivado"}.', 'info')
    return redirect(url_for('admin.listar_control'))


# ── REGISTROS CON FILTROS MEJORADOS ──────────────────────────────────────────
@admin_bp.route('/registros')
@login_required
@admin_required
def registros():
    fecha_str = request.args.get('fecha', '')
    tipo = request.args.get('tipo', 'todos')
    estado = request.args.get('estado', 'todos')
    
    registros = []
    
    # ============================================================
    # REGISTROS DE ALUMNOS
    # ============================================================
    query_alumnos = RegistroIngreso.query
    
    # Filtro por fecha
    if fecha_str:
        try:
            fecha = datetime.strptime(fecha_str, '%Y-%m-%d').date()
            query_alumnos = query_alumnos.filter(db.func.date(RegistroIngreso.fecha_ingreso) == fecha)
        except ValueError:
            pass
    
    # Filtro por estado (dentro/fuera)
    if estado == 'dentro':
        query_alumnos = query_alumnos.filter(RegistroIngreso.fecha_salida.is_(None))
    elif estado == 'fuera':
        query_alumnos = query_alumnos.filter(RegistroIngreso.fecha_salida.isnot(None))
    
    # Obtener registros de alumnos
    if tipo in ['todos', 'alumnos']:
        registros_alumnos = query_alumnos.order_by(RegistroIngreso.fecha_ingreso.desc()).limit(500).all()
        for r in registros_alumnos:
            registros.append({
                'id': r.id,
                'tipo': 'Alumno',
                'nombre': r.alumno.nombre_completo if r.alumno else '—',
                'cedula': r.alumno.cedula if r.alumno else '—',
                'programa': r.alumno.programa if r.alumno else '—',
                'semestre': r.alumno.semestre if r.alumno else '—',
                'foto_url': r.alumno.foto_url if r.alumno else None,
                'fecha_ingreso': r.fecha_ingreso,
                'fecha_salida': r.fecha_salida,
                'autorizado_por': r.autorizado_por or '—',
                'estado': 'Dentro' if r.esta_dentro else 'Fuera',
                'tiempo': r.tiempo_estadia if r.fecha_salida else 'En curso'
            })
    
    # ============================================================
    # REGISTROS DE DOCENTES
    # ============================================================
    if tipo in ['todos', 'docentes']:
        query_docentes = RegistroIngresoDocente.query
        
        if fecha_str:
            try:
                fecha = datetime.strptime(fecha_str, '%Y-%m-%d').date()
                query_docentes = query_docentes.filter(db.func.date(RegistroIngresoDocente.fecha_ingreso) == fecha)
            except ValueError:
                pass
        
        if estado == 'dentro':
            query_docentes = query_docentes.filter(RegistroIngresoDocente.fecha_salida.is_(None))
        elif estado == 'fuera':
            query_docentes = query_docentes.filter(RegistroIngresoDocente.fecha_salida.isnot(None))
        
        registros_docentes = query_docentes.order_by(RegistroIngresoDocente.fecha_ingreso.desc()).limit(500).all()
        for r in registros_docentes:
            registros.append({
                'id': r.id,
                'tipo': 'Docente',
                'nombre': r.docente.nombre_completo if r.docente else '—',
                'cedula': r.docente.cedula if r.docente else '—',
                'programa': r.docente.area if r.docente else '—',
                'semestre': r.docente.grado_militar if r.docente else '—',
                'foto_url': r.docente.foto_url if r.docente else None,
                'fecha_ingreso': r.fecha_ingreso,
                'fecha_salida': r.fecha_salida,
                'autorizado_por': r.autorizado_por or '—',
                'estado': 'Dentro' if r.esta_dentro else 'Fuera',
                'tiempo': r.tiempo_estadia if r.fecha_salida else 'En curso'
            })
    
    # Ordenar por fecha de ingreso (más reciente primero)
    registros.sort(key=lambda x: x['fecha_ingreso'], reverse=True)
    
    return render_template('admin/registros.html', registros=registros)


@admin_bp.route('/auditoria')
@login_required
@admin_required
def auditoria():
    logs = (AuditLog.query
            .order_by(AuditLog.created_at.desc())
            .limit(200).all())
    return render_template('admin/auditoria.html', logs=logs)
