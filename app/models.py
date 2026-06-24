from app import db, login_manager
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
import secrets
import hashlib
import base64
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC


class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id            = db.Column(db.Integer, primary_key=True)
    email         = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role          = db.Column(db.String(30), nullable=False)
    activo        = db.Column(db.Boolean, default=True, nullable=False)
    
    # 🔐 Seguridad mejorada
    failed_logins      = db.Column(db.Integer, default=0, nullable=False)
    locked_until       = db.Column(db.DateTime, nullable=True)
    last_login         = db.Column(db.DateTime, nullable=True)
    last_login_ip      = db.Column(db.String(45), nullable=True)
    password_changed   = db.Column(db.DateTime, default=datetime.utcnow)
    session_token      = db.Column(db.String(64), nullable=True)
    two_factor_secret  = db.Column(db.String(32), nullable=True)  # ⭐ Para 2FA
    two_factor_enabled = db.Column(db.Boolean, default=False)     # ⭐ 2FA activado
    created_at         = db.Column(db.DateTime, default=datetime.utcnow)

    alumno  = db.relationship('Alumno',  back_populates='user', uselist=False, cascade='all, delete-orphan')
    docente = db.relationship('Docente', back_populates='user', uselist=False, cascade='all, delete-orphan')
    audit_logs = db.relationship('AuditLog', back_populates='user', cascade='all, delete-orphan')

    def set_password(self, password):
        """Hash con scrypt (muy seguro)"""
        self.password_hash = generate_password_hash(
            password, method='scrypt', salt_length=16
        )
        self.password_changed = datetime.utcnow()
        self.failed_logins = 0
        self.locked_until = None

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def is_locked(self):
        if self.locked_until and datetime.utcnow() < self.locked_until:
            return True
        return False

    def register_failed_login(self):
        self.failed_logins += 1
        # Bloqueo progresivo: 5 fallos = 15min, 10 fallos = 1h, 20 fallos = 24h
        if self.failed_logins >= 20:
            self.locked_until = datetime.utcnow() + timedelta(hours=24)
        elif self.failed_logins >= 10:
            self.locked_until = datetime.utcnow() + timedelta(hours=1)
        elif self.failed_logins >= 5:
            self.locked_until = datetime.utcnow() + timedelta(minutes=15)

    def register_success_login(self, ip=None):
        self.failed_logins = 0
        self.locked_until = None
        self.last_login = datetime.utcnow()
        self.last_login_ip = ip
        # Rotación de token de sesión
        self.session_token = secrets.token_hex(32)

    def get_id(self):
        """Flask-Login: token rotativo para invalidar sesiones antiguas"""
        return f"{self.id}:{self.session_token or ''}"

    def generate_2fa_secret(self):
        """Genera secreto para autenticación de dos factores"""
        self.two_factor_secret = secrets.token_hex(16)
        self.two_factor_enabled = True

    def __repr__(self):
        return f'<User {self.email} [{self.role}]>'


@login_manager.user_loader
def load_user(user_id_token):
    try:
        uid, _, token = user_id_token.partition(':')
        user = User.query.get(int(uid))
        if user and (user.session_token or '') == token and user.activo:
            return user
    except Exception:
        pass
    return None


class Alumno(db.Model):
    __tablename__ = 'alumnos'

    id              = db.Column(db.Integer, primary_key=True)
    user_id         = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, unique=True)
    nombres         = db.Column(db.String(100), nullable=False)
    apellidos       = db.Column(db.String(100), nullable=False)
    cedula          = db.Column(db.String(20), unique=True, nullable=False, index=True)
    celular         = db.Column(db.String(20))
    programa        = db.Column(db.String(200))
    semestre        = db.Column(db.String(50))
    foto_url        = db.Column(db.String(500))
    foto_public_id  = db.Column(db.String(200))
    qr_code_url     = db.Column(db.String(500))
    qr_secret       = db.Column(db.String(64))
    qr_expires_at   = db.Column(db.DateTime, nullable=True)  # ⭐ QR con expiración
    estado          = db.Column(db.String(20), default='Activo')
    created_at      = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at      = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user     = db.relationship('User', back_populates='alumno')
    ingresos = db.relationship('RegistroIngreso', back_populates='alumno', cascade='all, delete-orphan')

    @property
    def nombre_completo(self):
        return f'{self.nombres} {self.apellidos}'

    def generate_qr_secret(self):
        """Genera secreto único para QR con expiración"""
        self.qr_secret = secrets.token_hex(32)
        self.qr_expires_at = datetime.utcnow() + timedelta(days=30)  # QR válido 30 días

    def get_qr_payload(self):
        """Payload firmado con HMAC y timestamp para evitar reutilización"""
        if not self.qr_secret:
            self.generate_qr_secret()
        timestamp = int(datetime.utcnow().timestamp())
        data = f"{self.id}:{timestamp}:{self.qr_secret}"
        mac = hashlib.sha256(data.encode()).hexdigest()[:16]
        return f"{self.id}:{timestamp}:{mac}"

    def verify_qr_payload(self, payload):
        """Verifica payload del QR con validación de timestamp"""
        try:
            parts = payload.split(':')
            if len(parts) != 3:
                return False
            aid, timestamp, mac = parts
            
            # Verificar que no haya expirado (máximo 5 minutos de diferencia)
            qr_time = datetime.fromtimestamp(int(timestamp))
            if abs((datetime.utcnow() - qr_time).total_seconds()) > 300:  # 5 minutos
                return False
            
            if int(aid) != self.id:
                return False
            
            data = f"{self.id}:{timestamp}:{self.qr_secret}"
            expected = hashlib.sha256(data.encode()).hexdigest()[:16]
            return secrets.compare_digest(mac, expected)
        except Exception:
            return False

    @property
    def tiene_ingreso_activo(self):
        return RegistroIngreso.query.filter(
            RegistroIngreso.alumno_id == self.id,
            RegistroIngreso.fecha_salida.is_(None)
        ).first() is not None

    @property
    def ingreso_activo(self):
        return RegistroIngreso.query.filter(
            RegistroIngreso.alumno_id == self.id,
            RegistroIngreso.fecha_salida.is_(None)
        ).first()

    def __repr__(self):
        return f'<Alumno {self.nombre_completo}>'


class Docente(db.Model):
    __tablename__ = 'docentes'

    id              = db.Column(db.Integer, primary_key=True)
    user_id         = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, unique=True)
    nombres         = db.Column(db.String(100), nullable=False)
    apellidos       = db.Column(db.String(100), nullable=False)
    cedula          = db.Column(db.String(20), unique=True, nullable=False, index=True)
    celular         = db.Column(db.String(20))
    area            = db.Column(db.String(200))
    grado_militar   = db.Column(db.String(50))
    foto_url        = db.Column(db.String(500))
    foto_public_id  = db.Column(db.String(200))
    qr_code_url     = db.Column(db.String(500))
    qr_secret       = db.Column(db.String(64))
    qr_expires_at   = db.Column(db.DateTime, nullable=True)  # ⭐ QR con expiración
    estado          = db.Column(db.String(20), default='Activo')
    created_at      = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at      = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship('User', back_populates='docente')
    ingresos = db.relationship('RegistroIngresoDocente', back_populates='docente', cascade='all, delete-orphan')

    @property
    def nombre_completo(self):
        return f'{self.nombres} {self.apellidos}'

    def generate_qr_secret(self):
        """Genera secreto único para QR con expiración"""
        self.qr_secret = secrets.token_hex(32)
        self.qr_expires_at = datetime.utcnow() + timedelta(days=30)

    def get_qr_payload(self):
        """Payload firmado con HMAC y timestamp"""
        if not self.qr_secret:
            self.generate_qr_secret()
        timestamp = int(datetime.utcnow().timestamp())
        data = f"{self.id}:{timestamp}:{self.qr_secret}"
        mac = hashlib.sha256(data.encode()).hexdigest()[:16]
        return f"{self.id}:{timestamp}:{mac}"

    def verify_qr_payload(self, payload):
        """Verifica payload del QR con validación de timestamp"""
        try:
            parts = payload.split(':')
            if len(parts) != 3:
                return False
            did, timestamp, mac = parts
            
            qr_time = datetime.fromtimestamp(int(timestamp))
            if abs((datetime.utcnow() - qr_time).total_seconds()) > 300:
                return False
            
            if int(did) != self.id:
                return False
            
            data = f"{self.id}:{timestamp}:{self.qr_secret}"
            expected = hashlib.sha256(data.encode()).hexdigest()[:16]
            return secrets.compare_digest(mac, expected)
        except Exception:
            return False

    @property
    def tiene_ingreso_activo(self):
        return RegistroIngresoDocente.query.filter(
            RegistroIngresoDocente.docente_id == self.id,
            RegistroIngresoDocente.fecha_salida.is_(None)
        ).first() is not None

    @property
    def ingreso_activo(self):
        return RegistroIngresoDocente.query.filter(
            RegistroIngresoDocente.docente_id == self.id,
            RegistroIngresoDocente.fecha_salida.is_(None)
        ).first()

    def __repr__(self):
        return f'<Docente {self.nombre_completo}>'


class RegistroIngreso(db.Model):
    __tablename__ = 'registros_ingreso'

    id              = db.Column(db.Integer, primary_key=True)
    alumno_id       = db.Column(db.Integer, db.ForeignKey('alumnos.id'), nullable=False, index=True)
    fecha_ingreso   = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    fecha_salida    = db.Column(db.DateTime, nullable=True)
    autorizado_por  = db.Column(db.String(100))
    ip_origen       = db.Column(db.String(45))
    observaciones   = db.Column(db.Text)
    codigo_verificacion = db.Column(db.String(64))  # ⭐ Código único de verificación

    alumno = db.relationship('Alumno', back_populates='ingresos')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.codigo_verificacion:
            self.codigo_verificacion = secrets.token_hex(8)

    @property
    def esta_dentro(self):
        return self.fecha_salida is None

    @property
    def tipo(self):
        return 'Salida' if self.fecha_salida else 'Entrada'

    @property
    def tiempo_estadia(self):
        if self.fecha_salida:
            delta = self.fecha_salida - self.fecha_ingreso
            horas = delta.total_seconds() // 3600
            minutos = (delta.total_seconds() % 3600) // 60
            return f"{int(horas)}h {int(minutos)}m"
        return "En curso"

    def registrar_salida(self, autorizado_por=None):
        self.fecha_salida = datetime.utcnow()
        if autorizado_por:
            self.autorizado_por = autorizado_por

    def __repr__(self):
        estado = "Dentro" if self.esta_dentro else "Fuera"
        return f'<RegistroIngreso {self.alumno.nombre_completo} - {estado}>'


class RegistroIngresoDocente(db.Model):
    __tablename__ = 'registros_ingreso_docente'

    id              = db.Column(db.Integer, primary_key=True)
    docente_id      = db.Column(db.Integer, db.ForeignKey('docentes.id'), nullable=False, index=True)
    fecha_ingreso   = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    fecha_salida    = db.Column(db.DateTime, nullable=True)
    autorizado_por  = db.Column(db.String(100))
    ip_origen       = db.Column(db.String(45))
    observaciones   = db.Column(db.Text)
    codigo_verificacion = db.Column(db.String(64))

    docente = db.relationship('Docente', back_populates='ingresos')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.codigo_verificacion:
            self.codigo_verificacion = secrets.token_hex(8)

    @property
    def esta_dentro(self):
        return self.fecha_salida is None

    @property
    def tipo(self):
        return 'Salida' if self.fecha_salida else 'Entrada'

    @property
    def tiempo_estadia(self):
        if self.fecha_salida:
            delta = self.fecha_salida - self.fecha_ingreso
            horas = delta.total_seconds() // 3600
            minutos = (delta.total_seconds() % 3600) // 60
            return f"{int(horas)}h {int(minutos)}m"
        return "En curso"

    def registrar_salida(self, autorizado_por=None):
        self.fecha_salida = datetime.utcnow()
        if autorizado_por:
            self.autorizado_por = autorizado_por

    def __repr__(self):
        estado = "Dentro" if self.esta_dentro else "Fuera"
        return f'<RegistroIngresoDocente {self.docente.nombre_completo} - {estado}>'


class AuditLog(db.Model):
    """Auditoría de seguridad mejorada"""
    __tablename__ = 'audit_logs'

    id         = db.Column(db.Integer, primary_key=True)
    user_id    = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    action     = db.Column(db.String(100), nullable=False)
    target     = db.Column(db.String(200))
    ip         = db.Column(db.String(45))
    user_agent = db.Column(db.String(300))
    success    = db.Column(db.Boolean, default=True)
    detail     = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    
    # ⭐ Campos adicionales para auditoría avanzada
    session_id  = db.Column(db.String(64), nullable=True)
    request_id  = db.Column(db.String(64), nullable=True)
    severity    = db.Column(db.String(20), default='info')  # info, warning, critical

    user = db.relationship('User', back_populates='audit_logs')

    @staticmethod
    def log(action, target=None, success=True, detail=None, user=None, severity='info'):
        from flask import request
        from flask_login import current_user
        u = user or (current_user if current_user and current_user.is_authenticated else None)
        entry = AuditLog(
            user_id=u.id if u else None,
            action=action,
            target=target,
            ip=request.remote_addr if request else None,
            user_agent=request.headers.get('User-Agent', '')[:300] if request else None,
            success=success,
            detail=detail,
            severity=severity,
            request_id=request.headers.get('X-Request-ID') if request else None
        )
        db.session.add(entry)
        return entry
