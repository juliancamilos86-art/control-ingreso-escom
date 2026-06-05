"""
Inicialización de base de datos — ejecutar UNA sola vez:
    python init_db.py
"""
import os, sys

# Load .env manually before importing app
env_path = os.path.join(os.path.dirname(__file__), '.env')
if os.path.exists(env_path):
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, _, v = line.partition('=')
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

from app import create_app, db
from app.models import User

app = create_app()
with app.app_context():
    db.create_all()
    print("✅ Tablas creadas en la base de datos")

    def create_user(email, role, password, label):
        if not User.query.filter_by(email=email).first():
            u = User(email=email, role=role)
            u.set_password(password)
            db.session.add(u)
            db.session.commit()
            print(f"✅ {label}: {email}  /  {password}")
        else:
            print(f"ℹ️  {label} ya existe: {email}")

    create_user('admin@escom.mil.co',   'admin',          'Admin2024*Escom!',   'Administrador')
    create_user('control@escom.mil.co', 'control_ingreso','Control2024*Escom!', 'Control Ingreso')

    print("\n🔐 ADVERTENCIA: Cambia estas contraseñas al primer inicio de sesión.")
    print("🚀 Sistema listo en: http://localhost:5000")
