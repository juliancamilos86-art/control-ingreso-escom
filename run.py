from app import create_app, db
from app.models import User, Alumno, Docente, RegistroIngreso, AuditLog

app = create_app()


@app.shell_context_processor
def shell_ctx():
    return dict(db=db, User=User, Alumno=Alumno, Docente=Docente,
                RegistroIngreso=RegistroIngreso, AuditLog=AuditLog)


if __name__ == '__main__':
    # Never run with debug=True in production
    import os
    debug = os.environ.get('FLASK_ENV') != 'production'
    app.run(debug=debug, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
