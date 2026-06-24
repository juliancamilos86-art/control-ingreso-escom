import logging
import json
from datetime import datetime, timedelta
from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, Response, send_file
from flask_login import login_required, current_user
from sqlalchemy import func, desc, and_
from app import db, limiter
from app.models import User, Alumno, Docente, RegistroIngreso, RegistroIngresoDocente, AuditLog
import pytz
import csv
from io import StringIO, BytesIO
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side, numbers
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
import qrcode
from PIL import Image
import secrets
import hashlib

logger = logging.getLogger(__name__)
control_bp = Blueprint('control', __name__)

# Zona horaria Colombia
COLOMBIA_TZ = pytz.timezone('America/Bogota')


def get_colombia_time(dt):
    """Convierte una fecha UTC a hora Colombia"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = pytz.UTC.localize(dt)
    return dt.astimezone(COLOMBIA_TZ)


def format_colombia_datetime(dt, format_str='%d/%m/%Y %H:%M'):
    """Formatea una fecha en hora Colombia"""
    colombia_dt = get_colombia_time(dt)
    if colombia_dt:
        return colombia_dt.strftime(format_str)
    return ''


@control_bp.route('/scanner')
@login_required
def scanner():
    """Página del escáner QR"""
    return render_template('control/scanner.html')


@control_bp.route('/historial')
@login_required
def historial():
    """Historial de ingresos del día con filtros"""
    hoy = datetime.now(COLOMBIA_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    hoy_utc = hoy.astimezone(pytz.UTC)
    manana_utc = hoy_utc + timedelta(days=1)
    
    # Obtener registros de alumnos
    registros = RegistroIngreso.query.filter(
        RegistroIngreso.fecha_ingreso >= hoy_utc,
        RegistroIngreso.fecha_ingreso < manana_utc
    ).order_by(desc(RegistroIngreso.fecha_ingreso)).all()
    
    return render_template('control/historial.html', registros=registros, hoy=hoy)


@control_bp.route('/api/verificar-qr', methods=['POST'])
@limiter.limit("60 per minute")
@login_required
def verificar_qr():
    """Verifica QR y registra entrada o salida"""
    try:
        data = request.get_json()
        payload = data.get('payload', '').strip()
        
        if not payload:
            return jsonify({'error': 'Datos inválidos'}), 400
        
        logger.info(f"📱 Payload recibido: {payload}")
        
        # PROCESAR PAYLOAD - Extraer ID del formato "id:token" 
        alumno_id = None
        if ':' in payload:
            parts = payload.split(':')
            alumno_id = parts[0]
            logger.info(f"🔍 ID extraído del payload: {alumno_id}")
        else:
            alumno_id = payload
            logger.info(f"🔍 ID directo: {alumno_id}")
        
        # Intentar encontrar alumno
        alumno = None
        try:
            alumno_id_int = int(alumno_id)
            alumno = Alumno.query.filter_by(id=alumno_id_int).first()
        except ValueError:
            alumno = Alumno.query.filter_by(cedula=alumno_id).first()
        
        if alumno:
            if ':' in payload:
                if not alumno.verify_qr_payload(payload):
                    logger.warning(f"⚠️ Payload inválido para alumno {alumno.id}")
                    return jsonify({'error': 'QR inválido'}), 403
            return procesar_ingreso_alumno(alumno)
        
        # Intentar encontrar docente
        docente = None
        try:
            docente_id_int = int(alumno_id)
            docente = Docente.query.filter_by(id=docente_id_int).first()
        except ValueError:
            docente = Docente.query.filter_by(cedula=alumno_id).first()
        
        if docente:
            if ':' in payload:
                if not docente.verify_qr_payload(payload):
                    logger.warning(f"⚠️ Payload inválido para docente {docente.id}")
                    return jsonify({'error': 'QR inválido'}), 403
            return procesar_ingreso_docente(docente)
        
        return jsonify({'error': 'Usuario no encontrado'}), 404
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error en verificación QR: {e}")
        return jsonify({'error': f'Error del servidor: {str(e)}'}), 500


def procesar_ingreso_alumno(alumno):
    """Procesa entrada o salida de alumno"""
    try:
        if not alumno:
            return jsonify({'error': 'Alumno no encontrado'}), 404
            
        if alumno.estado != 'Activo':
            return jsonify({
                'error': 'Alumno inactivo',
                'razon': 'Este alumno no está activo en el sistema'
            }), 403
        
        # ⭐ CORREGIDO: Buscar ingreso activo usando filter_by con None
        ingreso_activo = RegistroIngreso.query.filter_by(
            alumno_id=alumno.id,
            fecha_salida=None
        ).first()
        
        logger.info(f"🔍 Alumno {alumno.id} - Ingreso activo: {ingreso_activo is not None}")
        
        if ingreso_activo:
            # REGISTRAR SALIDA
            ingreso_activo.fecha_salida = datetime.utcnow()
            ingreso_activo.autorizado_por = current_user.email
            db.session.commit()
            
            logger.info(f"✅ SALIDA registrada para alumno {alumno.id}")
            
            AuditLog.log('SALIDA_ALUMNO', target=f"{alumno.nombre_completo} ({alumno.cedula})", 
                        user=current_user, detail=f"Salida registrada por {current_user.email}")
            
            return jsonify({
                'permitido': True,
                'tipo': 'SALIDA',
                'mensaje': f'✅ Salida registrada - {alumno.nombre_completo}',
                'alumno': {
                    'id': alumno.id,
                    'nombre': alumno.nombre_completo,
                    'cedula': alumno.cedula,
                    'programa': alumno.programa or '—',
                    'semestre': alumno.semestre or '—',
                    'foto': alumno.foto_url,
                    'tipo_usuario': 'Alumno'
                },
                'hora_entrada': format_colombia_datetime(ingreso_activo.fecha_ingreso, '%H:%M'),
                'hora_salida': format_colombia_datetime(datetime.utcnow(), '%H:%M'),
                'tiempo_estadia': ingreso_activo.tiempo_estadia
            })
        else:
            # REGISTRAR ENTRADA
            nuevo_ingreso = RegistroIngreso(
                alumno_id=alumno.id,
                fecha_ingreso=datetime.utcnow(),
                autorizado_por=current_user.email,
                ip_origen=request.remote_addr
            )
            db.session.add(nuevo_ingreso)
            db.session.commit()
            
            logger.info(f"✅ ENTRADA registrada para alumno {alumno.id}")
            
            AuditLog.log('ENTRADA_ALUMNO', target=f"{alumno.nombre_completo} ({alumno.cedula})",
                        user=current_user, detail=f"Entrada registrada por {current_user.email}")
            
            return jsonify({
                'permitido': True,
                'tipo': 'ENTRADA',
                'mensaje': f'✅ Entrada registrada - {alumno.nombre_completo}',
                'alumno': {
                    'id': alumno.id,
                    'nombre': alumno.nombre_completo,
                    'cedula': alumno.cedula,
                    'programa': alumno.programa or '—',
                    'semestre': alumno.semestre or '—',
                    'foto': alumno.foto_url,
                    'tipo_usuario': 'Alumno'
                },
                'hora_entrada': format_colombia_datetime(datetime.utcnow(), '%H:%M')
            })
            
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error procesando ingreso de alumno: {e}")
        return jsonify({'error': f'Error del servidor: {str(e)}'}), 500


def procesar_ingreso_docente(docente):
    """Procesa entrada o salida de docente"""
    try:
        if not docente:
            return jsonify({'error': 'Docente no encontrado'}), 404
            
        if docente.estado != 'Activo':
            return jsonify({
                'error': 'Docente inactivo',
                'razon': 'Este docente no está activo en el sistema'
            }), 403
        
        # ⭐ CORREGIDO: Buscar ingreso activo usando filter_by con None
        ingreso_activo = RegistroIngresoDocente.query.filter_by(
            docente_id=docente.id,
            fecha_salida=None
        ).first()
        
        logger.info(f"🔍 Docente {docente.id} - Ingreso activo: {ingreso_activo is not None}")
        
        if ingreso_activo:
            ingreso_activo.fecha_salida = datetime.utcnow()
            ingreso_activo.autorizado_por = current_user.email
            db.session.commit()
            
            logger.info(f"✅ SALIDA registrada para docente {docente.id}")
            
            AuditLog.log('SALIDA_DOCENTE', target=f"{docente.nombre_completo} ({docente.cedula})",
                        user=current_user, detail=f"Salida registrada por {current_user.email}")
            
            return jsonify({
                'permitido': True,
                'tipo': 'SALIDA',
                'mensaje': f'✅ Salida registrada - {docente.nombre_completo}',
                'alumno': {
                    'id': docente.id,
                    'nombre': docente.nombre_completo,
                    'cedula': docente.cedula,
                    'programa': docente.area or '—',
                    'semestre': docente.grado_militar or '—',
                    'foto': docente.foto_url,
                    'tipo_usuario': 'Docente'
                },
                'hora_entrada': format_colombia_datetime(ingreso_activo.fecha_ingreso, '%H:%M'),
                'hora_salida': format_colombia_datetime(datetime.utcnow(), '%H:%M'),
                'tiempo_estadia': ingreso_activo.tiempo_estadia
            })
        else:
            nuevo_ingreso = RegistroIngresoDocente(
                docente_id=docente.id,
                fecha_ingreso=datetime.utcnow(),
                autorizado_por=current_user.email,
                ip_origen=request.remote_addr
            )
            db.session.add(nuevo_ingreso)
            db.session.commit()
            
            logger.info(f"✅ ENTRADA registrada para docente {docente.id}")
            
            AuditLog.log('ENTRADA_DOCENTE', target=f"{docente.nombre_completo} ({docente.cedula})",
                        user=current_user, detail=f"Entrada registrada por {current_user.email}")
            
            return jsonify({
                'permitido': True,
                'tipo': 'ENTRADA',
                'mensaje': f'✅ Entrada registrada - {docente.nombre_completo}',
                'alumno': {
                    'id': docente.id,
                    'nombre': docente.nombre_completo,
                    'cedula': docente.cedula,
                    'programa': docente.area or '—',
                    'semestre': docente.grado_militar or '—',
                    'foto': docente.foto_url,
                    'tipo_usuario': 'Docente'
                },
                'hora_entrada': format_colombia_datetime(datetime.utcnow(), '%H:%M')
            })
            
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error procesando ingreso de docente: {e}")
        return jsonify({'error': f'Error del servidor: {str(e)}'}), 500


# ============================================================
# 📊 EXPORTACIONES PROFESIONALES
# ============================================================

@control_bp.route('/exportar/historial/<formato>')
@login_required
def exportar_historial(formato):
    """Exporta el historial de ingresos en Excel o CSV"""
    try:
        fecha_str = request.args.get('fecha', '')
        tipo = request.args.get('tipo', 'todos')
        
        if fecha_str:
            try:
                fecha = datetime.strptime(fecha_str, '%Y-%m-%d')
                fecha_inicio = COLOMBIA_TZ.localize(fecha.replace(hour=0, minute=0, second=0))
                fecha_fin = COLOMBIA_TZ.localize(fecha.replace(hour=23, minute=59, second=59))
                fecha_inicio_utc = fecha_inicio.astimezone(pytz.UTC)
                fecha_fin_utc = fecha_fin.astimezone(pytz.UTC)
            except:
                fecha_inicio_utc = None
                fecha_fin_utc = None
        else:
            fecha_inicio_utc = None
            fecha_fin_utc = None
        
        registros = []
        
        if tipo in ['todos', 'alumnos']:
            query_alumnos = RegistroIngreso.query
            if fecha_inicio_utc and fecha_fin_utc:
                query_alumnos = query_alumnos.filter(
                    RegistroIngreso.fecha_ingreso >= fecha_inicio_utc,
                    RegistroIngreso.fecha_ingreso <= fecha_fin_utc
                )
            registros_alumnos = query_alumnos.order_by(desc(RegistroIngreso.fecha_ingreso)).all()
            for r in registros_alumnos:
                registros.append({
                    'id': r.id,
                    'nombre': r.alumno.nombre_completo,
                    'cedula': r.alumno.cedula,
                    'programa': r.alumno.programa or '—',
                    'semestre': r.alumno.semestre or '—',
                    'fecha_ingreso': r.fecha_ingreso,
                    'fecha_salida': r.fecha_salida,
                    'autorizado_por': r.autorizado_por or '—',
                    'tipo': 'Alumno',
                    'estado': 'Dentro' if r.esta_dentro else 'Fuera',
                    'tiempo': r.tiempo_estadia if not r.esta_dentro else 'En curso'
                })
        
        if tipo in ['todos', 'docentes']:
            query_docentes = RegistroIngresoDocente.query
            if fecha_inicio_utc and fecha_fin_utc:
                query_docentes = query_docentes.filter(
                    RegistroIngresoDocente.fecha_ingreso >= fecha_inicio_utc,
                    RegistroIngresoDocente.fecha_ingreso <= fecha_fin_utc
                )
            registros_docentes = query_docentes.order_by(desc(RegistroIngresoDocente.fecha_ingreso)).all()
            for r in registros_docentes:
                registros.append({
                    'id': r.id,
                    'nombre': r.docente.nombre_completo,
                    'cedula': r.docente.cedula,
                    'programa': r.docente.area or '—',
                    'semestre': r.docente.grado_militar or '—',
                    'fecha_ingreso': r.fecha_ingreso,
                    'fecha_salida': r.fecha_salida,
                    'autorizado_por': r.autorizado_por or '—',
                    'tipo': 'Docente',
                    'estado': 'Dentro' if r.esta_dentro else 'Fuera',
                    'tiempo': r.tiempo_estadia if not r.esta_dentro else 'En curso'
                })
        
        registros.sort(key=lambda x: x['fecha_ingreso'], reverse=True)
        
        if formato == 'csv':
            return exportar_csv_historial(registros)
        elif formato == 'excel':
            return exportar_excel_historial(registros)
        else:
            return jsonify({'error': 'Formato no soportado'}), 400
            
    except Exception as e:
        logger.error(f"Error exportando historial: {e}")
        flash('Error al exportar datos', 'danger')
        return redirect(url_for('control.historial'))


def exportar_csv_historial(registros):
    """Exporta historial a CSV profesional"""
    output = StringIO()
    writer = csv.writer(output, delimiter=';', quoting=csv.QUOTE_ALL)
    
    writer.writerow([
        'ID', 'Tipo', 'Nombre', 'Cédula', 'Programa', 'Semestre/Grado',
        'Fecha Entrada', 'Hora Entrada', 'Fecha Salida', 'Hora Salida',
        'Tiempo Estadía', 'Estado', 'Autorizado por'
    ])
    
    for r in registros:
        writer.writerow([
            r['id'],
            r['tipo'],
            r['nombre'],
            r['cedula'],
            r['programa'],
            r['semestre'],
            format_colombia_datetime(r['fecha_ingreso'], '%d/%m/%Y'),
            format_colombia_datetime(r['fecha_ingreso'], '%H:%M'),
            format_colombia_datetime(r['fecha_salida'], '%d/%m/%Y') if r['fecha_salida'] else '—',
            format_colombia_datetime(r['fecha_salida'], '%H:%M') if r['fecha_salida'] else '—',
            r['tiempo'],
            r['estado'],
            r['autorizado_por']
        ])
    
    fecha_str = datetime.now(COLOMBIA_TZ).strftime('%Y%m%d_%H%M')
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={
            'Content-Disposition': f'attachment; filename=historial_ingresos_{fecha_str}.csv',
            'Content-Type': 'text/csv; charset=utf-8-sig'
        }
    )


def exportar_excel_historial(registros):
    """Exporta historial a Excel profesional con formato"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Historial de Ingresos'
    
    header_font = Font(name='Segoe UI', size=11, bold=True, color='FFFFFF')
    header_fill = PatternFill(start_color='0D1F4E', end_color='0D1F4E', fill_type='solid')
    header_alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    
    border_style = Border(
        left=Side(style='thin', color='CCCCCC'),
        right=Side(style='thin', color='CCCCCC'),
        top=Side(style='thin', color='CCCCCC'),
        bottom=Side(style='thin', color='CCCCCC')
    )
    
    headers = ['ID', 'Tipo', 'Nombre', 'Cédula', 'Programa', 'Semestre/Grado',
               'Fecha Entrada', 'Hora Entrada', 'Fecha Salida', 'Hora Salida',
               'Tiempo Estadía', 'Estado', 'Autorizado por']
    
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
        cell.border = border_style
    
    for row_idx, r in enumerate(registros, 2):
        ws.cell(row=row_idx, column=1, value=r['id'])
        ws.cell(row=row_idx, column=2, value=r['tipo'])
        ws.cell(row=row_idx, column=3, value=r['nombre'])
        ws.cell(row=row_idx, column=4, value=r['cedula'])
        ws.cell(row=row_idx, column=5, value=r['programa'])
        ws.cell(row=row_idx, column=6, value=r['semestre'])
        ws.cell(row=row_idx, column=7, value=format_colombia_datetime(r['fecha_ingreso'], '%d/%m/%Y'))
        ws.cell(row=row_idx, column=8, value=format_colombia_datetime(r['fecha_ingreso'], '%H:%M'))
        ws.cell(row=row_idx, column=9, value=format_colombia_datetime(r['fecha_salida'], '%d/%m/%Y') if r['fecha_salida'] else '—')
        ws.cell(row=row_idx, column=10, value=format_colombia_datetime(r['fecha_salida'], '%H:%M') if r['fecha_salida'] else '—')
        ws.cell(row=row_idx, column=11, value=r['tiempo'])
        ws.cell(row=row_idx, column=12, value=r['estado'])
        ws.cell(row=row_idx, column=13, value=r['autorizado_por'])
        
        if r['estado'] == 'Dentro':
            ws.cell(row=row_idx, column=12).fill = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')
            ws.cell(row=row_idx, column=12).font = Font(color='006100')
    
    column_widths = {
        'A': 8, 'B': 12, 'C': 30, 'D': 18, 'E': 35, 'F': 18,
        'G': 15, 'H': 12, 'I': 15, 'J': 12, 'K': 15, 'L': 12, 'M': 20
    }
    for col_letter, width in column_widths.items():
        ws.column_dimensions[col_letter].width = width
    
    table_ref = f"A1:{get_column_letter(len(headers))}{len(registros) + 1}"
    table = Table(displayName="HistorialIngresos", ref=table_ref)
    table.tableStyleInfo = TableStyleInfo(
        name="TableStyleMedium9",
        showFirstColumn=False,
        showLastColumn=False,
        showRowStripes=True,
        showColumnStripes=False
    )
    ws.add_table(table)
    
    fecha_str = datetime.now(COLOMBIA_TZ).strftime('%Y%m%d_%H%M')
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    
    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f'historial_ingresos_{fecha_str}.xlsx'
    )


@control_bp.route('/exportar/alumnos/<formato>')
@login_required
def exportar_alumnos(formato):
    """Exporta todos los alumnos a Excel o CSV"""
    try:
        alumnos = Alumno.query.order_by(Alumno.nombres).all()
        
        datos = []
        for a in alumnos:
            total_ingresos = RegistroIngreso.query.filter_by(alumno_id=a.id).count()
            ingresos_hoy = RegistroIngreso.query.filter(
                RegistroIngreso.alumno_id == a.id,
                func.date(RegistroIngreso.fecha_ingreso) == func.date(func.now())
            ).count()
            dentro = a.tiene_ingreso_activo
            
            datos.append({
                'id': a.id,
                'nombres': a.nombres,
                'apellidos': a.apellidos,
                'nombre_completo': a.nombre_completo,
                'cedula': a.cedula,
                'celular': a.celular or '—',
                'programa': a.programa or '—',
                'semestre': a.semestre or '—',
                'estado': a.estado,
                'email': a.user.email if a.user else '—',
                'total_ingresos': total_ingresos,
                'ingresos_hoy': ingresos_hoy,
                'actualmente': 'Dentro' if dentro else 'Fuera',
                'created_at': a.created_at
            })
        
        if formato == 'csv':
            return exportar_csv_alumnos(datos)
        elif formato == 'excel':
            return exportar_excel_alumnos(datos)
        else:
            return jsonify({'error': 'Formato no soportado'}), 400
            
    except Exception as e:
        logger.error(f"Error exportando alumnos: {e}")
        flash('Error al exportar datos', 'danger')
        return redirect(url_for('admin.listar_alumnos'))


def exportar_csv_alumnos(datos):
    """Exporta alumnos a CSV"""
    output = StringIO()
    writer = csv.writer(output, delimiter=';', quoting=csv.QUOTE_ALL)
    
    writer.writerow([
        'ID', 'Nombres', 'Apellidos', 'Nombre Completo', 'Cédula', 'Celular',
        'Programa', 'Semestre', 'Estado', 'Email', 'Total Ingresos',
        'Ingresos Hoy', 'Actualmente', 'Fecha Registro'
    ])
    
    for d in datos:
        writer.writerow([
            d['id'], d['nombres'], d['apellidos'], d['nombre_completo'],
            d['cedula'], d['celular'], d['programa'], d['semestre'],
            d['estado'], d['email'], d['total_ingresos'],
            d['ingresos_hoy'], d['actualmente'],
            format_colombia_datetime(d['created_at'], '%d/%m/%Y %H:%M')
        ])
    
    fecha_str = datetime.now(COLOMBIA_TZ).strftime('%Y%m%d_%H%M')
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={
            'Content-Disposition': f'attachment; filename=alumnos_{fecha_str}.csv',
            'Content-Type': 'text/csv; charset=utf-8-sig'
        }
    )


def exportar_excel_alumnos(datos):
    """Exporta alumnos a Excel profesional"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Alumnos'
    
    header_font = Font(name='Segoe UI', size=11, bold=True, color='FFFFFF')
    header_fill = PatternFill(start_color='E87722', end_color='E87722', fill_type='solid')
    header_alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    
    headers = ['ID', 'Nombres', 'Apellidos', 'Nombre Completo', 'Cédula', 'Celular',
               'Programa', 'Semestre', 'Estado', 'Email', 'Total Ingresos',
               'Ingresos Hoy', 'Actualmente', 'Fecha Registro']
    
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
    
    for row_idx, d in enumerate(datos, 2):
        ws.cell(row=row_idx, column=1, value=d['id'])
        ws.cell(row=row_idx, column=2, value=d['nombres'])
        ws.cell(row=row_idx, column=3, value=d['apellidos'])
        ws.cell(row=row_idx, column=4, value=d['nombre_completo'])
        ws.cell(row=row_idx, column=5, value=d['cedula'])
        ws.cell(row=row_idx, column=6, value=d['celular'])
        ws.cell(row=row_idx, column=7, value=d['programa'])
        ws.cell(row=row_idx, column=8, value=d['semestre'])
        ws.cell(row=row_idx, column=9, value=d['estado'])
        ws.cell(row=row_idx, column=10, value=d['email'])
        ws.cell(row=row_idx, column=11, value=d['total_ingresos'])
        ws.cell(row=row_idx, column=12, value=d['ingresos_hoy'])
        ws.cell(row=row_idx, column=13, value=d['actualmente'])
        ws.cell(row=row_idx, column=14, value=format_colombia_datetime(d['created_at'], '%d/%m/%Y %H:%M'))
        
        if d['estado'] == 'Activo':
            ws.cell(row=row_idx, column=9).fill = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')
        else:
            ws.cell(row=row_idx, column=9).fill = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
    
    column_widths = {
        'A': 8, 'B': 20, 'C': 20, 'D': 30, 'E': 18, 'F': 15,
        'G': 35, 'H': 18, 'I': 12, 'J': 30, 'K': 15, 'L': 15, 'M': 12, 'N': 20
    }
    for col_letter, width in column_widths.items():
        ws.column_dimensions[col_letter].width = width
    
    fecha_str = datetime.now(COLOMBIA_TZ).strftime('%Y%m%d_%H%M')
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    
    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f'alumnos_{fecha_str}.xlsx'
    )


@control_bp.route('/exportar/docentes/<formato>')
@login_required
def exportar_docentes(formato):
    """Exporta todos los docentes a Excel o CSV"""
    try:
        docentes = Docente.query.order_by(Docente.nombres).all()
        
        datos = []
        for d in docentes:
            total_ingresos = RegistroIngresoDocente.query.filter_by(docente_id=d.id).count()
            ingresos_hoy = RegistroIngresoDocente.query.filter(
                RegistroIngresoDocente.docente_id == d.id,
                func.date(RegistroIngresoDocente.fecha_ingreso) == func.date(func.now())
            ).count()
            dentro = d.tiene_ingreso_activo
            
            datos.append({
                'id': d.id,
                'nombres': d.nombres,
                'apellidos': d.apellidos,
                'nombre_completo': d.nombre_completo,
                'cedula': d.cedula,
                'celular': d.celular or '—',
                'area': d.area or '—',
                'grado_militar': d.grado_militar or '—',
                'estado': d.estado,
                'email': d.user.email if d.user else '—',
                'total_ingresos': total_ingresos,
                'ingresos_hoy': ingresos_hoy,
                'actualmente': 'Dentro' if dentro else 'Fuera',
                'created_at': d.created_at
            })
        
        if formato == 'csv':
            return exportar_csv_docentes(datos)
        elif formato == 'excel':
            return exportar_excel_docentes(datos)
        else:
            return jsonify({'error': 'Formato no soportado'}), 400
            
    except Exception as e:
        logger.error(f"Error exportando docentes: {e}")
        flash('Error al exportar datos', 'danger')
        return redirect(url_for('admin.listar_docentes'))


def exportar_csv_docentes(datos):
    """Exporta docentes a CSV"""
    output = StringIO()
    writer = csv.writer(output, delimiter=';', quoting=csv.QUOTE_ALL)
    
    writer.writerow([
        'ID', 'Nombres', 'Apellidos', 'Nombre Completo', 'Cédula', 'Celular',
        'Área', 'Grado Militar', 'Estado', 'Email', 'Total Ingresos',
        'Ingresos Hoy', 'Actualmente', 'Fecha Registro'
    ])
    
    for d in datos:
        writer.writerow([
            d['id'], d['nombres'], d['apellidos'], d['nombre_completo'],
            d['cedula'], d['celular'], d['area'], d['grado_militar'],
            d['estado'], d['email'], d['total_ingresos'],
            d['ingresos_hoy'], d['actualmente'],
            format_colombia_datetime(d['created_at'], '%d/%m/%Y %H:%M')
        ])
    
    fecha_str = datetime.now(COLOMBIA_TZ).strftime('%Y%m%d_%H%M')
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={
            'Content-Disposition': f'attachment; filename=docentes_{fecha_str}.csv',
            'Content-Type': 'text/csv; charset=utf-8-sig'
        }
    )


def exportar_excel_docentes(datos):
    """Exporta docentes a Excel profesional"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Docentes'
    
    header_font = Font(name='Segoe UI', size=11, bold=True, color='FFFFFF')
    header_fill = PatternFill(start_color='0D1F4E', end_color='0D1F4E', fill_type='solid')
    header_alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    
    headers = ['ID', 'Nombres', 'Apellidos', 'Nombre Completo', 'Cédula', 'Celular',
               'Área', 'Grado Militar', 'Estado', 'Email', 'Total Ingresos',
               'Ingresos Hoy', 'Actualmente', 'Fecha Registro']
    
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
    
    for row_idx, d in enumerate(datos, 2):
        ws.cell(row=row_idx, column=1, value=d['id'])
        ws.cell(row=row_idx, column=2, value=d['nombres'])
        ws.cell(row=row_idx, column=3, value=d['apellidos'])
        ws.cell(row=row_idx, column=4, value=d['nombre_completo'])
        ws.cell(row=row_idx, column=5, value=d['cedula'])
        ws.cell(row=row_idx, column=6, value=d['celular'])
        ws.cell(row=row_idx, column=7, value=d['area'])
        ws.cell(row=row_idx, column=8, value=d['grado_militar'])
        ws.cell(row=row_idx, column=9, value=d['estado'])
        ws.cell(row=row_idx, column=10, value=d['email'])
        ws.cell(row=row_idx, column=11, value=d['total_ingresos'])
        ws.cell(row=row_idx, column=12, value=d['ingresos_hoy'])
        ws.cell(row=row_idx, column=13, value=d['actualmente'])
        ws.cell(row=row_idx, column=14, value=format_colombia_datetime(d['created_at'], '%d/%m/%Y %H:%M'))
        
        if d['estado'] == 'Activo':
            ws.cell(row=row_idx, column=9).fill = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')
        else:
            ws.cell(row=row_idx, column=9).fill = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
    
    column_widths = {
        'A': 8, 'B': 20, 'C': 20, 'D': 30, 'E': 18, 'F': 15,
        'G': 35, 'H': 18, 'I': 12, 'J': 30, 'K': 15, 'L': 15, 'M': 12, 'N': 20
    }
    for col_letter, width in column_widths.items():
        ws.column_dimensions[col_letter].width = width
    
    fecha_str = datetime.now(COLOMBIA_TZ).strftime('%Y%m%d_%H%M')
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    
    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f'docentes_{fecha_str}.xlsx'
    )
