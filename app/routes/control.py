import logging
from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify
from flask_login import login_required, current_user
from app import db, limiter
from app.models import Alumno, RegistroIngreso, AuditLog
from functools import wraps
from datetime import datetime

logger = logging.getLogger(__name__)
control_bp = Blueprint('control', __name__)


def control_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role not in ('control_ingreso', 'admin'):
            AuditLog.log('UNAUTHORIZED_ACCESS', target=request.path, success=False)
            db.session.commit()
            flash('Acceso denegado.', 'danger')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


@control_bp.route('/scanner')
@login_required
@control_required
def scanner():
    return render_template('control/scanner.html')


@control_bp.route('/api/verificar-qr', methods=['POST'])
@login_required
@control_required
@limiter.limit("120 per minute")   # prevent brute-force against QR API
def verificar_qr():
    """
    Verifies a SIGNED QR payload (id:hmac).
    The HMAC is validated server-side — a forged/edited QR is rejected.
    """
    data = request.get_json(silent=True)
    if not data or 'payload' not in data:
        return jsonify({'error': 'Datos inválidos'}), 400

    raw = str(data['payload']).strip()

    # ── Parse payload ──────────────────────────────────────────────────────
    parts = raw.split(':')
    if len(parts) != 2:
        AuditLog.log('QR_INVALID_FORMAT', target=raw[:50], success=False)
        db.session.commit()
        return jsonify({'error': 'QR inválido o no pertenece a este sistema'}), 400

    try:
        alumno_id = int(parts[0])
    except ValueError:
        return jsonify({'error': 'QR inválido'}), 400

    alumno = Alumno.query.get(alumno_id)
    if not alumno:
        AuditLog.log('QR_NOT_FOUND', target=str(alumno_id), success=False)
        db.session.commit()
        return jsonify({'error': 'Alumno no encontrado en el sistema'}), 404

    # ── HMAC verification ──────────────────────────────────────────────────
    if not alumno.verify_qr_payload(raw):
        AuditLog.log('QR_TAMPERED', target=str(alumno_id), success=False,
                     detail=f'Bad HMAC from {request.remote_addr}')
        db.session.commit()
        logger.warning(f"⚠️  Tampered QR attempt for alumno {alumno_id} from {request.remote_addr}")
        return jsonify({'error': 'Código QR no auténtico o modificado'}), 403

    # ── Status check ───────────────────────────────────────────────────────
    if alumno.estado != 'Activo':
        AuditLog.log('QR_DENIED_INACTIVE', target=alumno.cedula, success=False)
        db.session.commit()
        return jsonify({
            'permitido': False,
            'razon': 'Alumno inactivo en el sistema',
            'alumno': _alumno_dict(alumno),
        })

    # ── Register ingreso ───────────────────────────────────────────────────
    registro = RegistroIngreso(
        alumno_id=alumno.id,
        autorizado_por=current_user.email,
        ip_origen=request.remote_addr,
        fecha_ingreso=datetime.utcnow(),
    )
    db.session.add(registro)
    AuditLog.log('INGRESO_PERMITIDO', target=alumno.cedula,
                 detail=f'Autorizado por {current_user.email}')
    db.session.commit()

    return jsonify({
        'permitido': True,
        'registro_id': registro.id,
        'alumno': _alumno_dict(alumno),
    })


def _alumno_dict(alumno):
    return {
        'nombre':    alumno.nombre_completo,
        'foto':      alumno.foto_url or '',
        'cedula':    alumno.cedula,
        'programa':  alumno.programa or 'No especificado',
        'semestre':  alumno.semestre or 'No especificado',
        'estado':    alumno.estado,
    }


@control_bp.route('/historial')
@login_required
@control_required
def historial():
    hoy = datetime.utcnow().date()
    registros = (RegistroIngreso.query
                 .filter(db.func.date(RegistroIngreso.fecha_ingreso) == hoy)
                 .order_by(RegistroIngreso.fecha_ingreso.desc())
                 .all())
    return render_template('control/historial.html', registros=registros, hoy=hoy)
