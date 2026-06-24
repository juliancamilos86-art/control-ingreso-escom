import cloudinary.uploader
import qrcode
import io
import os
import imghdr
import bleach
from PIL import Image

# Allowed image types
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp'}
MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 8MB


def _validate_image(file_obj) -> bool:
    """Check magic bytes to ensure the upload is actually an image."""
    header = file_obj.read(512)
    file_obj.seek(0)
    fmt = imghdr.what(None, h=header)
    return fmt in ('png', 'jpeg', 'webp', 'gif')


def upload_to_cloudinary(file_obj, folder='general'):
    """Upload to Cloudinary with validation. Returns (url, public_id)."""
    try:
        # Validate before upload
        if not _validate_image(file_obj):
            return None, None

        # Strip EXIF / resize to max 1000x1000 before upload (privacy + perf)
        img = Image.open(file_obj)
        img = img.convert('RGB')
        img.thumbnail((1000, 1000), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format='JPEG', quality=85, optimize=True)
        buf.seek(0)

        result = cloudinary.uploader.upload(
            buf,
            folder=f'control_ingreso/{folder}',
            resource_type='image',
            allowed_formats=['jpg', 'png', 'webp'],
            quality='auto:good',
            fetch_format='auto',
        )
        return result['secure_url'], result['public_id']
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f'Cloudinary upload error: {e}')
        return None, None


def delete_from_cloudinary(public_id):
    try:
        cloudinary.uploader.destroy(public_id)
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f'Cloudinary delete error: {e}')


def generate_qr_code(alumno) -> str:
    """
    Generate a SIGNED QR (HMAC payload) and upload to Cloudinary.
    The QR cannot be forged without knowing the secret stored in DB.
    """
    alumno.generate_qr_secret()  # ensure secret exists

    payload = alumno.get_qr_payload()   # "id:hmac16"

    qr = qrcode.QRCode(
        version=2,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=4,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color='#0d1f4e', back_color='white')

    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)

    try:
        result = cloudinary.uploader.upload(
            buf,
            folder='control_ingreso/qrcodes',
            public_id=f'qr_alumno_{alumno.id}',
            overwrite=True,
            resource_type='image',
        )
        return result['secure_url']
    except Exception:
        # Fallback: base64 inline
        import base64
        buf.seek(0)
        b64 = base64.b64encode(buf.read()).decode()
        return f'data:image/png;base64,{b64}'


def generate_qr_code_docente(docente) -> str:
    """
    Generate a SIGNED QR (HMAC payload) for docente and upload to Cloudinary.
    The QR cannot be forged without knowing the secret stored in DB.
    """
    docente.generate_qr_secret()  # ensure secret exists

    payload = docente.get_qr_payload()   # "id:hmac16"

    qr = qrcode.QRCode(
        version=2,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=4,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color='#0d1f4e', back_color='white')

    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)

    try:
        result = cloudinary.uploader.upload(
            buf,
            folder='control_ingreso/qrcodes_docentes',
            public_id=f'qr_docente_{docente.id}',
            overwrite=True,
            resource_type='image',
        )
        return result['secure_url']
    except Exception:
        # Fallback: base64 inline
        import base64
        buf.seek(0)
        b64 = base64.b64encode(buf.read()).decode()
        return f'data:image/png;base64,{b64}'


def sanitize(text: str, max_len: int = 200) -> str:
    """Strip HTML tags and limit length from user input."""
    if not text:
        return ''
    return bleach.clean(text, tags=[], strip=True)[:max_len]
