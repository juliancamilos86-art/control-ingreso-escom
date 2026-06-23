from app import db, login_manager
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
import secrets
import hashlib


class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id            = db.Column(db.Integer, primary_key=True)
    email         = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role          = db.Column(db.String(30), nullable=False)
    activo        = db.Column(db.Boolean, default=True, nullable=False)
    # Security fields
    failed_logins      = db.Column(db.Integer, default=0, nullable=False)
    locked_until       = db.Column(db.DateTime, nullable=True)
    last_login         = db.Column(db.DateTime, nullable=True)
    last_login_ip      = db.Column(db.String(45), nullable=True)
    password_changed   = db.Column(db.DateTime, default=datetime.utcnow)
    session_token      = db.Column(db.String(64), nullable=True)   # rotating token
    created_at         = db.Column(db.DateTime, default=datetime.utcnow)

    alumno  = db.relationship('Alumno',  back_populates='user', uselist=False, cascade='all, delete-orphan')
    docente = db.relationship('Docente', back_populates='user', uselist=False, cascade='all, delete-orphan')
    audit_logs = db.relationship('AuditLog', back_populates='user', cascade='all, delete-orphan')

    def set_password(self, password):
        """Hash with scrypt via Werkzeug (very secure)."""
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
        # Lock after 5 failed attempts for 15 minutes
        from datetime import timedelta
        if self.failed_logins >= 5:
            self.locked_until = datetime.utcnow() + timedelta(minutes=15)

    def register_success_login(self, ip=None):
        self.failed_logins = 0
        self.locked_until = None
        self.last_login = datetime.utcnow()
        self.last_login_ip = ip
        self.session_token = secrets.token_hex(32)

    def get_id(self):
        """Flask-Login: include rotating token so old sessions are invalidated."""
        return f"{self.id}:{self.session_token or ''}"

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
    qr_secret       = db.Column(db.String(64))   # HMAC secret for QR validation
    estado          = db.Column(db.String(20), default='Activo')
    created_at      = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at      = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user     = db.relationship('User', back_populates='alumno')
    ingresos = db.relationship('RegistroIngreso', back_populates='alumno', cascade='all, delete-orphan')

    @property
    def nombre_completo(self):
        return f'{self.nombres} {self.apellidos}'

    def generate_qr_secret(self):
        self.qr_secret = secrets.token_hex(32)

    def get_qr_payload(self):
        """Returns a signed payload: id:hmac so QR cannot be forged."""
        if not self.qr_secret:
            self.generate_qr_secret()
        mac = hashlib.sha256(f"{self.id}:{self.qr_secret}".encode()).hexdigest()[:16]
        return f"{self.id}:{mac}"

    def verify_qr_payload(self, payload):
        try:
            parts = payload.split(':')
            if len(parts) != 2:
                return False
            aid, mac = parts
            if int(aid) != self.id:
                return False
            expected = hashlib.sha256(f"{self.id}:{self.qr_secret}".encode()).hexdigest()[:16]
            return secrets.compare_digest(mac, expected)
        except Exception:
            return False

    @property
    def tiene_ingreso_activo(self):
        """Verifica si el alumno tiene un ingreso activo (sin salida)"""
        return RegistroIngreso.query.filter(
            RegistroIngreso.alumno_id == self.id,
            RegistroIngreso.fecha_salida.is_(None)
        ).first() is not None

    @property
    def ingreso_activo(self):
        """Retorna el ingreso activo (sin salida) si existe"""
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
    estado          = db.Column(db.String(20), default='Activo')
    created_at      = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at      = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship('User', back_populates='docente')

    @property
    def nombre_completo(self):
        return f'{self.nombres} {self.apellidos}'


class RegistroIngreso(db.Model):
    __tablename__ = 'registros_ingreso'

    id              = db.Column(db.Integer, primary_key=True)
    alumno_id       = db.Column(db.Integer, db.ForeignKey('alumnos.id'), nullable=False, index=True)
    fecha_ingreso   = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    fecha_salida    = db.Column(db.DateTime, nullable=True)  # ⭐ NUEVO: campo para salida
    autorizado_por  = db.Column(db.String(100))
    ip_origen       = db.Column(db.String(45))
    observaciones   = db.Column(db.Text)

    alumno = db.relationship('Alumno', back_populates='ingresos')

    @property
    def esta_dentro(self):
        """Verifica si el usuario aún no ha salido"""
        return self.fecha_salida is None

    @property
    def tipo(self):
        """Retorna 'Entrada' o 'Salida' según corresponda"""
        return 'Salida' if self.fecha_salida else 'Entrada'

    @property
    def tiempo_estadia(self):
        """Calcula el tiempo de estadía si ya salió"""
        if self.fecha_salida:
            delta = self.fecha_salida - self.fecha_ingreso
            horas = delta.total_seconds() // 3600
            minutos = (delta.total_seconds() % 3600) // 60
            return f"{int(horas)}h {int(minutos)}m"
        return "En curso"

    def registrar_salida(self, autorizado_por=None):
        """Registra la salida del alumno"""
        self.fecha_salida = datetime.utcnow()
        if autorizado_por:
            self.autorizado_por = autorizado_por

    def __repr__(self):
        estado = "Dentro" if self.esta_dentro else "Fuera"
        return f'<RegistroIngreso {self.alumno.nombre_completo} - {estado}>'


class AuditLog(db.Model):
    """Security audit trail — every sensitive action is logged."""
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

    user = db.relationship('User', back_populates='audit_logs')

    @staticmethod
    def log(action, target=None, success=True, detail=None, user=None):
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
        )
        db.session.add(entry)
        # commit is handled by caller's session commit
