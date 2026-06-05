# 🛡️ Sistema de Control de Ingreso — IU CEDOC · ESCOM

Sistema web completo para el control de ingreso de alumnos y profesores mediante **código QR**, con gestión de roles, almacenamiento en la nube y despliegue en Render.

---

## 🏗️ Stack Tecnológico

| Capa | Tecnología |
|------|-----------|
| Backend | **Python + Flask** |
| Frontend | **Bootstrap 5.3 + Bootstrap Icons** |
| Base de datos | **PostgreSQL en NeonTech** |
| ORM | **SQLAlchemy + Flask-Migrate** |
| Autenticación | **Flask-Login** |
| Imágenes | **Cloudinary** |
| Códigos QR | **qrcode + Pillow** |
| Escáner QR | **jsQR (cámara del celular)** |
| Despliegue | **Render** |

---

## 📁 Estructura del Proyecto

```
control_ingreso/
├── app/
│   ├── __init__.py          # Factory de la app Flask
│   ├── models.py            # Modelos: User, Alumno, Docente, RegistroIngreso
│   ├── utils.py             # Cloudinary + generación de QR
│   ├── routes/
│   │   ├── auth.py          # Login / Logout
│   │   ├── admin.py         # CRUD completo (solo admin)
│   │   ├── alumno.py        # Perfil + QR (solo el propio alumno)
│   │   ├── docente.py       # Perfil (solo el propio docente)
│   │   └── control.py       # Escáner QR + API verificación
│   └── templates/
│       ├── base.html        # Layout con navbar + sidebar por rol
│       ├── auth/login.html
│       ├── admin/           # Dashboard, alumnos, docentes, registros
│       ├── alumno/          # Perfil, QR, editar, registro
│       ├── docente/         # Perfil, editar, registro
│       └── control/         # Escáner cámara, historial
├── run.py                   # Punto de entrada + CLI seed
├── init_db.py               # Inicializa BD + crea admin
├── requirements.txt
├── Procfile                 # Para Render
├── render.yaml              # Config despliegue Render
└── .env.example             # Variables de entorno
```

---

## 🔐 Roles y Permisos

| Rol | Acceso |
|-----|--------|
| **Administrador** | CRUD completo de alumnos, docentes, usuarios de control. Ve todos los registros de ingreso e información personal de todos. |
| **Control de Ingreso** | Solo puede escanear QR con la cámara y ver el historial del día. |
| **Alumno** | Ve y edita únicamente su propia información + su QR. |
| **Docente** | Ve y edita únicamente su propia información (sin QR). |

---

## ⚙️ Configuración Local

### 1. Clonar e instalar dependencias

```bash
git clone <tu-repo>
cd control_ingreso
pip install -r requirements.txt
```

### 2. Crear archivo `.env`

```bash
cp .env.example .env
```

Editar `.env` con tus credenciales reales:

```env
SECRET_KEY=una_clave_muy_segura_de_al_menos_32_caracteres
DATABASE_URL=postgresql://neondb_owner:npg_QWRo0Sjecf7Z@ep-rough-star-apo6cvsx-pooler.c-7.us-east-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require
CLOUDINARY_CLOUD_NAME=tu_cloud_name
CLOUDINARY_API_KEY=tu_api_key
CLOUDINARY_API_SECRET=tu_api_secret
```

### 3. Inicializar la base de datos

```bash
python init_db.py
```

Esto crea todas las tablas y los usuarios iniciales:
- **Admin:** `admin@escom.mil.co` / `Admin2024*`
- **Control:** `control@escom.mil.co` / `Control2024*`

### 4. Ejecutar localmente

```bash
python run.py
```

Abre: `http://localhost:5000`

---

## ☁️ Despliegue en Render

### Paso 1 — Subir a GitHub

```bash
git init
git add .
git commit -m "feat: sistema control ingreso ESCOM"
git remote add origin https://github.com/tu-usuario/control-ingreso-escom.git
git push -u origin main
```

### Paso 2 — Crear Web Service en Render

1. Ir a [render.com](https://render.com) → **New → Web Service**
2. Conectar tu repositorio de GitHub
3. Configurar:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `gunicorn run:app --workers 2 --bind 0.0.0.0:$PORT --timeout 120`
   - **Environment:** Python 3

### Paso 3 — Variables de entorno en Render

En el panel de Render → **Environment → Add Environment Variable**:

| Variable | Valor |
|----------|-------|
| `SECRET_KEY` | (genera uno aleatorio seguro) |
| `DATABASE_URL` | `postgresql://neondb_owner:npg_...` (tu cadena NeonTech) |
| `CLOUDINARY_CLOUD_NAME` | Tu cloud name de Cloudinary |
| `CLOUDINARY_API_KEY` | Tu API Key de Cloudinary |
| `CLOUDINARY_API_SECRET` | Tu API Secret de Cloudinary |

### Paso 4 — Inicializar BD en producción

En Render → **Shell** (o via Deploy Hooks), ejecutar:

```bash
python init_db.py
```

---

## 📱 Cloudinary — Configuración

1. Ir a [cloudinary.com](https://cloudinary.com) → Crear cuenta gratuita
2. En el Dashboard copiar:
   - **Cloud Name**
   - **API Key**
   - **API Secret**
3. Las imágenes se guardan en carpetas:
   - `control_ingreso/alumnos/` — fotos de alumnos
   - `control_ingreso/docentes/` — fotos de docentes
   - `control_ingreso/qrcodes/` — códigos QR

---

## 📲 Uso del Escáner QR

El escáner usa la **cámara trasera del celular** (o webcam en PC) para leer el código QR del alumno:

1. Usuario `control_ingreso` inicia sesión
2. Va a **Escáner QR**
3. La cámara se activa automáticamente
4. Al enfocar el QR del alumno se muestra:
   - ✅ **INGRESO PERMITIDO** (verde) si el alumno está activo
   - ❌ **ACCESO DENEGADO** (rojo) si está inactivo
   - Foto del alumno, nombre, cédula, programa y semestre
5. El ingreso queda registrado automáticamente en la BD

---

## 🗃️ Modelo de Base de Datos

```
users          → email, password_hash, role, activo
alumnos        → user_id, nombres, apellidos, cedula, celular, programa,
                 semestre, foto_url, foto_public_id, qr_code_url, estado
docentes       → user_id, nombres, apellidos, cedula, celular, area,
                 grado_militar, foto_url, foto_public_id, estado
registros_ingreso → alumno_id, fecha_ingreso, fecha_salida,
                    autorizado_por, observaciones
```

---

## 🔑 Credenciales iniciales (cambiar después de primer login)

| Rol | Email | Contraseña |
|-----|-------|-----------|
| Admin | `admin@escom.mil.co` | `Admin2024*` |
| Control | `control@escom.mil.co` | `Control2024*` |

> ⚠️ **Importante:** Cambia estas contraseñas inmediatamente después del primer acceso en producción.

---

## 📞 Soporte

Desarrollado para: **Escuela de Comunicaciones Militares - ESCOM**  
IU CEDOC · Fuerzas Militares de Colombia  
Proyecto: *Sistema de Parametrización y Control de Acceso con QR digital*
