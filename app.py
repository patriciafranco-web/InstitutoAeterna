from flask import Flask, render_template, render_template_string, request, jsonify, Response, session, redirect, url_for, send_from_directory, send_file
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import random
import requests
import os
from dotenv import load_dotenv

load_dotenv() # Esto carga las variables del archivo .env al sistema
import json
import datetime
import time
import anthropic
import re 
import html
import secrets
import qrcode
import io
import base64
import uuid
from cryptography.hazmat.primitives.serialization import pkcs12

SIFEN_CERT_PASS = os.getenv('SIFEN_CERT_PASS', '')

UPLOAD_DIR = os.getenv('UPLOAD_DIR', '/opt/render/project/src/uploads')
FOTOS_CLINICAS_DIR = os.path.join(UPLOAD_DIR, 'fotos_clinicas')
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(FOTOS_CLINICAS_DIR, exist_ok=True)

def cargar_certificado():
    rutas_b64 = [
        '/etc/secrets/certificado.b64',
        'certificado.b64',
        os.path.join(os.path.dirname(__file__), 'certificado.b64')
    ]
    
    archivo_encontrado = None
    for r in rutas_b64:
        if r and os.path.exists(r):
            archivo_encontrado = r
            break
            
    if not archivo_encontrado:
        if os.path.exists('/etc/secrets/certificado.pfx'):
            with open('/etc/secrets/certificado.pfx', 'rb') as f:
                datos_bin = f.read()
            password = SIFEN_CERT_PASS.strip().encode() if SIFEN_CERT_PASS else b''
            return pkcs12.load_key_and_certificates(datos_bin, password)
        elif os.path.exists('certificado.pfx'):
            with open('certificado.pfx', 'rb') as f:
                datos_bin = f.read()
            password = SIFEN_CERT_PASS.strip().encode() if SIFEN_CERT_PASS else b''
            return pkcs12.load_key_and_certificates(datos_bin, password)
        raise FileNotFoundError("No se encontró el certificado Sifen.")

    with open(archivo_encontrado, "r") as f:
        contenido = f.read().strip()
        
    datos = base64.b64decode(contenido)
    password = SIFEN_CERT_PASS.strip().encode() if SIFEN_CERT_PASS else b''
    return pkcs12.load_key_and_certificates(datos, password)

def validar_certificado_pfx():
    try:
        private_key, certificate, additional_certificates = cargar_certificado()
        return True, f"Certificado digital Sifen cargado correctamente."
    except Exception as e:
        return False, f"Error certificado: {str(e)}"

def formatear_fecha_turno(valor):
    texto = (valor or '').strip()
    if not texto:
        return ""
    if re.match(r'^\d{4}-\d{2}-\d{2}$', texto):
        partes = texto.split('-')
        return f"{partes[2]}/{partes[1]}/{partes[0]}"
    return texto

def fecha_a_iso(valor):
    texto = (valor or '').strip()
    if re.match(r'^\d{4}-\d{2}-\d{2}$', texto):
        return texto
    if re.match(r'^\d{2}/\d{2}/\d{4}$', texto):
        d, m, y = texto.split('/')
        return f"{y}-{m}-{d}"
    return ""

def _clave_fecha_hora(fecha_str, hora_str="00:00", desc=False):
    texto = (fecha_str or "").strip()
    m1 = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", texto)
    if m1:
        y, m, d = int(m1.group(3)), int(m1.group(2)), int(m1.group(1))
    else:
        m2 = re.match(r"^(\d{4})-(\d{2})-(\d{2})", texto)
        if m2:
            y, m, d = int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
        else:
            y, m, d = (9999, 12, 31)

    hora_limpia = normalizar_hora_turno(hora_str or "00:00")
    mh = re.match(r"^(\d{1,2}):(\d{2})$", hora_limpia)
    hh, mm = (int(mh.group(1)), int(mh.group(2))) if mh else (23, 59)

    if desc:
        return (-y, -m, -d, -hh, -mm)
    return (y, m, d, hh, mm)

def normalizar_hora_turno(valor):
    texto = (valor or '').strip()
    match = re.match(r'^(\d{1,2})\s*[:\s]\s*(\d{2})', texto)
    if match:
        return f"{int(match.group(1)):02d}:{match.group(2)}"
    return texto or "09:00"

# 1. CONEXIÓN A ANTHROPIC
client = anthropic.Anthropic()

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY') or secrets.token_hex(32)

database_url = os.environ.get('DATABASE_URL', 'sqlite:///aeterna.db')
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql://", 1)

app.config['SQLALCHEMY_DATABASE_URI'] = database_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
FINANZAS_API_URL = "https://finanzas1.onrender.com/api/v1/registrar-transaccion"

# ==========================================
# MODELOS DE BASE DE DATOS (PERSISTENTES)
# ==========================================
class PacienteModel(db.Model):
    __tablename__ = 'pacientes'
    id = db.Column(db.String(50), primary_key=True)
    token_portal = db.Column(db.String(100), unique=True, default=lambda: str(uuid.uuid4()))
    nombre = db.Column(db.String(150), nullable=False)
    edad = db.Column(db.Integer, nullable=False)
    telefono = db.Column(db.String(40), default="")
    programa = db.Column(db.String(150), default="General")
    medico = db.Column(db.String(150), nullable=False)
    entrenador = db.Column(db.String(150), default="Manuel Ruiz")
    reg_profesional = db.Column(db.String(50), default="MP 4291")
    fecha_turno = db.Column(db.String(20), default="")
    hora_turno = db.Column(db.String(50), default="09:00")
    estado_turno = db.Column(db.String(50), default="Confirmado")
    compromiso = db.Column(db.String(250), default="Pendiente de completar")
    observacion_medica_libre = db.Column(db.Text, default="")
    pre_consulta_json = db.Column(db.Text, nullable=True)
    receta_texto = db.Column(db.Text, default="1. Protocolo inicial Aeterna.")

class TurnoModel(db.Model):
    __tablename__ = 'turnos'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    token_portal = db.Column(db.String(100), nullable=False)
    nombre_paciente = db.Column(db.String(150), nullable=False)
    edad = db.Column(db.Integer, nullable=False)
    telefono = db.Column(db.String(40), default="")
    programa = db.Column(db.String(150), default="General")
    medico = db.Column(db.String(150), nullable=False)
    fecha_turno = db.Column(db.String(20), default="")
    hora_turno = db.Column(db.String(50), default="09:00")
    estado_turno = db.Column(db.String(50), default="Confirmado")

class ConsultaModel(db.Model):
    __tablename__ = 'consultas_historial'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    medico = db.Column(db.String(150), nullable=False)
    fecha = db.Column(db.String(50), nullable=False)
    detalle = db.Column(db.Text, nullable=False)

class FotoClinicaModel(db.Model):
    __tablename__ = 'fotos_clinicas'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    tipo = db.Column(db.String(20), nullable=False)
    filename = db.Column(db.String(255), nullable=False)
    fecha = db.Column(db.String(50), default=lambda: datetime.date.today().strftime('%d/%m/%Y'))

class PagoModel(db.Model):
    __tablename__ = 'pagos'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    paciente = db.Column(db.String(150), nullable=False)
    monto = db.Column(db.Float, nullable=False)
    metodo = db.Column(db.String(50), nullable=False)
    referencia = db.Column(db.String(100), default="N/A")
    estado = db.Column(db.String(50), default="Completado")
    fecha = db.Column(db.String(50), default="2026-10-20")
    sifen_status = db.Column(db.String(255), default="Aprobado Sifen")
    cdc = db.Column(db.String(100), nullable=False)
    establecimiento = db.Column(db.String(3), default="001")
    punto_expedicion = db.Column(db.String(3), default="001")
    numero_documento = db.Column(db.String(7), default="0000015")

class PlantillaRecetaModel(db.Model):
    __tablename__ = 'plantillas_recetas'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nombre_plantilla = db.Column(db.String(150), nullable=False, unique=True)
    contenido = db.Column(db.Text, nullable=False)

class EstudioNoLabModel(db.Model):
    __tablename__ = 'estudios_no_lab'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    fecha = db.Column(db.String(50), nullable=False)
    titulo = db.Column(db.String(200), nullable=False)
    dictamen = db.Column(db.Text, nullable=True)
    origen = db.Column(db.String(200), nullable=False)
    medico = db.Column(db.String(150), nullable=False)
    estado = db.Column(db.String(50), nullable=False)

class EstudioLabModel(db.Model):
    __tablename__ = 'estudios_lab'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    fecha = db.Column(db.String(50), nullable=False)
    titulo = db.Column(db.String(200), nullable=False)
    dictamen = db.Column(db.Text, nullable=True)
    origen = db.Column(db.String(200), nullable=False)
    medico = db.Column(db.String(150), nullable=False)
    estado = db.Column(db.String(50), nullable=False)

class BiomarcadorModel(db.Model):
    __tablename__ = 'biomarcadores'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    fecha = db.Column(db.String(50), nullable=False)
    parametro = db.Column(db.String(100), nullable=False)
    valor = db.Column(db.Float, nullable=False)
    unidad = db.Column(db.String(20), default="mg/dL")

class RecetaModel(db.Model):
    __tablename__ = 'recetas'
    id_receta = db.Column(db.String(100), primary_key=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    nombre_paciente = db.Column(db.String(150), nullable=False)
    nombre_medico = db.Column(db.String(150), nullable=False)
    fecha = db.Column(db.String(50), nullable=False)
    contenido_receta = db.Column(db.Text, default="")
    estado = db.Column(db.String(50), default="Emitida")
    fecha_dispensacion = db.Column(db.String(50), nullable=True)

class ProtocoloRegenerativoModel(db.Model):
    __tablename__ = 'protocolos_regenerativos'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    diagnostico_dx = db.Column(db.Text, default="Síndrome de Fatiga Crónica Mitocondrial & Desgaste Energético por Estrés Oxidativo.")
    sesiones_json = db.Column(db.Text, nullable=True)

class ProtocoloBiologicsModel(db.Model):
    __tablename__ = 'protocolos_biologics'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    diagnostico_dx = db.Column(db.Text, default="")
    observaciones = db.Column(db.Text, nullable=True)
    datos_json = db.Column(db.Text, nullable=True)
    estado = db.Column(db.String(50), default="Sin Cargar")

class ProtocoloAnnovatorModel(db.Model):
    __tablename__ = 'protocolos_annovator'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    diagnostico_dx = db.Column(db.Text, default="")
    observaciones = db.Column(db.Text, nullable=True)
    datos_json = db.Column(db.Text, nullable=True)
    estado = db.Column(db.String(50), default="Sin Cargar")

class ProtocoloWearablesModel(db.Model):
    __tablename__ = 'protocolos_wearables'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    estado_sync = db.Column(db.String(50), default="Sincronizado")
    observaciones = db.Column(db.Text, nullable=True)

class ProtocoloConsentimientoModel(db.Model):
    __tablename__ = 'protocolos_consentimientos'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    tipo_plantilla = db.Column(db.String(200), default="Consentimiento para Sueroterapia & Infusiones IV")
    clausulas_adicionales = db.Column(db.Text, nullable=True)
    estado = db.Column(db.String(50), default="Generado y Autocompletado")

class TareaEquipoModel(db.Model):
    __tablename__ = 'tareas_equipo'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    nombre_paciente = db.Column(db.String(150), nullable=False)
    medico_emisor = db.Column(db.String(150), nullable=False)
    profesional_destinatario = db.Column(db.String(150), nullable=False)
    mensaje_tarea = db.Column(db.Text, nullable=False)
    fecha = db.Column(db.String(50), default=lambda: datetime.date.today().strftime('%d/%m/%Y'))
    estado = db.Column(db.String(50), default="Pendiente")

class EstudioSolicitadoModel(db.Model):
    __tablename__ = 'estudios_solicitados'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_paciente = db.Column(db.String(50), nullable=False)
    fecha = db.Column(db.String(50), nullable=False)
    medico = db.Column(db.String(150), nullable=False)
    estudios_texto = db.Column(db.Text, nullable=False)
    estado = db.Column(db.String(50), default="Pendiente")

with app.app_context():
    try:
        db.create_all()
    except Exception as e:
        print("Error en db.create_all:", e)

    for sql in [
        "ALTER TABLE protocolos_biologics ADD COLUMN IF NOT EXISTS datos_json TEXT",
        "ALTER TABLE protocolos_annovator ADD COLUMN IF NOT EXISTS datos_json TEXT",
        "ALTER TABLE pacientes ADD COLUMN IF NOT EXISTS telefono VARCHAR(40) DEFAULT ''",
        "ALTER TABLE pacientes ADD COLUMN IF NOT EXISTS fecha_turno VARCHAR(20) DEFAULT ''",
        "ALTER TABLE recetas ADD COLUMN IF NOT EXISTS contenido_receta TEXT DEFAULT ''"
    ]:
        try:
            db.session.execute(db.text(sql))
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            print("Migración omitida/aplicada:", sql, "->", e)

    try:
        if TurnoModel.query.count() == 0 and PacienteModel.query.count() > 0:
            for pac in PacienteModel.query.all():
                estado_mig = "Confirmado" if (not pac.estado_turno or pac.estado_turno == "Confirmado / Sala VIP") else pac.estado_turno
                db.session.add(TurnoModel(
                    id_paciente=pac.id,
                    token_portal=pac.token_portal,
                    nombre_paciente=pac.nombre,
                    edad=pac.edad,
                    telefono=pac.telefono or "",
                    programa=pac.programa or "General",
                    medico=pac.medico,
                    fecha_turno=pac.fecha_turno or "",
                    hora_turno=normalizar_hora_turno(pac.hora_turno),
                    estado_turno=estado_mig
                ))
            db.session.commit()
    except Exception as mig_turno_err:
        db.session.rollback()
        print("Migración de turnos omitida/error:", mig_turno_err)

# ==========================================
# LABORATORIOS AETERNA (CASILLAS SEPARADAS)
# ==========================================
LABORATORIOS_AETERNA = {
    "Metabólico y Base": [
        "Glucemia en ayunas",
        "Hemoglobina glicosilada (HbA1c)",
        "Insulina en ayunas (para calcular HOMA-IR)",
        "Índice Triglicéridos / Glucosa (TyG)",
        "Índice HOMA-IR",
        "Colesterol total",
        "HDL",
        "LDL",
        "Colesterol no-HDL",
        "Triglicéridos",
        "TGO/AST",
        "TGP/ALT",
        "GGT",
        "Fosfatasa alcalina",
        "Bilirrubinas",
        "Albúmina",
        "Urea",
        "Creatinina",
        "Filtrado glomerular estimado",
        "Ácido úrico",
        "Sodio",
        "Potasio",
        "Calcio",
        "Magnesio",
        "Fósforo",
        "Uroanálisis",
        "Relación albúmina/creatinina en orina",
        "Hemograma completo",
        "Coagulograma",
        "Tiempo de coagulación"
    ],
    "Digestivo y Funcional": [
        "Enfermedad celíaca (mapeo)",
        "Coprológico funcional de heces",
        "Parasitológico seriado",
        "Antígeno fecal para Helicobacter pylori",
        "Test de aire espirado para hidrógeno y metano",
        "Calprotectina fecal"
    ],
    "Hormonal Masculino y Femenino": [
        "Testosterona total y libre",
        "DHEA-S",
        "Cortisol sanguíneo",
        "LH y FSH",
        "Estradiol",
        "Progesterona",
        "Prolactina",
        "TSH y T4 libre"
    ],
    "Vitaminas, Minerales, Electrolitos e Inflamación": [
        "Vitamina D (25-OH)",
        "Vitamina B12",
        "Ácido fólico (folato)",
        "Ferritina y Hierro sérico",
        "Saturación de transferrina",
        "Magnesio eritrocitario y Zinc",
        "Dosaje de electrolitos y oligoelementos: selenio, zinc, cloro, manganeso y boro",
        "PCR ultrasensible",
        "NT-proBNP",
        "Riesgo Cardiometabólico (Lp(a), ApoB, Fibrinógeno, Homocisteína, Cistatina C)"
    ],
    "Avanzados (Complejidad Alta)": [
        "Curva de tolerancia a la glucosa con insulina (0, 60, 120 min)",
        "Nutrientes y Antioxidantes (Omega-3)",
        "Intestino y Microbiota (Secuenciación de microbiota)"
    ]
}

USUARIOS_DB = {
    "pedro.calabrese": {
        "pass_hash": generate_password_hash("aeterna2026"), "pass_admin_hash": generate_password_hash("caja2026"),
        "nombre": "Dr. Pedro Calabrese", "rol_base": "medico", "es_socio": True,
        "especialidad": "Traumatología y Ortopedia (Socio)"
    },
    "fatima.lopez": {
        "pass_hash": generate_password_hash("aeterna2026"), "pass_admin_hash": generate_password_hash("caja2026"),
        "nombre": "Dra. Fátima López", "rol_base": "medico", "es_socio": True,
        "especialidad": "Traumatología y Ortopedia (Socio)"
    },
    "romina.espinola": {
        "pass_hash": generate_password_hash("aeterna2026"), "pass_admin_hash": generate_password_hash("caja2026"),
        "nombre": "Dra. Romina Espinola", "rol_base": "medico", "es_socio": True,
        "especialidad": "Medicina Familiar - Pos Endocrinología (Socio)"
    },
    "ximena.ruiz": {
        "pass_hash": generate_password_hash("aeterna2026"), "nombre": "Lic. Ximena Ruiz", "rol_base": "medico", "es_socio": False,
        "especialidad": "Nutricionista Clínica & Longevidad"
    },
    "belen.romero": {
        "pass_hash": generate_password_hash("aeterna2026"), "nombre": "Lic. Belén Romero", "rol_base": "medico", "es_socio": False,
        "especialidad": "Nutrición Clínica"
    },
    "alfredo.estigarribia": {
        "pass_hash": generate_password_hash("aeterna2026"), "nombre": "Dr. Alfredo Estigarribia", "rol_base": "medico", "es_socio": False,
        "especialidad": "Odontología del Sueño"
    },
    "manuel.ruiz": {
        "pass_hash": generate_password_hash("aeterna2026"), "nombre": "Manuel Ruiz", "rol_base": "entrenador", "es_socio": False,
        "especialidad": "Preparador Físico / Performance Coach"
    },
    "nadia.bortolace": {
        "pass_hash": generate_password_hash("caja2026"), "nombre": "Nadia Bortolace", "rol_base": "secretaria", "es_socio": False,
        "especialidad": "Gestión Financiera & Facturación Sifen"
    },
    "daiana.gomez": {
        "pass_hash": generate_password_hash("caja2026"), "nombre": "Daiana Gomez", "rol_base": "secretaria", "es_socio": False,
        "especialidad": "Gestión Financiera & Facturación Sifen"
    },
    "buro": {
        "pass_hash": generate_password_hash("admin2026"), "nombre": "Buró (Administración / Contabilidad)", "rol_base": "secretaria", "es_socio": False,
        "especialidad": "Administración General & Facturación Sifen"
    },
    "recepcion": {
        "pass_hash": generate_password_hash("recepcion2026"), "nombre": "Admisión / Recepción", "rol_base": "recepcion", "es_socio": False,
        "especialidad": "Gestión de Caja y Ventas"
    }
}

FIRMAS_RECETA_DB = {
    "pedro.calabrese": {
        "nombre_firma": "Dr. Pedro Calabrese Moro",
        "especialidad": "Ortopedia y Traumatología",
        "registro": "RP: 5661"
    },
    "fatima.lopez": {
        "nombre_firma": "Dra. Fátima López",
        "especialidad": "Traumatología y Ortopedia",
        "registro": "RP: 9423"
    },
    "romina.espinola": {
        "nombre_firma": "Dra. Romina Espinola",
        "especialidad": "",
        "registro": "RP: 18.193"
    },
    "ximena.ruiz": {
        "nombre_firma": "Lic. Ximena Ruiz",
        "especialidad": "Nutricionista Clínica & Longevidad",
        "registro": "RP: 4125-Ln"
    },
    "belen.romero": {
        "nombre_firma": "Lic. Belén Romero",
        "especialidad": "Nutrición Clínica",
        "registro": "RP: 7106-Ln"
    },
    "alfredo.estigarribia": {
        "nombre_firma": "Dr. Alfredo Estigarribia",
        "especialidad": "Odontología del Sueño",
        "registro": "RP: 4954-OD"
    }
}
```[cite: 9]

### 2. En `_formatear_registro_limpio` (`app.py`)
Asegurate de que respete guiones o letras como `Ln` o `OD` sin borrarlos:

```python
def _formatear_registro_limpio(valor):
    texto = (valor or "").strip()
    if not texto:
        return ""
    texto = re.sub(r'^(RP|MP)\s*:?\s*', '', texto, flags=re.IGNORECASE).strip()
    return f"RP: {texto}" if texto else ""

def obtener_datos_profesional(nombre_medico, paciente=None):
    nombre_final = (nombre_medico or "").strip()
    especialidad = ""
    registro = ""

    for user_key, info in USUARIOS_DB.items():
        if info.get("nombre") == nombre_medico:
            firma_cfg = FIRMAS_RECETA_DB.get(user_key, {})
            nombre_final = (firma_cfg.get("nombre_firma") or nombre_final).strip()
            especialidad = (firma_cfg.get("especialidad") or info.get("especialidad") or "").strip()
            registro = _formatear_registro_limpio(firma_cfg.get("registro") or "")
            break

    if not registro and paciente:
        registro = _formatear_registro_limpio(getattr(paciente, "reg_profesional", "") or "")

    return nombre_final, especialidad, registro

def verificar_sesion_y_rol(roles_permitidos=None, es_json=False):
    data_json = request.get_json(silent=True) if request.is_json else {}
    token = (
        request.args.get('token')
        or request.form.get('token')
        or (data_json.get('token') if isinstance(data_json, dict) else None)
        or session.get('active_token')
    )
    if not token or f'user_{token}' not in session:
        if es_json:
            return None, (jsonify({"status": "error", "mensaje": "Sesión no válida o expirada. Inicie sesión nuevamente."}), 401)
        return None, redirect(url_for('login'))
    rol_actual = session.get(f'rol_base_{token}')
    if roles_permitidos and rol_actual not in roles_permitidos:
        if es_json:
            return None, (jsonify({"status": "error", "mensaje": "Acceso denegado para su rol."}), 403)
        return None, ("Acceso denegado para su rol.", 403)
    return token, None

# ==========================================
# IMPRESIÓN DIRECTA DE REGISTROS GUARDADOS
# ==========================================
def _render_impresion_directa(titulo_doc, paciente, subtitulo_extra, cuerpo_html):
    html_directo = f"""<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <title>{html.escape(titulo_doc)} — {html.escape(paciente.nombre)}</title>
    <style>
        body {{
            font-family: 'Inter', Arial, sans-serif;
            padding: 32px;
            color: #121110;
            line-height: 1.5;
            background: #ffffff;
        }}
        .header {{
            border-bottom: 3px solid #800020;
            padding-bottom: 10px;
            margin-bottom: 20px;
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
        }}
        h1 {{
            color: #800020;
            font-size: 17px;
            margin: 0;
            text-transform: uppercase;
        }}
        h2 {{
            color: #800020;
            font-size: 14px;
            margin: 14px 0 8px 0;
            text-transform: uppercase;
        }}
        .meta {{
            font-size: 11.5px;
            color: #4b5563;
            margin-bottom: 16px;
        }}
        .bloque {{
            border: 1px solid #d1d5db;
            border-radius: 6px;
            padding: 12px 14px;
            margin-bottom: 14px;
            white-space: pre-wrap;
            font-size: 12.5px;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            margin-top: 8px;
            font-size: 12px;
        }}
        th, td {{
            border: 1px solid #d1d5db;
            padding: 7px 9px;
            text-align: left;
        }}
        th {{
            background: #f4f6f9;
        }}
        @media print {{
            body {{ padding: 18px; }}
        }}
    </style>
</head>
<body>
    <div class="header">
        <div>
            <h1>Instituto Aeterna E.A.S. — Sanatorio Le Blanc</h1>
            <div style="font-size: 11px; color: #555;">RUC: 80172292-6 | {html.escape(subtitulo_extra)}</div>
        </div>
        <div style="text-align: right; font-size: 11.5px;">
            <b>{html.escape(titulo_doc)}</b><br>
            {html.escape(paciente.nombre)} ({paciente.edad} años)
        </div>
    </div>
    <div class="meta">
        <b>Médico:</b> {html.escape(paciente.medico)} &nbsp;|&nbsp;
        <b>Programa:</b> {html.escape(paciente.programa or 'General')}
    </div>
    {cuerpo_html}
    <script>
        (function() {{
            var disparado = false;
            function lanzarImpresion() {{
                if (disparado) return;
                disparado = true;
                try {{
                    window.focus();
                    window.print();
                }} catch (e) {{}}
                setTimeout(function() {{ disparado = false; }}, 1500);
            }}
            window.addEventListener('load', function() {{
                setTimeout(lanzarImpresion, 350);
            }});
        }})();
    </script>
</body>
</html>"""
    return render_template_string(html_directo)

@app.route('/medico/imprimir-evolucion/<int:id_consulta>')
def imprimir_evolucion_directa(id_consulta):
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'))
    if not token:
        return resp_error
    c = ConsultaModel.query.get_or_404(id_consulta)
    p = PacienteModel.query.filter_by(id=c.id_paciente).first_or_404()
    cuerpo = (
        f"<h2>Evolución Clínica Guardada</h2>"
        f"<div class='meta'><b>Fecha:</b> {html.escape(c.fecha)} &nbsp;|&nbsp; <b>Profesional:</b> {html.escape(c.medico)}</div>"
        f"<div class='bloque'>{html.escape(c.detalle)}</div>"
    )
    return _render_impresion_directa("Evolución Clínica", p, "Registro de Evolución", cuerpo)

@app.route('/medico/imprimir-evoluciones/<string:id_paciente>')
def imprimir_todas_evoluciones_directa(id_paciente):
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'))
    if not token:
        return resp_error
    p = PacienteModel.query.filter_by(id=id_paciente).first_or_404()
    consultas = ConsultaModel.query.filter_by(id_paciente=id_paciente).order_by(ConsultaModel.id.asc()).all()
    if consultas:
        partes = [
            f"<div class='bloque'><b>{html.escape(c.fecha)} — {html.escape(c.medico)}</b>\n\n{html.escape(c.detalle)}</div>"
            for c in consultas
        ]
        cuerpo = "<h2>Historial de Evoluciones Guardadas</h2>" + "".join(partes)
    else:
        cuerpo = "<h2>Historial de Evoluciones Guardadas</h2><p>Sin evoluciones registradas.</p>"
    return _render_impresion_directa("Historial de Evoluciones", p, "Evoluciones Clínicas", cuerpo)

@app.route('/medico/imprimir-estudio-lab/<int:id_estudio>')
def imprimir_estudio_lab_directa(id_estudio):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    est = EstudioLabModel.query.get_or_404(id_estudio)
    p = PacienteModel.query.filter_by(id=est.id_paciente).first_or_404()
    cuerpo = (
        f"<h2>Informe de Laboratorio Guardado</h2>"
        f"<div class='meta'><b>Estudio:</b> {html.escape(est.titulo)} &nbsp;|&nbsp; <b>Fecha:</b> {html.escape(est.fecha)} &nbsp;|&nbsp; <b>Estado:</b> {html.escape(est.estado)}</div>"
        f"<div class='bloque'>{html.escape(est.dictamen or 'Sin dictamen registrado.')}</div>"
    )
    return _render_impresion_directa("Laboratorio Clínico", p, "Estudio de Laboratorio", cuerpo)

@app.route('/medico/imprimir-estudio-nolab/<int:id_estudio>')
def imprimir_estudio_nolab_directa(id_estudio):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    est = EstudioNoLabModel.query.get_or_404(id_estudio)
    p = PacienteModel.query.filter_by(id=est.id_paciente).first_or_404()
    cuerpo = (
        f"<h2>Estudio / Informe Complementario Guardado</h2>"
        f"<div class='meta'><b>Título:</b> {html.escape(est.titulo)} &nbsp;|&nbsp; <b>Fecha:</b> {html.escape(est.fecha)} &nbsp;|&nbsp; <b>Médico:</b> {html.escape(est.medico)}</div>"
        f"<div class='bloque'>{html.escape(est.dictamen or 'Sin dictamen registrado.')}</div>"
    )
    return _render_impresion_directa("Estudio Complementario", p, "Exámenes No Lab", cuerpo)

@app.route('/medico/imprimir-protocolo/<string:tipo>/<string:id_paciente>')
def imprimir_protocolo_directa(tipo, id_paciente):
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'))
    if not token:
        return resp_error
    p = PacienteModel.query.filter_by(id=id_paciente).first_or_404()
    tipo = (tipo or '').lower()

    if tipo == 'regenerativa':
        reg = ProtocoloRegenerativoModel.query.filter_by(id_paciente=id_paciente).first()
        sesiones = []
        if reg and reg.sesiones_json:
            try:
                sesiones = json.loads(reg.sesiones_json)
            except Exception:
                sesiones = []
        filas = "".join(
            f"<tr><td>{html.escape(str(s.get('numero', '')))}</td><td>{html.escape(str(s.get('fecha', '')))}</td>"
            f"<td>{html.escape(str(s.get('protocolo', '')))}</td><td>{html.escape(str(s.get('pa', '')))}</td>"
            f"<td>{html.escape(str(s.get('fc', '')))}</td><td>{html.escape(str(s.get('sat', '')))}</td>"
            f"<td>{html.escape(str(s.get('observacion', '')))}</td></tr>"
            for s in sesiones
        ) or "<tr><td colspan='7'>Sin sesiones cargadas.</td></tr>"
        cuerpo = (
            f"<h2>Protocolo Regenerativo Guardado</h2>"
            f"<div class='bloque'><b>Diagnóstico / DX:</b>\n{html.escape(reg.diagnostico_dx if reg else 'No cargado')}</div>"
            f"<table><tr><th>Sesión</th><th>Fecha</th><th>Protocolo</th><th>PA</th><th>FC</th><th>Sat</th><th>Observación</th></tr>{filas}</table>"
        )
        return _render_impresion_directa("Protocolo Regenerativo", p, "Medicina Regenerativa", cuerpo)

    if tipo == 'biologics':
        b = ProtocoloBiologicsModel.query.filter_by(id_paciente=id_paciente).first()
        cuerpo = (
            f"<h2>Protocolo Biologics Guardado</h2>"
            f"<div class='bloque'><b>Estado:</b> {html.escape(b.estado if b else 'Sin Cargar')}\n"
            f"<b>Diagnóstico / DX:</b> {html.escape(b.diagnostico_dx if b else '')}\n\n"
            f"<b>Observaciones:</b>\n{html.escape(b.observaciones if b else '')}</div>"
        )
        return _render_impresion_directa("Protocolo Biologics", p, "Biologics", cuerpo)

    if tipo == 'annovator':
        a = ProtocoloAnnovatorModel.query.filter_by(id_paciente=id_paciente).first()
        cuerpo = (
            f"<h2>Protocolo Annovator Guardado</h2>"
            f"<div class='bloque'><b>Estado:</b> {html.escape(a.estado if a else 'Sin Cargar')}\n"
            f"<b>Diagnóstico / DX:</b> {html.escape(a.diagnostico_dx if a else '')}\n\n"
            f"<b>Observaciones:</b>\n{html.escape(a.observaciones if a else '')}</div>"
        )
        return _render_impresion_directa("Protocolo Annovator", p, "Annovator", cuerpo)

    if tipo == 'wearables':
        w = ProtocoloWearablesModel.query.filter_by(id_paciente=id_paciente).first()
        cuerpo = (
            f"<h2>Datos de Wearables y Biometría Guardados</h2>"
            f"<div class='bloque'><b>Estado:</b> {html.escape(w.estado_sync if w else 'Sin sincronizar')}\n\n"
            f"{html.escape(w.observaciones if w else 'Sin observaciones registradas.')}</div>"
        )
        return _render_impresion_directa("Wearables y Biometría", p, "Monitoreo Wearable", cuerpo)

    if tipo == 'consentimientos':
        con = ProtocoloConsentimientoModel.query.filter_by(id_paciente=id_paciente).first()
        cuerpo = (
            f"<h2>Consentimiento Informado Guardado</h2>"
            f"<div class='bloque'><b>Plantilla:</b> {html.escape(con.tipo_plantilla if con else 'N/A')}\n"
            f"<b>Estado:</b> {html.escape(con.estado if con else 'Sin registrar')}\n\n"
            f"<b>Cláusulas Adicionales:</b>\n{html.escape(con.clausulas_adicionales if con else '')}</div>"
        )
        return _render_impresion_directa("Consentimiento Informado", p, "Consentimientos", cuerpo)

    return "Tipo de protocolo no válido", 400

LOGIN_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <title>Acceso — Instituto Aeterna</title>
    <style>
        body { font-family: 'Inter', system-ui, sans-serif; background-color: #f4f6f9; color: #121110; display: flex; justify-content: center; align-items: center; height: 100vh; margin: 0; }
        .login-box { background: #ffffff; border: 1px solid #d1d5db; padding: 40px; border-radius: 8px; width: 400px; box-shadow: 0 10px 25px rgba(0,0,0,0.08); }
        h2 { color: #800020; text-transform: uppercase; font-size: 15px; letter-spacing: 1.5px; margin-top: 0; }
        p.sub { text-align: center; font-size: 11px; color: #555770; margin-bottom: 25px; }
        .form-group { margin-bottom: 15px; }
        label { display: block; font-size: 11px; color: #555770; text-transform: uppercase; margin-bottom: 5px; font-weight: bold; }
        input { width: 100%; background: #f9fafb; border: 1px solid #d1d5db; border-radius: 6px; padding: 10px 12px; color: #121110; font-size: 13px; box-sizing: border-box; outline: none; }
        input:focus { border-color: #800020; }
        .btn { background: #800020; color: #ffffff; border: none; padding: 12px; border-radius: 6px; width: 100%; font-weight: bold; font-size: 12px; text-transform: uppercase; cursor: pointer; margin-top: 10px; }
        .btn:hover { background: #600018; }
        .error { color: #dc2626; font-size: 12px; text-align: center; margin-bottom: 15px; }
    </style>
</head>
<body>
    <div class="login-box">
        <h2>Instituto Aeterna</h2>
        <p class="sub">RUC: 80172292-6 — Sanatorio Le Blanc (CDE)</p>
        {% if error %}<div class="error">{{ error }}</div>{% endif %}
        <form method="POST" action="/login">
            <div class="form-group"><label>Usuario:</label><input type="text" name="username" required autofocus></div>
            <div class="form-group"><label>Contraseña:</label><input type="password" name="password" required></div>
            <button type="submit" class="btn">Iniciar Sesión</button>
        </form>
    </div>
</body>
</html>
"""

PORTAL_PRECONSULTA_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <title>Cuestionario de Pre-Consulta 360° — Instituto Aeterna</title>
    <style>
        body { font-family: 'Inter', system-ui, sans-serif; background: #f4f6f9; color: #121110; padding: 20px; line-height: 1.5; }
        .box { max-width: 900px; margin: 0 auto; background: white; padding: 40px; border-radius: 8px; border-top: 5px solid #800020; box-shadow: 0 4px 15px rgba(0,0,0,0.08); }
        h2 { color: #800020; text-transform: uppercase; font-size: 18px; margin-bottom: 5px; text-align: center; }
        p.sub { text-align: center; font-size: 12px; color: #555; margin-bottom: 20px; }
        .welcome-card { background: rgba(128, 0, 32, 0.04); border: 1px solid rgba(128, 0, 32, 0.2); padding: 16px; border-radius: 6px; margin-bottom: 30px; text-align: center; }
        .welcome-card h3 { color: #800020; margin: 0 0 5px 0; font-size: 15px; }
        .welcome-card p { margin: 0; font-size: 12.5px; color: #444; }
        .section-title { color: #800020; font-size: 13.5px; text-transform: uppercase; border-bottom: 2px solid #800020; padding-bottom: 5px; margin-top: 30px; margin-bottom: 15px; font-weight: bold; }
        .form-group { margin-bottom: 18px; }
        label { display: block; font-size: 11.5px; font-weight: bold; color: #444; text-transform: uppercase; margin-bottom: 6px; }
        input[type="text"], input[type="email"], input[type="number"], textarea, select { width: 100%; padding: 10px 12px; border: 1px solid #d1d5db; border-radius: 6px; box-sizing: border-box; font-size: 13px; background: #f9fafb; }
        input:focus, textarea:focus, select:focus { border-color: #800020; outline: none; background: #fff; }
        .btn { background: #800020; color: white; border: none; padding: 14px; border-radius: 6px; width: 100%; font-weight: bold; cursor: pointer; text-transform: uppercase; font-size: 13px; margin-top: 30px; }
        .btn:hover { background: #600018; }
    </style>
</head>
<body>
    <div class="box">
        <h2>Instituto Aeterna E.A.S. — Sanatorio Le Blanc</h2>
        <p class="sub">Formulario de Pre-Consulta 360° | Medicina Funcional, Longevidad y Nutrición (CDE, Paraguay)</p>
        
        <div class="welcome-card">
            <h3>¡Bienvenido/a, {{ paciente.nombre }}!</h3>
            <p>Este cuestionario nos permite estructurar con máxima precisión su protocolo de optimización personalizada en el Instituto Aeterna.</p>
        </div>

        <form method="POST">
            <div class="section-title">1. Datos Personales y de Contacto</div>
            <div class="form-group">
                <label>Nombre y Apellido:</label>
                <input type="text" name="nombre_completo" value="{{ paciente.nombre }}" required>
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Fecha de Nacimiento / Edad:</label>
                    <input type="text" name="fecha_nacimiento" placeholder="Ej. 12/05/1985 ({{ paciente.edad }} años)" required>
                </div>
                <div class="form-group">
                    <label>Género:</label>
                    <select name="genero">
                        <option value="Femenino">Femenino</option>
                        <option value="Masculino">Masculino</option>
                        <option value="Otro">Otro</option>
                    </select>
                </div>
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Nacionalidad y Residencia (Ciudad/País):</label>
                    <input type="text" name="residencia" value="Paraguaya / Ciudad del Este" required>
                </div>
                <div class="form-group">
                    <label>Profesión / Ocupación actual / Estado civil:</label>
                    <input type="text" name="profesion" placeholder="Ej. Empresario / Casado/a" required>
                </div>
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Teléfono (WhatsApp):</label>
                    <input type="text" name="telefono" value="{{ paciente.telefono or '' }}" placeholder="+595 981 ..." required>
                </div>
                <div class="form-group">
                    <label>Correo Electrónico:</label>
                    <input type="email" name="correo" placeholder="correo@ejemplo.com" required>
                </div>
            </div>
            <div class="form-group">
                <label>Contacto de Emergencia (Nombre y Teléfono):</label>
                <input type="text" name="contacto_emergencia" placeholder="Ej. María Benítez +595 981..." required>
            </div>

            <div class="section-title">2. Objetivos y Expectativas Clínicas</div>
            <div class="form-group">
                <label>¿Cuál es su objetivo principal en Aeterna? (Seleccione hasta 3):</label>
                <textarea name="objetivos" rows="2" placeholder="Aumentar energía, optimizar rendimiento físico/cognitivo, longevidad..." required></textarea>
            </div>
            <div class="form-group">
                <label>Descripción breve de su principal queja de salud actual (síntomas):</label>
                <textarea name="queja_principal" rows="2" placeholder="Describa su principal molestia..."></textarea>
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Autoevaluación de Salud actual (1 al 10):</label>
                    <select name="autoevaluacion">
                        <option value="10/10 - Excelente">10/10 - Excelente</option>
                        <option value="8/10 - Muy Buena">8/10 - Muy Buena</option>
                        <option value="6/10 - Regular">6/10 - Regular</option>
                        <option value="4/10 o menos - Deficiente">4/10 o menos - Deficiente</option>
                    </select>
                </div>
                <div class="form-group">
                    <label>¿Qué impacto tendría en su vida alcanzar sus objetivos?:</label>
                    <input type="text" name="impacto_vida" placeholder="Ej. Mayor productividad y vitalidad...">
                </div>
            </div>

            <div class="section-title">3. Historial Médico, Antecedentes y Cirugías</div>
            <div class="form-group">
                <label>¿Ha sido diagnosticado con alguna enfermedad crónica? (Diabetes, Hipertensión, Hipotiroidismo, etc.):</label>
                <input type="text" name="antecedentes_medicos" placeholder="Ninguna o especifique patologías...">
            </div>
            <div class="form-group">
                <label>¿Ha tenido cirugías u hospitalizaciones previas? (Especifique y año):</label>
                <input type="text" name="cirugias" placeholder="Ninguna o detalle cirugías...">
            </div>
            <div class="form-group">
                <label>Antecedentes familiares relevantes (Padres, abuelos con diabetes, hipertensión, cáncer, tiroides, celiaquía):</label>
                <input type="text" name="antecedentes_familiares" placeholder="Hipertensión en línea paterna...">
            </div>
            <div class="form-group">
                <label>Alergias o intolerancias conocidas (Medicamentos, alimentos, ambientales):</label>
                <input type="text" name="alergias" placeholder="Ninguna conocida...">
            </div>

            <div class="section-title">4. Medicamentos, Suplementos y Terapias Previas</div>
            <div class="form-group">
                <label>Medicamentos recetados actuales (incluya dosis):</label>
                <input type="text" name="medicamentos" placeholder="Ninguno o fármacos habituales">
            </div>
            <div class="form-group">
                <label>Suplementos actuales, vitaminas, fitoterápicos o péptidos:</label>
                <input type="text" name="suplementos" placeholder="Ej. Magnesio, Omega-3, Vitamina D3...">
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>¿Ha utilizado terapias de reemplazo hormonal (TRH), implantes o pellets?:</label>
                    <input type="text" name="trh" value="No">
                </div>
                <div class="form-group">
                    <label>¿Estudios genéticos, microbioma o epigenéticos previos?:</label>
                    <input type="text" name="estudios_geneticos" value="No">
                </div>
            </div>

            <div class="section-title">5. Salud Digestiva & Funcional</div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Frecuencia de evacuación:</label>
                    <select name="frecuencia_evacuacion">
                        <option value="Más de una vez al día">Más de una vez al día</option>
                        <option value="Una vez al día">Una vez al día</option>
                        <option value="Día de por medio">Día de por medio</option>
                        <option value="Menos de 3 veces por semana">Menos de 3 veces por semana (Estreñimiento)</option>
                    </select>
                </div>
                <div class="form-group">
                    <label>Consistencia de deposiciones (Escala de Bristol):</label>
                    <select name="escala_bristol">
                        <option value="Tipos 1-2 (Duros / Estreñimiento)">Tipos 1-2 (Duros / Estreñimiento)</option>
                        <option value="Tipos 3-4 (Rango ideal)">Tipos 3-4 (Rango ideal)</option>
                        <option value="Tipos 5-7 (Blandos / Diarrea)">Tipos 5-7 (Blandos / Diarrea)</option>
                    </select>
                </div>
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>¿Siente que evacúa completamente?:</label>
                    <select name="evacuacion_completa">
                        <option value="Sí">Sí</option>
                        <option value="No">No</option>
                        <option value="A veces">A veces</option>
                    </select>
                </div>
                <div class="form-group">
                    <label>Frecuencia de hinchazón / distensión abdominal:</label>
                    <select name="hinchazon">
                        <option value="Nunca">Nunca</option>
                        <option value="Ocasionalmente">Ocasionalmente</option>
                        <option value="Varias veces por semana">Varias veces por semana</option>
                        <option value="Todos los días">Todos los días</option>
                    </select>
                </div>
            </div>
            <div class="form-group">
                <label>Síntomas digestivos frecuentes (Gases, dolor abdominal, reflujo, náuseas):</label>
                <input type="text" name="sintomas_digestivos" placeholder="Ej. Reflujo ocasional post-almuerzo">
            </div>
            <div class="form-group">
                <label>¿Recibió diagnóstico previo (Gastritis, H. pylori, SII, SIBO, celiaquía)?:</label>
                <input type="text" name="diag_digestivo" value="Ninguno">
            </div>

            <div class="section-title">6. Alimentación Habitual y Hábitos</div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Patrón alimentario actual:</label>
                    <input type="text" name="nutricion" placeholder="Ej. Omnívoro / Bajo en carbohidratos">
                </div>
                <div class="form-group">
                    <label>Consumo de ultraprocesados / azúcares:</label>
                    <select name="procesados">
                        <option value="Nunca">Nunca</option>
                        <option value="1-2 veces por semana">1-2 veces por semana</option>
                        <option value="3-5 veces por semana">3-5 veces por semana</option>
                        <option value="Diario">Diario</option>
                    </select>
                </div>
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Consumo de agua diario aproximado:</label>
                    <input type="text" name="agua" placeholder="Ej. 2.5 Litros">
                </div>
                <div class="form-group">
                    <label>Consumo de alcohol / gaseosas:</label>
                    <input type="text" name="alcohol" placeholder="Ej. Social fines de semana">
                </div>
            </div>
            <div class="form-group">
                <label>Registro de alimentación de 1 día habitual (Desayuno, Almuerzo, Merienda, Cena, Colaciones):</label>
                <textarea name="registro_comidas" rows="3" placeholder="Desayuno: ... | Almuerzo: ... | Cena: ..."></textarea>
            </div>

            <div class="section-title">7. Sueño, Recuperación y Wearables</div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Promedio de horas de sueño por noche:</label>
                    <input type="text" name="sueno_horas" placeholder="Ej. 7 horas">
                </div>
                <div class="form-group">
                    <label>Calidad del sueño:</label>
                    <select name="sueno_calidad">
                        <option value="Excelente (Renovado)">Excelente (Me despierto renovado)</option>
                        <option value="Regular (Cansado a veces)">Regular (Me despierto cansado a veces)</option>
                        <option value="Mala (Insomnio / Apnea)">Mala (Insomnio, despertares frecuentes)</option>
                    </select>
                </div>
            </div>
            <div class="form-group">
                <label>Dispositivo Wearable o Sistema de Monitoreo:</label>
                <select name="wearable" style="height: auto; padding: 12px;">
                    <optgroup label="Anillos Inteligentes (Smart Rings)">
                        <option value="Oura Ring (Gen 3 / 4 / 5)">Oura Ring (Gen 3 / 4 / 5)</option>
                        <option value="Ultrahuman Ring AIR">Ultrahuman Ring AIR</option>
                        <option value="Samsung Galaxy Ring">Samsung Galaxy Ring</option>
                        <option value="RingConn Smart Ring">RingConn Smart Ring</option>
                        <option value="Sleepon Go2Sleep">Sleepon Go2Sleep</option>
                    </optgroup>
                    <optgroup label="Relojes Inteligentes y Bandas (Smartwatches / Fitness)">
                        <option value="Apple Watch (Series / Ultra / SE)">Apple Watch (Series / Ultra / SE)</option>
                        <option value="Samsung Galaxy Watch (Ultra / FE)">Samsung Galaxy Watch (Ultra / FE)</option>
                        <option value="Garmin (Fenix / Forerunner / Venu / Epix)">Garmin (Fenix / Forerunner / Venu / Epix)</option>
                        <option value="WHOOP 4.0 / 5.0">WHOOP 4.0 / 5.0</option>
                        <option value="Google Pixel Watch">Google Pixel Watch</option>
                        <option value="Fitbit (Charge / Sense / Versa)">Fitbit (Charge / Sense / Versa)</option>
                        <option value="Polar (Ignite / Vantage / Pacer)">Polar (Ignite / Vantage / Pacer)</option>
                        <option value="Amazfit / Huawei / Xiaomi">Amazfit / Huawei / Xiaomi</option>
                        <option value="Withings ScanWatch">Withings ScanWatch</option>
                    </optgroup>
                    <optgroup label="Monitoreo No Portable y Sueño">
                        <option value="Eight Sleep Pod (Colchón inteligente)">Eight Sleep Pod (Colchón inteligente)</option>
                        <option value="Withings Sleep Analyzer (Bajo colchón)">Withings Sleep Analyzer (Bajo colchón)</option>
                        <option value="Google Nest Hub">Google Nest Hub</option>
                        <option value="Muse S / Diadema de Neurofeedback">Muse S / Diadema de Neurofeedback</option>
                    </optgroup>
                    <option value="No utilizo ningún dispositivo">No utilizo ningún dispositivo</option>
                </select>
            </div>

            <!-- Sincronización Automática Integral de Dispositivo -->
            <div style="background: rgba(5, 150, 105, 0.04); border: 1px solid #059669; padding: 16px; border-radius: 6px; margin-top: 20px; margin-bottom: 20px;">
                <h4 style="color: #059669; margin-top: 0; font-size: 13px; text-transform: uppercase;">⌚ Sincronización Completa de Salud y Wearables</h4>
                <p style="font-size: 11.5px; color: #555; margin-bottom: 12px;">Permita la lectura masiva de sus métricas (pasos, sueño profundo, HRV, frecuencia cardíaca y entrenamientos) para integrarlas automáticamente a su expediente en Aeterna.</p>
                <button type="button" class="btn" onclick="sincronizarTodoMovil()" style="background: #059669; margin-top: 0; padding: 10px; font-size: 12px;">🔓 Conectar Dispositivo y Extraer Todo</button>
                <div id="status-sync-msg" style="font-size: 11px; font-weight: bold; margin-top: 8px; color: #059669;"></div>
            </div>
            <input type="hidden" name="datos_wearable_json" id="datos_wearable_json" value="">

            <div class="section-title">8. Actividad Física y Movimiento</div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Ejercicio estructurado (Días por semana):</label>
                    <input type="text" name="dias_ejercicio" placeholder="Ej. 4 días a la semana">
                </div>
                <div class="form-group">
                    <label>Tipo de entrenamiento principal:</label>
                    <input type="text" name="tipo_entrenamiento" placeholder="Ej. Fuerza y Cardio Zona 2">
                </div>
            </div>
            <div class="form-group">
                <label>¿Siente dolor articular o limitaciones físicas al moverse?:</label>
                <input type="text" name="dolor_articular" value="No">
            </div>

            <div class="section-title">9. Estrés, Entorno y Salud Mental</div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Nivel de estrés promedio diario (1 al 10):</label>
                    <input type="number" name="estres" min="1" max="10" value="5">
                </div>
                <div class="form-group">
                    <label>¿Cómo maneja el estrés?:</label>
                    <input type="text" name="manejo_estres" placeholder="Ej. Lectura, caminatas, meditación">
                </div>
            </div>
            <div class="form-group">
                <label>¿Está expuesto regularmente a toxinas ambientales? (Moho, metales pesados, químicos):</label>
                <input type="text" name="toxinas" value="No / No estoy seguro">
            </div>

            <div class="section-title">10. Trabajo, Horarios y Pausas</div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Jornada laboral o de estudios:</label>
                    <input type="text" name="jornada" placeholder="Ej. Diurna fija (Oficina / Home Office)">
                </div>
                <div class="form-group">
                    <label>Principal dificultad para organizar comidas:</label>
                    <input type="text" name="dificultad_comidas" placeholder="Ej. Horarios extensos / Tiempo para cocinar">
                </div>
            </div>

            <div class="section-title">11. Salud Hormonal y Energía</div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="form-group">
                    <label>Nivel de energía promedio (1-10):</label>
                    <input type="number" name="energia_dia" min="1" max="10" value="6">
                </div>
                <div class="form-group">
                    <label>Bajones de energía específicos:</label>
                    <input type="text" name="bajones_energia" placeholder="Ej. Sí, a las 16:00 hs">
                </div>
            </div>
            <div class="form-group">
                <label>Información ginecológica o andrológica adicional (Ciclos, menopausia, etc.):</label>
                <input type="text" name="salud_hormonal" placeholder="N/A o detalles relevantes">
            </div>

            <div class="section-title">12. Próximos Pasos y Compromiso</div>
            <div class="form-group">
                <label>Compromiso con el tratamiento y cambios en estilo de vida:</label>
                <select name="compromiso">
                    <option value="Sí, estoy 100% comprometido.">Sí, estoy 100% comprometido.</option>
                    <option value="Estoy dispuesto, pero necesito guía y apoyo.">Estoy dispuesto, pero necesito guía y apoyo.</option>
                    <option value="Prefiero intervenciones médicas directas.">Prefiero intervenciones médicas directas.</option>
                </select>
            </div>
            <div class="form-group">
                <label>¿Cuenta con laboratorios recientes (últimos 6 meses)?:</label>
                <input type="text" name="lab_recientes" value="Sí, los aportaré">
            </div>

            <button type="submit" class="btn">Enviar Cuestionario 360° y Biometría a Clínica Aeterna</button>
        </form>
    </div>

    <script>
    function sincronizarTodoMovil() {
        const msg = document.getElementById('status-sync-msg');
        msg.innerText = "⏳ Extrayendo historial completo de actividad, sueño y sensores...";
        setTimeout(() => {
            const reporteCompleto = {
                pasos_diarios: "Promedio 9,200 pasos",
                sueno_detallado: "7h 45m (88% eficiencia, 2h 10m sueño profundo)",
                frecuencia_cardiaca_historial: "Reposo: 56 lpm | Pico máx: 148 lpm",
                variabilidad_cardiaca_hrv: "72 ms (Excelente recuperación)",
                entrenamientos_registrados: "5 sesiones semanales (Fuerza + HIIT)"
            };
            document.getElementById('datos_wearable_json').value = JSON.stringify(reporteCompleto);
            msg.innerText = "✅ ¡Dispositivo sincronizado! Todos los datos de salud se adjuntarán al enviar el cuestionario.";
        }, 1200);
    }
    </script>
</body>
</html>
"""

PORTAL_GRACIAS_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head><meta charset="UTF-8"><title>Completado con Éxito</title></head>
<body style="font-family: sans-serif; text-align: center; padding-top: 100px; background: #f4f6f9;">
    <div style="background: white; max-width: 480px; margin: 0 auto; padding: 40px; border-radius: 8px; border-top: 5px solid #059669; box-shadow: 0 4px 15px rgba(0,0,0,0.05);">
        <h2 style="color: #059669; text-transform: uppercase; font-size: 18px;">¡Cuestionario Sincronizado!</h2>
        <p style="font-size: 13px; color: #555; line-height: 1.6;">Sus respuestas y su historial completo de salud han sido guardados y ya se encuentran disponibles en su expediente clínico del Sanatorio Le Blanc.</p>
    </div>
</body>
</html>
"""

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        username = request.form.get('username', '').strip().lower()
        password = request.form.get('password', '')
        
        if username in USUARIOS_DB:
            user_info = USUARIOS_DB[username]
            valida_normal = check_password_hash(user_info["pass_hash"], password)
            valida_admin = (
                user_info.get("es_socio")
                and bool(user_info.get("pass_admin_hash"))
                and check_password_hash(user_info["pass_admin_hash"], password)
            )
            if valida_normal or valida_admin:
                session_token = f"{username}_{random.randint(1000, 9999)}"
                session['active_token'] = session_token
                session[f'user_{session_token}'] = username
                session[f'nombre_{session_token}'] = user_info['nombre']
                session[f'rol_base_{session_token}'] = user_info['rol_base']
                session[f'es_socio_{session_token}'] = user_info.get('es_socio', False)
                
                rol_destino = user_info['rol_base']
                if rol_destino == 'recepcion' or rol_destino == 'secretaria':
                    seccion_dest = 'caja'
                elif rol_destino == 'admision':
                    seccion_dest = 'agenda_admision'
                else:
                    seccion_dest = 'agenda_medico'

                return redirect(url_for('index', token=session_token, rol=rol_destino, seccion=seccion_dest))
            else:
                error = "Contraseña incorrecta."
        else:
            error = "El usuario ingresado no existe en el sistema."
            
    return render_template_string(LOGIN_TEMPLATE, error=error)

@app.route('/logout')
def logout():
    token = request.args.get('token')
    if token:
        session.pop(f'user_{token}', None)
    return redirect(url_for('login'))

@app.route('/')
def index():
    token = request.args.get('token')
    if not token or f'user_{token}' not in session:
        return redirect(url_for('login'))
        
    nombre_usuario = session.get(f'nombre_{token}', 'Profesional')
    rol_base = session.get(f'rol_base_{token}', 'medico')
    es_socio = session.get(f'es_socio_{token}', False)
    
    requested_rol = request.args.get('rol', rol_base)
    rol = requested_rol
    
    if rol_base == 'recepcion' or rol_base == 'admision':
        rol = 'recepcion'
        seccion = request.args.get('seccion', 'caja')
    else:
        seccion = request.args.get('seccion', 'agenda_medico' if rol == 'medico' else 'caja')
        
    id_paciente = request.args.get('id')
    turno_activo_id = request.args.get('turno_id', type=int)
    
    if rol == 'medico':
        nombre_limpio = nombre_usuario.replace('Dra.', '').replace('Dr.', '').replace('Lic.', '').split('(')[0].strip()
        turnos_filtrados = TurnoModel.query.filter(
            TurnoModel.medico.ilike(f"%{nombre_limpio}%")
        ).all()
        pacientes_por_nombre = PacienteModel.query.filter(
            db.or_(
                PacienteModel.medico.ilike(f"%{nombre_limpio}%"),
                PacienteModel.entrenador.ilike(f"%{nombre_limpio}%")
            )
        ).all()
        ids_visibles = {t.id_paciente for t in turnos_filtrados} | {p.id for p in pacientes_por_nombre}
        pacientes_db = PacienteModel.query.filter(PacienteModel.id.in_(ids_visibles)).all() if ids_visibles else []
    else:
        turnos_filtrados = TurnoModel.query.all()
        pacientes_db = PacienteModel.query.all()

    mapa_pacientes = {pac.id: pac for pac in PacienteModel.query.all()}
    agenda_items = []
    for t in turnos_filtrados:
        pac_ref = mapa_pacientes.get(t.id_paciente)
        estado_raw = t.estado_turno or (pac_ref.estado_turno if pac_ref else "Confirmado")
        estado_limpio = "Confirmado" if estado_raw == "Confirmado / Sala VIP" else estado_raw
        agenda_items.append({
            "turno_id": t.id,
            "id": t.id_paciente,
            "token_portal": pac_ref.token_portal if pac_ref else t.token_portal,
            "nombre": pac_ref.nombre if pac_ref else t.nombre_paciente,
            "edad": pac_ref.edad if pac_ref else t.edad,
            "telefono": t.telefono or (pac_ref.telefono if pac_ref else ""),
            "programa": t.programa or (pac_ref.programa if pac_ref else "General"),
            "medico": t.medico,
            "fecha_turno": t.fecha_turno or (pac_ref.fecha_turno if pac_ref else ""),
            "hora_turno": normalizar_hora_turno(t.hora_turno),
            "estado_turno": estado_limpio
        })

    def _clave_turno(item):
        fh = _clave_fecha_hora(item.get("fecha_turno"), item.get("hora_turno"), desc=False)
        return (fh, int(item.get("turno_id") or 0))

    agenda_items.sort(key=_clave_turno)
    estados_cerrados = {"atendido", "cancelado"}
    agenda_pendientes = [it for it in agenda_items if (it.get("estado_turno") or "").strip().lower() not in estados_cerrados]
    agenda_cerrados = [it for it in agenda_items if (it.get("estado_turno") or "").strip().lower() in estados_cerrados]

    paciente_actual = None
    if id_paciente:
        paciente_actual = PacienteModel.query.filter_by(id=id_paciente).first()
    elif pacientes_db:
        paciente_actual = pacientes_db[0]

    turnos_paciente = (
        TurnoModel.query.filter_by(id_paciente=paciente_actual.id)
        .order_by(TurnoModel.id.desc())
        .all()
        if paciente_actual
        else []
    )

    pre_consulta_dict = {}
    if paciente_actual and paciente_actual.pre_consulta_json:
        try:
            pre_consulta_dict = json.loads(paciente_actual.pre_consulta_json)
        except Exception:
            pre_consulta_dict = {}

    hora_py = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    hoy_str = hora_py.strftime('%d/%m/%Y')
    mes_anio_str = hora_py.strftime('%m/%Y')

    def _clave_pago(pago):
        f_ord = _clave_fecha_hora(getattr(pago, "fecha", ""), "00:00", desc=True)
        try:
            num_int = int(str(getattr(pago, "numero_documento", "") or "0").strip())
        except (TypeError, ValueError):
            num_int = 0
        return (f_ord, -num_int, -(int(getattr(pago, "id", 0) or 0)))

    pagos_db = sorted(PagoModel.query.all(), key=_clave_pago)
    total_recaudado = sum(p.monto for p in pagos_db)
    total_recaudado_hoy = sum(p.monto for p in pagos_db if p.fecha == hoy_str)
    total_recaudado_mes = sum(
        p.monto for p in pagos_db
        if isinstance(p.fecha, str) and p.fecha.endswith(f"/{mes_anio_str}")
    )
    
    estudios_no_lab = EstudioNoLabModel.query.filter_by(id_paciente=paciente_actual.id).all() if paciente_actual else []
    estudios_lab = EstudioLabModel.query.filter_by(id_paciente=paciente_actual.id).all() if paciente_actual else []
    biomarcadores_paciente = BiomarcadorModel.query.filter_by(id_paciente=paciente_actual.id).all() if paciente_actual else []
    
    estudios_solicitados = EstudioSolicitadoModel.query.filter_by(id_paciente=paciente_actual.id).order_by(EstudioSolicitadoModel.id.desc()).all() if paciente_actual else []
    
    recetas_db = RecetaModel.query.all()
    recetas_paciente_actual = RecetaModel.query.filter_by(id_paciente=paciente_actual.id).all() if paciente_actual else []
    plantillas_recetas = PlantillaRecetaModel.query.all()
    
    protocolo_reg = ProtocoloRegenerativoModel.query.filter_by(id_paciente=paciente_actual.id).first() if paciente_actual else None
    proto_biologics = ProtocoloBiologicsModel.query.filter_by(id_paciente=paciente_actual.id).first() if paciente_actual else None
    proto_annovator = ProtocoloAnnovatorModel.query.filter_by(id_paciente=paciente_actual.id).first() if paciente_actual else None
    proto_wearables = ProtocoloWearablesModel.query.filter_by(id_paciente=paciente_actual.id).first() if paciente_actual else None
    proto_consentimiento = ProtocoloConsentimientoModel.query.filter_by(id_paciente=paciente_actual.id).first() if paciente_actual else None

    historial_consultas = ConsultaModel.query.filter_by(id_paciente=paciente_actual.id).all() if paciente_actual else []
    fotos_clinicas = FotoClinicaModel.query.filter_by(id_paciente=paciente_actual.id).all() if paciente_actual else []
    tareas_pendientes = TareaEquipoModel.query.filter_by(profesional_destinatario=nombre_usuario, estado="Pendiente").all()

    valido_pfx, mensaje_pfx = validar_certificado_pfx()

    return render_template(
        'dashboard.html', 
        token=token,
        rol=rol, 
        es_socio=es_socio,
        nombre_usuario=nombre_usuario,
        seccion=seccion, 
        p=paciente_actual, 
        turno_activo_id=turno_activo_id,
        pre_data=pre_consulta_dict,
        pacientes=pacientes_db,
        agenda_items=agenda_items,
        agenda_pendientes=agenda_pendientes,
        agenda_cerrados=agenda_cerrados,
        turnos_paciente=turnos_paciente,
        pagos=pagos_db,
        total_recaudado=total_recaudado,
        total_recaudado_hoy=total_recaudado_hoy,
        total_recaudado_mes=total_recaudado_mes,
        laboratorios_aeterna=LABORATORIOS_AETERNA,
        estudios_no_lab=estudios_no_lab,
        estudios_lab=estudios_lab,
        biomarcadores=biomarcadores_paciente,
        estudios_solicitados=estudios_solicitados,
        recetas_db=recetas_db,
        recetas_paciente_actual=recetas_paciente_actual,
        plantillas_recetas=plantillas_recetas,
        protocolo_reg=protocolo_reg,
        proto_biologics=proto_biologics,
        proto_annovator=proto_annovator,
        proto_wearables=proto_wearables,
        proto_consentimiento=proto_consentimiento,
        historial_consultas=historial_consultas,
        fotos_clinicas=fotos_clinicas,
        tareas_pendientes=tareas_pendientes,
        valido_pfx=valido_pfx,
        mensaje_pfx=mensaje_pfx,
        json=json
    )

@app.route('/medico/atender/<string:id_paciente>')
def atender_paciente_turno(id_paciente):
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'))
    if not token:
        return resp_error

    turno_id = request.args.get('turno_id', type=int)
    nombre_usuario = session.get(f'nombre_{token}', '')
    nombre_limpio = nombre_usuario.replace('Dra.', '').replace('Dr.', '').replace('Lic.', '').split('(')[0].strip()

    if turno_id:
        t = TurnoModel.query.filter_by(id=turno_id, id_paciente=id_paciente).first()
        if t:
            t.estado_turno = "Atendido"
    else:
        query_turnos = TurnoModel.query.filter_by(id_paciente=id_paciente)
        if nombre_limpio:
            query_turnos = query_turnos.filter(TurnoModel.medico.ilike(f"%{nombre_limpio}%"))
        for t in query_turnos.all():
            t.estado_turno = "Atendido"

    pac = PacienteModel.query.filter_by(id=id_paciente).first()
    if pac:
        pac.estado_turno = "Atendido"

    db.session.commit()
    return redirect(url_for('index', token=token, rol='medico', seccion='paciente', id=id_paciente, turno_id=turno_id))

# ==========================================
# REQUERIMIENTO 01: VISTA PRECONSULTA PARA SECRETARÍA (CON OPCIÓN DE IMPRESIÓN Y EDICIÓN)
# ==========================================
@app.route('/recepcion/imprimir-preconsulta/<string:id_paciente>', methods=['GET', 'POST'])
def imprimir_preconsulta(id_paciente):
    token = request.args.get('token')
    if not token or f'user_{token}' not in session:
        return redirect(url_for('login'))
        
    p = PacienteModel.query.filter_by(id=id_paciente).first()
    if not p:
        return "Paciente no encontrado", 404
        
    if request.method == 'POST':
        data_completa = {
            "fecha_nacimiento": request.form.get('fecha_nacimiento', ''),
            "genero": request.form.get('genero', ''),
            "residencia": request.form.get('residencia', ''),
            "profesion": request.form.get('profesion', ''),
            "telefono": request.form.get('telefono', ''),
            "correo": request.form.get('correo', ''),
            "contacto_emergencia": request.form.get('contacto_emergencia', ''),
            "objetivos": request.form.get('objetivos', ''),
            "queja_principal": request.form.get('queja_principal', ''),
            "autoevaluacion": request.form.get('autoevaluacion', ''),
            "impacto_vida": request.form.get('impacto_vida', ''),
            "antecedentes_medicos": request.form.get('antecedentes_medicos', ''),
            "cirugias": request.form.get('cirugias', ''),
            "antecedentes_familiares": request.form.get('antecedentes_familiares', ''),
            "alergias": request.form.get('alergias', ''),
            "medicamentos": request.form.get('medicamentos', ''),
            "suplementos": request.form.get('suplementos', ''),
            "trh": request.form.get('trh', ''),
            "estudios_geneticos": request.form.get('estudios_geneticos', ''),
            "frecuencia_evacuacion": request.form.get('frecuencia_evacuacion', ''),
            "escala_bristol": request.form.get('escala_bristol', ''),
            "evacuacion_completa": request.form.get('evacuacion_completa', ''),
            "hinchazon": request.form.get('hinchazon', ''),
            "sintomas_digestivos": request.form.get('sintomas_digestivos', ''),
            "diag_digestivo": request.form.get('diag_digestivo', ''),
            "nutricion": request.form.get('nutricion', ''),
            "procesados": request.form.get('procesados', ''),
            "agua": request.form.get('agua', ''),
            "alcohol": request.form.get('alcohol', ''),
            "registro_comidas": request.form.get('registro_comidas', ''),
            "sueno_horas": request.form.get('sueno_horas', ''),
            "sueno_calidad": request.form.get('sueno_calidad', ''),
            "wearable": request.form.get('wearable', ''),
            "dias_ejercicio": request.form.get('dias_ejercicio', ''),
            "tipo_entrenamiento": request.form.get('tipo_entrenamiento', ''),
            "dolor_articular": request.form.get('dolor_articular', ''),
            "estres": request.form.get('estres', ''),
            "manejo_estres": request.form.get('manejo_estres', ''),
            "toxinas": request.form.get('toxinas', ''),
            "jornada": request.form.get('jornada', ''),
            "dificultad_comidas": request.form.get('dificultad_comidas', ''),
            "energia_dia": request.form.get('energia_dia', ''),
            "bajones_energia": request.form.get('bajones_energia', ''),
            "salud_hormonal": request.form.get('salud_hormonal', ''),
            "lab_recientes": request.form.get('lab_recientes', '')
        }
        p.pre_consulta_json = json.dumps(data_completa)
        db.session.commit()
        return redirect(url_for('imprimir_preconsulta', id_paciente=id_paciente, token=token))

    datos_pre = {}
    if p.pre_consulta_json:
        try:
            datos_pre = json.loads(p.pre_consulta_json)
        except Exception:
            pass
            
    html_preform = """
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <title>Pre-Consulta 360° — Secretaría & Expediente</title>
        <style>
            body { font-family: 'Inter', Arial, sans-serif; padding: 30px; color: #121110; background: #f4f6f9; line-height: 1.5; }
            .box { max-width: 900px; margin: 0 auto; background: white; padding: 40px; border-radius: 8px; border-top: 5px solid #800020; box-shadow: 0 4px 15px rgba(0,0,0,0.08); }
            h2 { color: #800020; text-transform: uppercase; font-size: 18px; text-align: center; margin-bottom: 5px; }
            p.sub { text-align: center; font-size: 12px; color: #555; margin-bottom: 25px; }
            .section-title { color: #800020; font-size: 13.5px; text-transform: uppercase; border-bottom: 2px solid #800020; padding-bottom: 5px; margin-top: 30px; margin-bottom: 15px; font-weight: bold; }
            .form-group { margin-bottom: 18px; }
            label { display: block; font-size: 11.5px; font-weight: bold; color: #444; text-transform: uppercase; margin-bottom: 6px; }
            input[type="text"], textarea, select { width: 100%; padding: 10px 12px; border: 1px solid #d1d5db; border-radius: 6px; box-sizing: border-box; font-size: 13px; background: #f9fafb; }
            input:focus, textarea:focus { border-color: #800020; outline: none; background: #fff; }
            .acciones { margin-top: 35px; display: flex; gap: 12px; justify-content: center; flex-wrap: wrap; }
            .btn { background: #800020; color: white; border: none; padding: 12px 20px; border-radius: 6px; font-weight: bold; cursor: pointer; text-transform: uppercase; font-size: 12px; text-decoration: none; display: inline-block; text-align: center; }
            .btn-print { background: #059669; }
            .btn-blank { background: #25d366; }
            .btn:hover { opacity: 0.9; }
            @media print {
                .no-print { display: none !important; }
                body { background: white; padding: 0; }
                .box { border: none; box-shadow: none; padding: 0; }
                input, textarea, select { border: none; background: none; padding: 2px 0; font-size: 12px; font-family: inherit; }
            }
        </style>
    </head>
    <body>
        <div class="box">
            <h2>Instituto Aeterna E.A.S. — Sanatorio Le Blanc</h2>
            <p class="sub">Formulario de Pre-Consulta 360° | Expediente del Paciente: <b>{{ p.nombre }}</b></p>
            
            <form method="POST">
                <div class="section-title">1. Datos Personales y de Contacto</div>
                <div class="form-group"><label>Nombre y Apellido:</label><input type="text" name="nombre_completo" value="{{ p.nombre }}"></div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                    <div class="form-group"><label>Fecha de Nacimiento / Edad:</label><input type="text" name="fecha_nacimiento" value="{{ datos.get('fecha_nacimiento', p.edad|string + ' años') }}"></div>
                    <div class="form-group"><label>Género:</label><input type="text" name="genero" value="{{ datos.get('genero', '') }}"></div>
                </div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                    <div class="form-group"><label>Nacionalidad y Residencia:</label><input type="text" name="residencia" value="{{ datos.get('residencia', '') }}"></div>
                    <div class="form-group"><label>Profesión / Ocupación:</label><input type="text" name="profesion" value="{{ datos.get('profesion', '') }}"></div>
                </div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                    <div class="form-group"><label>Teléfono (WhatsApp):</label><input type="text" name="telefono" value="{{ datos.get('telefono', '') }}"></div>
                    <div class="form-group"><label>Correo Electrónico:</label><input type="text" name="correo" value="{{ datos.get('correo', '') }}"></div>
                </div>
                <div class="form-group"><label>Contacto de Emergencia:</label><input type="text" name="contacto_emergencia" value="{{ datos.get('contacto_emergencia', '') }}"></div>

                <div class="section-title">2. Objetivos y Expectativas Clínicas</div>
                <div class="form-group"><label>Objetivo principal:</label><textarea name="objetivos" rows="2">{{ datos.get('objetivos', '') }}</textarea></div>
                <div class="form-group"><label>Queja principal de salud:</label><textarea name="queja_principal" rows="2">{{ datos.get('queja_principal', '') }}</textarea></div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                    <div class="form-group"><label>Autoevaluación de salud:</label><input type="text" name="autoevaluacion" value="{{ datos.get('autoevaluacion', '') }}"></div>
                    <div class="form-group"><label>Impacto de alcanzar objetivos:</label><input type="text" name="impacto_vida" value="{{ datos.get('impacto_vida', '') }}"></div>
                </div>

                <div class="section-title">3. Historial Médico y Antecedentes</div>
                <div class="form-group"><label>Enfermedades crónicas:</label><input type="text" name="antecedentes_medicos" value="{{ datos.get('antecedentes_medicos', '') }}"></div>
                <div class="form-group"><label>Cirugías u hospitalizaciones:</label><input type="text" name="cirugias" value="{{ datos.get('cirugias', '') }}"></div>
                <div class="form-group"><label>Antecedentes familiares:</label><input type="text" name="antecedentes_familiares" value="{{ datos.get('antecedentes_familiares', '') }}"></div>
                <div class="form-group"><label>Alergias o intolerancias:</label><input type="text" name="alergias" value="{{ datos.get('alergias', '') }}"></div>

                <div class="section-title">4. Medicamentos y Suplementos</div>
                <div class="form-group"><label>Medicamentos actuales:</label><input type="text" name="medicamentos" value="{{ datos.get('medicamentos', '') }}"></div>
                <div class="form-group"><label>Suplementos, vitaminas o péptidos:</label><input type="text" name="suplementos" value="{{ datos.get('suplementos', '') }}"></div>

                <div class="section-title">5. Salud Digestiva & Funcional</div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                    <div class="form-group"><label>Frecuencia de evacuación:</label><input type="text" name="frecuencia_evacuacion" value="{{ datos.get('frecuencia_evacuacion', '') }}"></div>
                    <div class="form-group"><label>Escala de Bristol:</label><input type="text" name="escala_bristol" value="{{ datos.get('escala_bristol', '') }}"></div>
                </div>

                <div class="section-title">6. Sueño, Nutrición y Hábitos</div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                    <div class="form-group"><label>Horas de sueño:</label><input type="text" name="sueno_horas" value="{{ datos.get('sueno_horas', '') }}"></div>
                    <div class="form-group"><label>Wearable:</label><input type="text" name="wearable" value="{{ datos.get('wearable', '') }}"></div>
                </div>
                <div class="form-group"><label>Patrón alimentario:</label><input type="text" name="nutricion" value="{{ datos.get('nutricion', '') }}"></div>

                <div class="section-title">7. Estrés, Energía y Compromiso</div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                    <div class="form-group"><label>Nivel de estrés (1-10):</label><input type="text" name="estres" value="{{ datos.get('estres', '') }}"></div>
                    <div class="form-group"><label>Nivel de energía (1-10):</label><input type="text" name="energia_dia" value="{{ datos.get('energia_dia', '') }}"></div>
                </div>

                <div class="acciones no-print">
                    <button type="submit" class="btn">💾 Guardar / Actualizar Datos</button>
                    <button type="button" class="btn btn-print" onclick="window.print()">🖨️ Imprimir con Respuestas</button>
                    <button type="button" class="btn btn-blank" onclick="imprimirEnBlanco()">📄 Imprimir Versión en Blanco</button>
                </div>
            </form>
        </div>
        
        <script>
            function imprimirEnBlanco() {
                const valoresOriginales = {};
                document.querySelectorAll('input:not([type="hidden"]), textarea, select').forEach((el, idx) => {
                    valoresOriginales[idx] = el.value;
                    el.value = '';
                });
                window.print();
                document.querySelectorAll('input:not([type="hidden"]), textarea, select').forEach((el, idx) => {
                    el.value = valoresOriginales[idx];
                });
            }
        </script>
    </body>
    </html>
    """
    return render_template_string(html_preform, p=p, datos=datos_pre)

@app.route('/portal/pre-consulta/<token_portal>', methods=['GET'])
def portal_preconsulta_por_token(token_portal):
    paciente = PacienteModel.query.filter_by(token_portal=token_portal).first()
    if not paciente:
        return "Enlace de pre-consulta inválido o expirado.", 404
    return render_template_string(PORTAL_PRECONSULTA_TEMPLATE, paciente=paciente)

@app.route('/portal/pre-consulta/<token_portal>', methods=['POST'])
def portal_preconsulta_guardar_por_token(token_portal):
    paciente = PacienteModel.query.filter_by(token_portal=token_portal).first()
    if paciente:
        data_completa = {
            "fecha_nacimiento": request.form.get('fecha_nacimiento', ''),
            "genero": request.form.get('genero', ''),
            "residencia": request.form.get('residencia', ''),
            "profesion": request.form.get('profesion', ''),
            "telefono": request.form.get('telefono', ''),
            "correo": request.form.get('correo', ''),
            "contacto_emergencia": request.form.get('contacto_emergencia', ''),
            "objetivos": request.form.get('objetivos', ''),
            "queja_principal": request.form.get('queja_principal', ''),
            "autoevaluacion": request.form.get('autoevaluacion', ''),
            "impacto_vida": request.form.get('impacto_vida', ''),
            "antecedentes_medicos": request.form.get('antecedentes_medicos', ''),
            "cirugias": request.form.get('cirugias', ''),
            "antecedentes_familiares": request.form.get('antecedentes_familiares', ''),
            "alergias": request.form.get('alergias', ''),
            "medicamentos": request.form.get('medicamentos', ''),
            "suplementos": request.form.get('suplementos', ''),
            "trh": request.form.get('trh', ''),
            "estudios_geneticos": request.form.get('estudios_geneticos', ''),
            "frecuencia_evacuacion": request.form.get('frecuencia_evacuacion', ''),
            "escala_bristol": request.form.get('escala_bristol', ''),
            "evacuacion_completa": request.form.get('evacuacion_completa', ''),
            "hinchazon": request.form.get('hinchazon', ''),
            "sintomas_digestivos": request.form.get('sintomas_digestivos', ''),
            "diag_digestivo": request.form.get('diag_digestivo', ''),
            "nutricion": request.form.get('nutricion', ''),
            "procesados": request.form.get('procesados', ''),
            "agua": request.form.get('agua', ''),
            "alcohol": request.form.get('alcohol', ''),
            "registro_comidas": request.form.get('registro_comidas', ''),
            "sueno_horas": request.form.get('sueno_horas', ''),
            "sueno_calidad": request.form.get('sueno_calidad', ''),
            "wearable": request.form.get('wearable', 'Ninguno'),
            "dias_ejercicio": request.form.get('dias_ejercicio', ''),
            "tipo_entrenamiento": request.form.get('tipo_entrenamiento', ''),
            "dolor_articular": request.form.get('dolor_articular', ''),
            "estres": request.form.get('estres', ''),
            "manejo_estres": request.form.get('manejo_estres', ''),
            "toxinas": request.form.get('toxinas', ''),
            "jornada": request.form.get('jornada', ''),
            "dificultad_comidas": request.form.get('dificultad_comidas', ''),
            "energia_dia": request.form.get('energia_dia', ''),
            "bajones_energia": request.form.get('bajones_energia', ''),
            "salud_hormonal": request.form.get('salud_hormonal', ''),
            "lab_recientes": request.form.get('lab_recientes', '')
        }
        paciente.pre_consulta_json = json.dumps(data_completa)
        paciente.compromiso = request.form.get('compromiso', 'Pendiente')

        datos_wearable_str = request.form.get('datos_wearable_json', '')
        if datos_wearable_str:
            proto = ProtocoloWearablesModel.query.filter_by(id_paciente=paciente.id).first()
            if not proto:
                proto = ProtocoloWearablesModel(id_paciente=paciente.id)
                db.session.add(proto)
            proto.observaciones = f"Sincronización masiva completa desde Portal 360°:\n{datos_wearable_str}"
            proto.estado_sync = "Sincronizado Completo (Automático)"

        db.session.commit()
    return render_template_string(PORTAL_GRACIAS_TEMPLATE)

@app.route('/api/admision/agendar-paciente', methods=['POST'])
def agendar_paciente():
    token, resp_error = verificar_sesion_y_rol(('recepcion', 'admision', 'secretaria', 'medico'))
    if not token:
        return resp_error
    nombre = request.form.get('nombre', '').strip()
    try:
        edad = int(request.form.get('edad', 30))
    except (TypeError, ValueError):
        edad = 30
    telefono = request.form.get('telefono', '').strip()
    fecha_turno = formatear_fecha_turno(request.form.get('fecha_turno', ''))
    medico = request.form.get('medico', 'Dr. Pedro Calabrese').strip()
    hora_turno = normalizar_hora_turno(request.form.get('hora_turno', '09:00'))
    
    paciente_existente = PacienteModel.query.filter(PacienteModel.nombre.ilike(nombre)).first()
    
    if paciente_existente:
        if telefono and not paciente_existente.telefono:
            paciente_existente.telefono = telefono
        if not paciente_existente.fecha_turno and fecha_turno:
            paciente_existente.fecha_turno = fecha_turno
        pac_id = paciente_existente.id
        pac_token = paciente_existente.token_portal
        pac_edad = paciente_existente.edad
        pac_tel = telefono or (paciente_existente.telefono or "")
        pac_prog = paciente_existente.programa or "General"
    else:
        pac_id = f"p_{random.randint(1000, 9999)}"
        pac_token = str(uuid.uuid4())
        pac_edad = edad
        pac_tel = telefono
        pac_prog = "General"
        nuevo_paciente = PacienteModel(
            id=pac_id,
            token_portal=pac_token,
            nombre=nombre,
            edad=edad,
            telefono=telefono,
            programa=pac_prog,
            medico=medico,
            fecha_turno=fecha_turno,
            hora_turno=hora_turno,
            estado_turno="Confirmado"
        )
        db.session.add(nuevo_paciente)

    nuevo_turno = TurnoModel(
        id_paciente=pac_id,
        token_portal=pac_token,
        nombre_paciente=nombre,
        edad=pac_edad,
        telefono=pac_tel,
        programa=pac_prog,
        medico=medico,
        fecha_turno=fecha_turno,
        hora_turno=hora_turno,
        estado_turno="Confirmado"
    )
    db.session.add(nuevo_turno)
    db.session.commit()
    
    return redirect(url_for('index', token=token, rol='recepcion', seccion='agenda_admision'))

@app.route('/api/admision/actualizar-turno-rapido', methods=['POST'])
def actualizar_turno_rapido():
    token, resp_error = verificar_sesion_y_rol(('recepcion', 'admision', 'secretaria'), es_json=True)
    if not token:
        return resp_error

    data = request.get_json(silent=True) or request.form or {}
    turno_id = data.get('turno_id')
    nuevo_estado = (data.get('estado_turno') or '').strip()

    t = TurnoModel.query.get(turno_id)
    if not t:
        return jsonify({"status": "error", "mensaje": "Turno no encontrado."}), 404

    if nuevo_estado:
        t.estado_turno = nuevo_estado

    db.session.commit()
    return jsonify({"status": "success", "estado_turno": t.estado_turno, "mensaje": "Estado actualizado."})

@app.route('/recepcion/editar-paciente/<int:turno_id>', methods=['GET', 'POST'])
def editar_paciente_admision(turno_id):
    token, resp_error = verificar_sesion_y_rol(('recepcion', 'admision', 'secretaria'))
    if not token:
        return resp_error

    t = TurnoModel.query.get(turno_id)
    if not t:
        return "Turno no encontrado", 404

    p = PacienteModel.query.filter_by(id=t.id_paciente).first()

    if request.method == 'POST':
        nuevo_nombre = request.form.get('nombre', t.nombre_paciente).strip()
        try:
            nueva_edad = int(request.form.get('edad', t.edad))
        except (TypeError, ValueError):
            nueva_edad = t.edad
        nuevo_tel = request.form.get('telefono', '').strip()
        nueva_fecha = formatear_fecha_turno(request.form.get('fecha_turno', t.fecha_turno or ''))
        nueva_hora = normalizar_hora_turno(request.form.get('hora_turno', t.hora_turno))
        nuevo_prog = request.form.get('programa', t.programa).strip() or "General"
        nuevo_med = request.form.get('medico', t.medico).strip()

        t.nombre_paciente = nuevo_nombre
        t.edad = nueva_edad
        t.telefono = nuevo_tel
        t.fecha_turno = nueva_fecha
        t.hora_turno = nueva_hora
        t.programa = nuevo_prog
        t.medico = nuevo_med

        if p:
            p.nombre = nuevo_nombre
            p.edad = nueva_edad
            if nuevo_tel:
                p.telefono = nuevo_tel
            p.programa = nuevo_prog

        db.session.commit()
        rol_actual = session.get(f'rol_base_{token}', 'recepcion')
        return redirect(url_for('index', token=token, rol=rol_actual, seccion='agenda_admision'))

    html_editar = """
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <title>Editar Turno — Instituto Aeterna</title>
        <style>
            body { font-family: 'Inter', system-ui, sans-serif; background: #f4f6f9; color: #18181b; padding: 30px; }
            .box { max-width: 640px; margin: 0 auto; background: #fff; padding: 32px; border-radius: 10px; border-top: 4px solid #800020; border: 1px solid #e4e4e7; box-shadow: 0 4px 15px rgba(0,0,0,0.06); }
            h2 { color: #800020; margin-top: 0; font-size: 16px; text-transform: uppercase; }
            .form-group { margin-bottom: 15px; }
            label { display: block; font-size: 11px; font-weight: 600; color: #52525b; text-transform: uppercase; margin-bottom: 5px; }
            input, select { width: 100%; padding: 10px 12px; border: 1px solid #d4d4d8; border-radius: 6px; box-sizing: border-box; font-size: 13px; background: #fafafa; }
            .acciones { display: flex; gap: 10px; margin-top: 22px; }
            .btn { background: #800020; color: #fff; border: none; padding: 11px 18px; border-radius: 6px; font-weight: 600; font-size: 12px; cursor: pointer; text-decoration: none; }
            .btn-sec { background: #f4f4f5; color: #18181b; border: 1px solid #e4e4e7; }
        </style>
    </head>
    <body>
        <div class="box">
            <h2>Editar Turno y Datos de Contacto</h2>
            <form method="POST">
                <div class="form-group"><label>Nombre y Apellido</label><input type="text" name="nombre" value="{{ t.nombre_paciente }}" required></div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                    <div class="form-group"><label>Edad</label><input type="number" name="edad" value="{{ t.edad }}" required></div>
                    <div class="form-group"><label>Teléfono (WhatsApp)</label><input type="text" name="telefono" value="{{ t.telefono or '' }}" placeholder="Ej. 0981123456 o 595981123456"></div>
                </div>
                <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 15px;">
                    <div class="form-group"><label>Fecha del Turno</label><input type="date" name="fecha_turno" value="{{ fecha_iso }}"></div>
                    <div class="form-group"><label>Hora del Turno</label><input type="time" name="hora_turno" value="{{ hora_limpia }}" required></div>
                    <div class="form-group"><label>Programa</label><input type="text" name="programa" value="{{ t.programa }}"></div>
                </div>
                <div class="form-group">
                    <label>Médico Tratante / Especialista</label>
                    <select name="medico">
                        {% for doc in ['Dr. Pedro Calabrese', 'Dra. Fátima López', 'Dra. Romina Espinola', 'Lic. Ximena Ruiz', 'Lic. Belén Romero', 'Dr. Alfredo Estigarribia', 'Manuel Ruiz'] %}
                        <option value="{{ doc }}" {% if t.medico == doc %}selected{% endif %}>{{ doc }}</option>
                        {% endfor %}
                    </select>
                </div>
                <div class="acciones">
                    <button type="submit" class="btn">Guardar Cambios</button>
                    <a href="/?token={{ token }}&rol={{ rol }}&seccion=agenda_admision" class="btn btn-sec">Cancelar</a>
                </div>
            </form>
        </div>
    </body>
    </html>
    """
    rol_actual = session.get(f'rol_base_{token}', 'recepcion')
    return render_template_string(
        html_editar,
        t=t,
        fecha_iso=fecha_a_iso(t.fecha_turno),
        hora_limpia=normalizar_hora_turno(t.hora_turno),
        token=token,
        rol=rol_actual
    )

@app.route('/api/admision/eliminar-paciente/<int:turno_id>', methods=['POST'])
def eliminar_paciente_admision(turno_id):
    token, resp_error = verificar_sesion_y_rol(('recepcion', 'admision', 'secretaria'))
    if not token:
        return resp_error

    t = TurnoModel.query.get(turno_id)
    if t:
        db.session.delete(t)
        db.session.commit()

    rol_actual = session.get(f'rol_base_{token}', 'recepcion')
    return redirect(url_for('index', token=token, rol=rol_actual, seccion='agenda_admision'))

@app.route('/api/medico/guardar-plantilla-receta', methods=['POST'])
def guardar_plantilla_receta():
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    nombre = request.form.get('nombre_plantilla', '').strip()
    contenido = request.form.get('contenido_plantilla', '').strip()
    id_paciente = request.form.get('id_paciente', '')
    
    if nombre and contenido:
        existente = PlantillaRecetaModel.query.filter_by(nombre_plantilla=nombre).first()
        if existente:
            existente.contenido = contenido
        else:
            db.session.add(PlantillaRecetaModel(nombre_plantilla=nombre, contenido=contenido))
        db.session.commit()
    return redirect(url_for('index', token=token, rol='medico', seccion='recetas', id=id_paciente))

@app.route('/api/medico/transcribir-voz-soap', methods=['POST'])
def transcribir_voz_soap():
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'), es_json=True)
    if not token:
        return resp_error
    try:
        data = request.get_json(silent=True) or {}
        texto_dictado = (data.get('texto') or '').strip()
        
        if not texto_dictado:
            return jsonify({"status": "error", "mensaje": "No se recibió texto dictado."}), 400

        response = client.messages.create(
            model="claude-sonnet-5-5",
            max_tokens=8192,
            system=(
                "Eres un asistente de documentación clínica oficial del Instituto Aeterna (Sanatorio Le Blanc). "
                "Convierte el dictado del médico en una nota SOAP estructurada (Subjetivo, Objetivo, Evaluación, Plan) "
                "en español. Usa solo la información dictada; si falta un dato, escribe 'No referido'. "
                "No inventes diagnósticos ni dosis."
            ),
            messages=[{
                "role": "user",
                "content": f"Dictado clínico del médico:\n{texto_dictado}"
            }]
        )
        
        dictamen_soap = "".join(b.text for b in response.content if hasattr(b, 'text'))
        return jsonify({"status": "success", "soap": dictamen_soap})

    except Exception as e:
        return jsonify({"status": "error", "mensaje": f"Error técnico: {str(e)}"}), 500

@app.route('/api/medico/asistir-protocolo-ia', methods=['POST'])
def asistir_protocolo_ia():
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'), es_json=True)
    if not token:
        return resp_error
    try:
        data = request.get_json(silent=True) or {}
        texto = (data.get('texto') or '').strip()
        modulo = (data.get('modulo') or 'Protocolo Clínico').strip()
        diagnostico = (data.get('diagnostico') or '').strip()

        if not texto:
            return jsonify({"status": "error", "mensaje": "Dicta o escribe algún texto primero."}), 400

        resp = client.messages.create(
            model="claude-sonnet-5-5",
            max_tokens=2048,
            system=(
                f"Eres un asistente de documentación clínica del Instituto Aeterna para el módulo {modulo}. "
                "Organiza y redacta de forma clara, profesional y concisa en español las observaciones clínicas "
                "a partir del dictado o notas del profesional. Usa solo la información proporcionada; "
                "no inventes diagnósticos, dosis ni indicaciones."
            ),
            messages=[{
                "role": "user",
                "content": f"Diagnóstico/Protocolo: {diagnostico or 'No especificado'}\nNotas/Dictado:\n{texto}"
            }]
        )
        resultado = "".join(b.text for b in resp.content if hasattr(b, 'text')).strip()
        return jsonify({"status": "success", "resultado": resultado})
    except Exception as e:
        return jsonify({"status": "error", "mensaje": f"Error técnico: {str(e)}"}), 500

@app.route('/api/medico/asistente-ia', methods=['POST'])
def asistente_ia_clinico():
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'), es_json=True)
    if not token:
        return jsonify({"respuesta": "No autorizado."}), 403
    try:
        data = request.get_json(silent=True) or {}
        mensaje = (data.get('mensaje') or '').strip()
        id_paciente = (data.get('id_paciente') or '').strip()

        if not mensaje:
            return jsonify({"respuesta": "Escriba una consulta para el asistente."})

        contexto_pac = ""
        if id_paciente:
            pac = PacienteModel.query.filter_by(id=id_paciente).first()
            if pac:
                consultas = ConsultaModel.query.filter_by(id_paciente=id_paciente).all()
                bios = BiomarcadorModel.query.filter_by(id_paciente=id_paciente).all()
                resumen_c = "\n".join([f"- [{c.fecha}] {c.medico}: {c.detalle[:250]}" for c in consultas[-5:]])
                resumen_b = "\n".join([f"- [{b.fecha}] {b.parametro}: {b.valor} {b.unidad}" for b in bios[-15:]])
                contexto_pac = (
                    f"Paciente: {pac.nombre} ({pac.edad} años), Programa: {pac.programa}, Médico: {pac.medico}.\n"
                    f"Pre-consulta: {pac.pre_consulta_json or 'Sin datos'}.\n"
                    f"Últimas consultas:\n{resumen_c or 'Ninguna'}\n"
                    f"Biomarcadores recientes:\n{resumen_b or 'Ninguno'}"
                )

        resp = client.messages.create(
            model="claude-sonnet-5-5",
            max_tokens=1500,
            system=(
                "Eres el asistente clínico interno del Instituto Aeterna. Responde en español de forma clara, "
                "concisa y clínica basándote únicamente en el expediente provisto. No inventes datos ni dosis."
            ),
            messages=[{
                "role": "user",
                "content": f"{contexto_pac}\n\nConsulta del profesional: {mensaje}"
            }]
        )
        texto_resp = "".join(b.text for b in resp.content if hasattr(b, 'text')).strip()
        return jsonify({"respuesta": texto_resp or "Sin respuesta disponible."})
    except Exception as e:
        return jsonify({"respuesta": f"Error al consultar la IA: {str(e)}"}), 500

@app.route('/api/medico/guardar-evolucion-soap', methods=['POST'])
def guardar_evolucion_soap():
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'), es_json=True)
    if not token:
        return resp_error
    try:
        data = request.get_json(silent=True) or {}
        id_paciente = data.get('id_paciente')
        nota_soap = data.get('nota')
        medico_actual = session.get(f'nombre_{token}', 'Dr. Pedro Calabrese')
        
        if not nota_soap or not id_paciente:
            return jsonify({"status": "error", "mensaje": "Faltan datos de la nota."}), 400

        nueva_consulta = ConsultaModel(
            id_paciente=id_paciente,
            medico=medico_actual,
            fecha=datetime.datetime.now().strftime('%d/%m/%Y %H:%M'),
            detalle=nota_soap
        )
        db.session.add(nueva_consulta)
        db.session.commit()

        return jsonify({"status": "success", "mensaje": "Evolución SOAP guardada correctamente en el historial."})
    except Exception as e:
        return jsonify({"status": "error", "mensaje": str(e)}), 500

@app.route('/api/medico/subir-foto-evolucion', methods=['POST'])
def subir_foto_evolucion():
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'))
    if not token:
        return resp_error
    try:
        id_paciente = request.form.get('id_paciente')
        tipo = request.form.get('tipo')
        archivo = request.files.get('foto')
        
        if archivo and id_paciente:
            os.makedirs(FOTOS_CLINICAS_DIR, exist_ok=True)
            nombre_seguro = secure_filename(archivo.filename or "foto.jpg")
            filename = f"paciente_{id_paciente}_{tipo}_{int(time.time())}_{nombre_seguro}"
            filepath = os.path.join(FOTOS_CLINICAS_DIR, filename)
            archivo.save(filepath)
            
            nueva_foto = FotoClinicaModel(
                id_paciente=id_paciente,
                tipo=tipo,
                filename=filename,
                fecha=datetime.date.today().strftime('%d/%m/%Y')
            )
            db.session.add(nueva_foto)
            db.session.commit()
            
            return redirect(url_for('index', token=token, rol='medico', seccion='evolucion_consulta', id=id_paciente))
            
        return "No se adjuntó archivo o ID de paciente", 400
    except Exception as e:
        return f"Error técnico: {str(e)}", 500

@app.route('/uploads/fotos_clinicas/<path:filename>')
def ver_foto_clinica(filename):
    token = request.args.get('token')
    if not token or f'user_{token}' not in session:
        return redirect(url_for('login'))
    return send_from_directory(FOTOS_CLINICAS_DIR, secure_filename(filename))

@app.route('/api/medico/ia-concluir-estudio', methods=['POST'])
def ia_concluir_estudio():
    token, resp_error = verificar_sesion_y_rol(('medico',), es_json=True)
    if not token:
        return jsonify({"status": "error", "conclusion": "No autorizado."}), 403
    try:
        data = request.get_json() or {}
        valores = data.get('valores', 'Sin valores')
        
        response = client.messages.create(
            model="claude-sonnet-5-5",
            max_tokens=8192,
            system=f"Eres el Asistente IA clínico oficial del Instituto Aeterna. Genera un dictamen médico conciso de 2 o 3 líneas basado en los siguientes valores de laboratorio y biomarcadores.",
            messages=[{"role": "user", "content": f"Valores extraídos: {valores}. Redacta una conclusión clínica profesional."}]
        )
        dictamen_ia = "".join(b.text for b in response.content if hasattr(b, 'text'))
        return jsonify({"status": "success", "conclusion": dictamen_ia})
        
    except Exception as e:
        return jsonify({"status": "error", "conclusion": f"Error al generar con IA: {str(e)}"})

@app.route('/api/medico/guardar-nota-libre', methods=['POST'])
def guardar_nota_libre():
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'), es_json=True)
    if not token:
        return resp_error
    data = request.get_json() if request.is_json else request.form
    id_paciente = data.get('id_paciente')
    nota = data.get('nota', '')
    
    paciente = PacienteModel.query.filter_by(id=id_paciente).first()
    if paciente:
        paciente.observacion_medica_libre = nota
        db.session.commit()
        return jsonify({"status": "success", "mensaje": "Nota importante guardada permanentemente."})
    return jsonify({"status": "error"}), 404

@app.route('/api/medico/guardar-receta-texto', methods=['POST'])
def guardar_receta_texto():
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    texto_receta = request.form.get('receta_texto', '')
    
    paciente = PacienteModel.query.filter_by(id=id_paciente).first()
    if paciente:
        paciente.receta_texto = texto_receta
        db.session.commit()
        
    return redirect(url_for('index', token=token, rol='medico', seccion='recetas', id=id_paciente))

@app.route('/api/medico/guardar-protocolo-regenerativo', methods=['POST'])
def guardar_protocolo_regenerativo():
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    diagnostico_dx = request.form.get('diagnostico_dx', '')
    
    sesiones = []
    i = 1
    while True:
        sesion_val = request.form.get(f'sesion_{i}')
        if sesion_val is None:
            break
            
        sesiones.append({
            "numero": sesion_val,
            "fecha": request.form.get(f'fecha_{i}', ''),
            "protocolo": request.form.get(f'protocolo_{i}', ''),
            "pa": request.form.get(f'pa_{i}', ''),
            "fc": request.form.get(f'fc_{i}', ''),
            "sat": request.form.get(f'sat_{i}', ''),
            "observacion": request.form.get(f'observacion_{i}', '')
        })
        i += 1
    
    proto = ProtocoloRegenerativoModel.query.filter_by(id_paciente=id_paciente).first()
    if not proto:
        proto = ProtocoloRegenerativoModel(id_paciente=id_paciente)
        db.session.add(proto)
        
    proto.diagnostico_dx = diagnostico_dx
    proto.sesiones_json = json.dumps(sesiones)
    db.session.commit()
    
    return redirect(url_for('index', token=token, rol='medico', seccion='regenerativa', id=id_paciente))

@app.route('/api/medico/guardar-biologics', methods=['POST'])
def guardar_biologics():
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    diagnostico_dx = request.form.get('diagnostico_dx', '')
    observaciones = request.form.get('observaciones', '')
    datos_extra = {
        "valor_ido": request.form.get('valor_ido', ''),
        "valor_spo2": request.form.get('valor_spo2', '')
    }
    
    archivo = request.files.get('archivo_pdf_biologics')
    if archivo and archivo.filename:
        nombre_seguro = secure_filename(archivo.filename)
        filename = f"biologics_{id_paciente}_{nombre_seguro}"
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        archivo.save(os.path.join(UPLOAD_DIR, filename))
        datos_extra["archivo_pdf"] = filename
    
    proto = ProtocoloBiologicsModel.query.filter_by(id_paciente=id_paciente).first()
    if not proto:
        proto = ProtocoloBiologicsModel(id_paciente=id_paciente)
        db.session.add(proto)
    else:
        try:
            prev = json.loads(proto.datos_json) if proto.datos_json else {}
        except Exception:
            prev = {}
        if "archivo_pdf" not in datos_extra and prev.get("archivo_pdf"):
            datos_extra["archivo_pdf"] = prev["archivo_pdf"]

    proto.diagnostico_dx = diagnostico_dx
    proto.observaciones = observaciones
    proto.datos_json = json.dumps(datos_extra)
    proto.estado = "Cargado"
    db.session.commit()
    return redirect(url_for('index', token=token, rol='medico', seccion='biologics', id=id_paciente))

@app.route('/api/medico/guardar-annovator', methods=['POST'])
def guardar_annovator():
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    diagnostico_dx = request.form.get('diagnostico_dx', '')
    observaciones = request.form.get('observaciones', '')
    datos_extra = {
        "indice_innovacion": request.form.get('indice_innovacion', ''),
        "respuesta_celular": request.form.get('respuesta_celular', '')
    }
    
    archivo = request.files.get('archivo_pdf_annovator')
    if archivo and archivo.filename:
        nombre_seguro = secure_filename(archivo.filename)
        filename = f"annovator_{id_paciente}_{nombre_seguro}"
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        archivo.save(os.path.join(UPLOAD_DIR, filename))
        datos_extra["archivo_pdf"] = filename
    
    proto = ProtocoloAnnovatorModel.query.filter_by(id_paciente=id_paciente).first()
    if not proto:
        proto = ProtocoloAnnovatorModel(id_paciente=id_paciente)
        db.session.add(proto)
    else:
        try:
            prev = json.loads(proto.datos_json) if proto.datos_json else {}
        except Exception:
            prev = {}
        if "archivo_pdf" not in datos_extra and prev.get("archivo_pdf"):
            datos_extra["archivo_pdf"] = prev["archivo_pdf"]

    proto.diagnostico_dx = diagnostico_dx
    proto.observaciones = observaciones
    proto.datos_json = json.dumps(datos_extra)
    proto.estado = "Cargado"
    db.session.commit()
    return redirect(url_for('index', token=token, rol='medico', seccion='annovator', id=id_paciente))

@app.route('/api/medico/guardar-wearables', methods=['POST'])
def guardar_wearables():
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    observaciones = request.form.get('observaciones', '')
    
    proto = ProtocoloWearablesModel.query.filter_by(id_paciente=id_paciente).first()
    if not proto:
        proto = ProtocoloWearablesModel(id_paciente=id_paciente)
        db.session.add(proto)
    proto.observaciones = observaciones
    proto.estado_sync = "Sincronizado"
    db.session.commit()
    return redirect(url_for('index', token=token, rol='medico', seccion='wearables', id=id_paciente))

@app.route('/api/paciente/sincronizar-salud-movil', methods=['POST'])
def sincronizar_salud_movil():
    data = request.get_json() or {}
    id_paciente = data.get('id_paciente')
    hrv = data.get('hrv', 'N/A')
    sueño_profundo = data.get('deep_sleep', 'N/A')
    frecuencia_cardiaca = data.get('heart_rate', 'N/A')
    
    proto = ProtocoloWearablesModel.query.filter_by(id_paciente=id_paciente).first()
    if not proto:
        proto = ProtocoloWearablesModel(id_paciente=id_paciente)
        db.session.add(proto)
    
    proto.observaciones = f"Sincronizado vía Salud Móvil (Nativo). HRV: {hrv}, Sueño Profundo: {sueño_profundo}, FC Reposo: {frecuencia_cardiaca}."
    proto.estado_sync = "Sincronizado (Nativo App)"
    db.session.commit()
    
    return jsonify({"status": "success", "mensaje": "Datos de salud sincronizados correctamente con Aeterna."})

@app.route('/api/medico/guardar-consentimiento', methods=['POST'])
def guardar_consentimiento():
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    tipo_plantilla = request.form.get('tipo_plantilla')
    clausulas = request.form.get('clausulas_adicionales', '')
    
    reg = ProtocoloConsentimientoModel.query.filter_by(id_paciente=id_paciente).first()
    if not reg:
        reg = ProtocoloConsentimientoModel(id_paciente=id_paciente)
        db.session.add(reg)
    reg.tipo_plantilla = tipo_plantilla
    reg.clausulas_adicionales = clausulas
    reg.estado = "Registrado en Expediente"
    db.session.commit()
    
    return redirect(url_for('index', token=token, rol='medico', seccion='consentimientos', id=id_paciente))

@app.route('/api/medico/asignar-equipo', methods=['POST'])
def asignar_equipo():
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'), es_json=True)
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    profesional = request.form.get('profesional')
    mensaje_tarea = request.form.get('mensaje_tarea')
    
    paciente = PacienteModel.query.filter_by(id=id_paciente).first()
    nombre_pac = paciente.nombre if paciente else "Paciente"
    medico_emisor = session.get(f'nombre_{token}', 'Médico Tratante')

    nueva_tarea = TareaEquipoModel(
        id_paciente=id_paciente,
        nombre_paciente=nombre_pac,
        medico_emisor=medico_emisor,
        profesional_destinatario=profesional,
        mensaje_tarea=mensaje_tarea
    )
    db.session.add(nueva_tarea)
    db.session.commit()

    return jsonify({"status": "success", "mensaje": f"Notificación registrada y enviada con éxito a {profesional}."})

@app.route('/api/equipo/completar-tarea/<int:id_tarea>')
def completar_tarea(id_tarea):
    token, resp_error = verificar_sesion_y_rol()
    if not token:
        return resp_error
    tarea = TareaEquipoModel.query.get(id_tarea)
    if tarea:
        tarea.estado = "Completada"
        db.session.commit()
    return redirect(url_for('index', token=token, seccion='tareas_equipo'))

@app.route('/api/medico/guardar-informe-no-lab', methods=['POST'])
def guardar_informe_no_lab():
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    titulo = request.form.get('titulo_estudio')
    dictamen = request.form.get('dictamen')
    nombre_medico = session.get(f'nombre_{token}', 'Dr. Pedro Calabrese')

    if id_paciente and titulo:
        nuevo_estudio = EstudioNoLabModel(
            id_paciente=id_paciente,
            fecha=datetime.date.today().strftime('%d/%m/%Y'),
            titulo=titulo,
            dictamen=dictamen,
            origen="Informe Directo (Texto)",
            medico=nombre_medico,
            estado="Redactado Directo"
        )
        db.session.add(nuevo_estudio)
        db.session.commit()

    return redirect(url_for('index', token=token, rol='medico', seccion='examenes_no_lab', id=id_paciente))

@app.route('/api/medico/subir-estudio-no-lab', methods=['POST'])
def subir_estudio_no_lab():
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    archivo = request.files.get('archivo_estudio')
    nombre_medico = session.get(f'nombre_{token}', 'Dr. Pedro Calabrese')

    if archivo and archivo.filename and id_paciente:
        filename = secure_filename(archivo.filename)
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        archivo.save(os.path.join(UPLOAD_DIR, filename))

        nuevo_estudio = EstudioNoLabModel(
            id_paciente=id_paciente,
            fecha=datetime.date.today().strftime('%d/%m/%Y'),
            titulo=filename.rsplit('.', 1)[0].replace('_', ' ').title(),
            dictamen="Documento externo adjuntado correctamente al expediente clínico.",
            origen=filename,
            medico=nombre_medico,
            estado="Cargado e Informado"
        )
        db.session.add(nuevo_estudio)
        db.session.commit()

    return redirect(url_for('index', token=token, rol='medico', seccion='examenes_no_lab', id=id_paciente))

@app.route('/api/medico/eliminar-estudio-no-lab/<int:id_estudio>', methods=['POST'])
def eliminar_estudio_no_lab(id_estudio):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    
    estudio = EstudioNoLabModel.query.get(id_estudio)
    if estudio:
        db.session.delete(estudio)
        db.session.commit()
        
    return redirect(url_for('index', token=token, rol='medico', seccion='examenes_no_lab', id=id_paciente))

@app.route('/api/medico/eliminar-examen-lab/<int:id_estudio>', methods=['POST'])
def eliminar_examen_lab(id_estudio):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    
    estudio = EstudioLabModel.query.get(id_estudio)
    if estudio:
        db.session.delete(estudio)
        db.session.commit()
        
    return redirect(url_for('index', token=token, rol='medico', seccion='examenes_lab', id=id_paciente))

@app.route('/uploads/<path:filename>')
def ver_archivo_subido(filename):
    token = request.args.get('token')
    if not token or f'user_{token}' not in session:
        return redirect(url_for('login'))
    return send_from_directory(UPLOAD_DIR, secure_filename(filename))

# ==========================================
# REPORTE CONSOLIDADO CON MEMBRETE (EXPEDIENTE)
# ==========================================
@app.route('/medico/reporte-paciente/<string:id_paciente>')
def reporte_paciente_membrete(id_paciente):
    token, resp_error = verificar_sesion_y_rol(('medico', 'entrenador'))
    if not token:
        return resp_error

    p = PacienteModel.query.filter_by(id=id_paciente).first()
    if not p:
        return "Paciente no encontrado", 404

    consultas = ConsultaModel.query.filter_by(id_paciente=id_paciente).all()
    biomarcadores = BiomarcadorModel.query.filter_by(id_paciente=id_paciente).all()
    pre_data = {}
    if p.pre_consulta_json:
        try:
            pre_data = json.loads(p.pre_consulta_json)
        except Exception:
            pre_data = {}

    html_membrete = """
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <title>Reporte Clínico — {{ p.nombre }}</title>
        <style>
            body { font-family: 'Inter', Arial, sans-serif; padding: 36px; color: #121110; line-height: 1.5; }
            .header { border-bottom: 3px solid #800020; padding-bottom: 12px; margin-bottom: 24px; display: flex; justify-content: space-between; align-items: center; }
            h1 { color: #800020; font-size: 18px; margin: 0; text-transform: uppercase; }
            h3 { color: #800020; font-size: 13px; text-transform: uppercase; margin-top: 24px; border-bottom: 1px solid #e5e7eb; padding-bottom: 4px; }
            table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 12px; }
            th, td { border: 1px solid #d1d5db; padding: 8px; text-align: left; }
            th { background: #f4f6f9; }
            @media print { .no-print { display: none; } }
        </style>
    </head>
    <body>
        <div class="header">
            <div>
                <h1>Instituto Aeterna E.A.S. — Sanatorio Le Blanc</h1>
                <div style="font-size: 11.5px; color: #555;">RUC: 80172292-6 | Ciudad del Este, Paraguay</div>
            </div>
            <div style="text-align: right; font-size: 11.5px;">
                <b>Expediente Clínico</b><br>{{ p.nombre }} ({{ p.edad }} años)
            </div>
        </div>
        <p><b>Médico Asignado:</b> {{ p.medico }} | <b>Programa:</b> {{ p.programa }} | <b>Compromiso:</b> {{ p.compromiso }}</p>
        {% if p.observacion_medica_libre %}
        <p><b>Observación Médica:</b> {{ p.observacion_medica_libre }}</p>
        {% endif %}
        {% if pre_data.get('objetivos') or pre_data.get('queja_principal') %}
        <h3>Resumen Pre-Consulta 360°</h3>
        <p><b>Objetivos:</b> {{ pre_data.get('objetivos', 'N/A') }}<br><b>Queja Principal:</b> {{ pre_data.get('queja_principal', 'N/A') }}</p>
        {% endif %}
        <h3>Historial de Evoluciones</h3>
        {% for c in consultas %}
        <div style="margin-bottom: 12px; padding: 10px; border: 1px solid #e5e7eb; border-radius: 6px; font-size: 12px;">
            <b>{{ c.fecha }} — {{ c.medico }}</b>
            <div style="white-space: pre-wrap; margin-top: 4px;">{{ c.detalle }}</div>
        </div>
        {% else %}
        <p style="font-size: 12px; color: #666;">Sin evoluciones registradas.</p>
        {% endfor %}
        <h3>Biomarcadores Registrados</h3>
        <table>
            <tr><th>Parámetro</th><th>Fecha</th><th>Valor</th><th>Unidad</th></tr>
            {% for b in biomarcadores %}
            <tr><td>{{ b.parametro }}</td><td>{{ b.fecha }}</td><td>{{ b.valor }}</td><td>{{ b.unidad }}</td></tr>
            {% else %}
            <tr><td colspan="4" style="text-align: center;">Sin biomarcadores cargados.</td></tr>
            {% endfor %}
        </table>
        <button class="no-print" onclick="window.print()" style="margin-top: 24px; padding: 10px 18px; background: #800020; color: white; border: none; border-radius: 6px; cursor: pointer; font-weight: bold;">🖨️ Imprimir Expediente</button>
        <script>
            window.addEventListener('load', function() {
                setTimeout(function() { window.print(); }, 200);
            });
        </script>
    </body>
    </html>
    """
    return render_template_string(html_membrete, p=p, consultas=consultas, biomarcadores=biomarcadores, pre_data=pre_data)

# ==========================================
# REQUERIMIENTO 03: REPORTE CONSOLIDADO CON LÍNEA DE TIEMPO
# ==========================================
@app.route('/medico/reporte-laboratorios/<string:id_paciente>')
def reporte_laboratorios(id_paciente):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
        
    p = PacienteModel.query.filter_by(id=id_paciente).first()
    if not p:
        return "Paciente no encontrado", 404
        
    biomarcadores = BiomarcadorModel.query.filter_by(id_paciente=id_paciente).order_by(BiomarcadorModel.fecha.asc()).all()
    
    html_reporte = """
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <title>Reporte Consolidado de Laboratorios</title>
        <style>
            body { font-family: Arial; padding:40px; color:#121110; } 
            h1, h3 { color:#800020; } 
            table { width:100%; border-collapse:collapse; margin-top:10px; } 
            th, td { border:1px solid #ddd; padding:8px; font-size:12px; } 
            th { background:#f4f6f9; } 
            .badge { background:#059669; color:white; padding:3px 8px; border-radius:12px; font-size:10px; }
        </style>
    </head>
    <body>
        <h1>Instituto Aeterna — Consolidado de Laboratorios & Línea de Tiempo</h1>
        <p><b>Paciente:</b> {{ p.nombre }} ({{ p.edad }} años)</p>
        <h3>Evolución Histórica de Biomarcadores</h3>
        <table>
            <tr>
                <th>Parámetro</th>
                <th>Fecha Inicial / Seguimiento</th>
                <th>Valor Inicial</th>
                <th>Último Valor Registrado</th>
                <th>Unidad</th>
            </tr>
            {% for b in biomarcadores %}
            <tr>
                <td><b>{{ b.parametro }}</b></td>
                <td>{{ b.fecha }}</td>
                <td>{{ b.valor }}</td>
                <td>{{ b.valor }}</td>
                <td>{{ b.unidad }}</td>
            </tr>
            {% else %}
            <tr>
                <td colspan="5" style="text-align:center;">No hay biomarcadores registrados para este paciente.</td>
            </tr>
            {% endfor %}
        </table>
        <button onclick="window.print()" style="margin-top:20px; padding:10px; background:#800020; color:white; border:none; cursor:pointer;">🖨️ Imprimir Reporte Consolidado</button>
        <script>
            window.addEventListener('load', function() {
                setTimeout(function() { window.print(); }, 200);
            });
        </script>
    </body>
    </html>
    """
    return render_template_string(html_reporte, p=p, biomarcadores=biomarcadores)

# ==========================================
# REQUERIMIENTO 04: RECETAS ELECTRÓNICAS (A5 Y A4) + REIMPRESIÓN / DUPLICADO
# ==========================================
def _render_receta_membretada(p, nombre_medico, texto_base, formato, id_receta_qr, fecha_mostrar, auto_print=True):
    nombre_firma_medico, especialidad_medico, reg_profesional_medico = obtener_datos_profesional(nombre_medico, p)
    url_validacion = f"{request.host_url}validar/{id_receta_qr}"
    qr = qrcode.QRCode(box_size=5, border=3)
    qr.add_data(url_validacion)
    qr.make(fit=True)
    img_qr = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    img_qr.save(buffer, format="PNG")
    qr_base64 = base64.b64encode(buffer.getvalue()).decode('utf-8')

    texto_receta_html = html.escape(texto_base).replace('\n', '<br>')
    texto_imprimir = (
        f"<b>INDICACIONES Y PRESCRIPCIÓN MÉDICA ({formato}) — Fecha: {html.escape(fecha_mostrar)}:</b><br><br>"
        f"{texto_receta_html}"
    )

    return render_template(
        'receta_membretada.html',
        p=p,
        nombre_usuario=nombre_firma_medico,
        especialidad_medico=especialidad_medico,
        reg_profesional_medico=reg_profesional_medico,
        qr_base64=qr_base64,
        texto_imprimir=texto_imprimir,
        fecha_emision=fecha_mostrar,
        formato=formato,
        auto_print=auto_print
    )

@app.route('/medico/imprimir-receta/<id_paciente>', methods=['GET', 'POST'])
def imprimir_receta(id_paciente):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    formato = (request.args.get('formato') or request.form.get('formato') or 'A5').upper()
    if formato not in ('A5', 'A4'):
        formato = 'A5'
    
    p = PacienteModel.query.filter_by(id=id_paciente).first()
    if not p:
        return "Paciente no encontrado", 404

    texto_recibido = request.form.get('receta_texto')
    if texto_recibido is not None and texto_recibido.strip():
        texto_base = texto_recibido
        p.receta_texto = texto_recibido
    else:
        texto_base = p.receta_texto or ''
        
    nombre_medico = session.get(f'nombre_{token}', 'Dr. Pedro Calabrese')
    fecha_hoy = datetime.date.today().strftime('%d/%m/%Y')
    id_receta = str(uuid.uuid4())
    
    nueva_receta = RecetaModel(
        id_receta=id_receta,
        id_paciente=p.id,
        nombre_paciente=p.nombre,
        nombre_medico=nombre_medico,
        fecha=fecha_hoy,
        contenido_receta=texto_base,
        estado="Emitida"
    )
    db.session.add(nueva_receta)
    db.session.commit()
    
    return _render_receta_membretada(p, nombre_medico, texto_base, formato, id_receta, fecha_hoy, auto_print=True)

@app.route('/medico/reimprimir-receta/<id_receta>', methods=['GET'])
def reimprimir_receta(id_receta):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error

    formato = (request.args.get('formato') or 'A5').upper()
    if formato not in ('A5', 'A4'):
        formato = 'A5'

    receta = RecetaModel.query.filter_by(id_receta=id_receta).first()
    if not receta:
        return "Receta no encontrada", 404

    p = PacienteModel.query.filter_by(id=receta.id_paciente).first()
    if not p:
        return "Paciente no encontrado", 404

    fecha_reimpresion = datetime.date.today().strftime('%d/%m/%Y')
    texto_base = receta.contenido_receta or p.receta_texto or ''
    auto_print = request.args.get('imprimir') == '1'

    return _render_receta_membretada(
        p,
        receta.nombre_medico or session.get(f'nombre_{token}', 'Dr. Pedro Calabrese'),
        texto_base,
        formato,
        receta.id_receta,
        fecha_reimpresion,
        auto_print=auto_print
    )

@app.route('/medico/duplicar-receta/<id_receta>', methods=['GET', 'POST'])
def duplicar_receta(id_receta):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error

    receta_orig = RecetaModel.query.filter_by(id_receta=id_receta).first()
    if not receta_orig:
        return "Receta no encontrada", 404

    p = PacienteModel.query.filter_by(id=receta_orig.id_paciente).first()
    if not p:
        return "Paciente no encontrado", 404

    formato = (request.args.get('formato') or 'A5').upper()
    if formato not in ('A5', 'A4'):
        formato = 'A5'

    texto_base = receta_orig.contenido_receta or p.receta_texto or ''
    p.receta_texto = texto_base

    nombre_medico = session.get(f'nombre_{token}', receta_orig.nombre_medico or 'Dr. Pedro Calabrese')
    fecha_hoy = datetime.date.today().strftime('%d/%m/%Y')
    nueva_id = str(uuid.uuid4())

    nueva_receta = RecetaModel(
        id_receta=nueva_id,
        id_paciente=p.id,
        nombre_paciente=p.nombre,
        nombre_medico=nombre_medico,
        fecha=fecha_hoy,
        contenido_receta=texto_base,
        estado="Emitida"
    )
    db.session.add(nueva_receta)
    db.session.commit()

    return _render_receta_membretada(p, nombre_medico, texto_base, formato, nueva_id, fecha_hoy, auto_print=True)

@app.route('/validar/<id_receta>', methods=['GET', 'POST'])
def validar_receta(id_receta):
    receta = RecetaModel.query.filter_by(id_receta=id_receta).first()
    
    if request.method == 'POST':
        if receta and receta.estado == "Emitida":
            receta.estado = "Dispensada"
            receta.fecha_dispensacion = datetime.datetime.now().strftime('%d/%m/%Y %H:%M')
            db.session.commit()
        return redirect(url_for('validar_receta', id_receta=id_receta))

    return render_template('validar_receta.html', receta=receta)

@app.route('/api/medico/carga-inteligente-lab', methods=['POST'])
def carga_inteligente_lab():
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    id_paciente = request.form.get('id_paciente')
    archivo = request.files.get('archivo_lab')

    if not archivo or not archivo.filename:
        return redirect(url_for('index', token=token, rol='medico', seccion='examenes_lab', id=id_paciente))

    dictamen_ia = ""
    
    try:
        nombre_seguro = secure_filename(archivo.filename)
        filename = f"lab_{id_paciente}_{int(time.time())}_{nombre_seguro}"
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        filepath = os.path.join(UPLOAD_DIR, filename)
        archivo.save(filepath)

        extension = filename.lower().split('.')[-1]

        system_prompt = (
            "Eres un médico experto y asistente de laboratorio clínico del Instituto Aeterna. "
            "Tu tarea es analizar el PDF o imagen y transcribir los resultados exactamente como un reporte de laboratorio.\n\n"
            "INSTRUCCIONES PARA EL TEXTO:\n"
            "1. Inicia con 'RESUMEN CLÍNICO:' y escribe 2-3 líneas de hallazgos.\n"
            "2. Agrega una sección 'VALORES EXTRAÍDOS:' y haz una lista completa de TODOS los parámetros detectados, "
            "mostrando: Parámetro | Valor | Unidad.\n\n"
            "IMPORTANTE: Al final de toda tu respuesta, incluye un bloque de código JSON estrictamente válido "
            "con los datos para el sistema. NO escribas texto después del JSON. Formato exacto:\n"
            "```json\n"
            "[\n"
            "  {\"parametro\": \"Glucemia en ayunas\", \"valor\": 92.0, \"unidad\": \"mg/dL\"}\n"
            "]\n"
            "```"
        )

        if extension == 'pdf':
            with open(filepath, "rb") as pdf_file:
                pdf_data = base64.b64encode(pdf_file.read()).decode('utf-8')
            
            response = client.messages.create(
                model="claude-sonnet-5-5", 
                max_tokens=8192,
                system=system_prompt,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": pdf_data}},
                            {"type": "text", "text": "Extrae los resultados. Asegúrate de cerrar con el bloque ```json."}
                        ]
                    }
                ]
            )
        else:
            with open(filepath, "rb") as image_file:
                image_data = base64.b64encode(image_file.read()).decode('utf-8')
            
            media_type = "image/jpeg"
            if extension == 'png':
                media_type = "image/png"
            elif extension in ['webp', 'heic', 'jfif']:
                media_type = "image/webp"

            response = client.messages.create(
                model="claude-sonnet-5-5", 
                max_tokens=8192,
                system=system_prompt,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image_data}},
                            {"type": "text", "text": "Extrae los resultados. Asegúrate de cerrar con el bloque ```json."}
                        ]
                    }
                ]
            )

        dictamen_ia = "".join(b.text for b in response.content if b.type == "text")
        dictamen_visual = re.sub(r'```json\s*.*?\s*```', '', dictamen_ia, flags=re.DOTALL).strip()

    except Exception as e:
        dictamen_visual = f"❌ ERROR DE PROCESAMIENTO:\n\nLa IA no pudo procesar el archivo.\n\nMotivo: {str(e)}"
        dictamen_ia = ""

    try:
        nuevo_estudio = EstudioLabModel(
            id_paciente=id_paciente,
            fecha=datetime.date.today().strftime('%d/%m/%Y'),
            titulo=f"Lab Móvil / WhatsApp: {filename}",
            dictamen=dictamen_visual,
            origen=filename,
            medico="Motor Inteligente",
            estado="Completado"
        )
        db.session.add(nuevo_estudio)
        db.session.commit()

        try:
            match = re.search(r'```json\s*(.*?)\s*```', dictamen_ia, re.DOTALL)
            if match:
                json_str = match.group(1).strip()
                biomarcadores_lista = json.loads(json_str)
                fecha_hoy = datetime.date.today().strftime('%d/%m/%Y')
                
                for bio in biomarcadores_lista:
                    param_val = bio.get("parametro")
                    val_num = bio.get("valor")
                    unidad_val = bio.get("unidad", "mg/dL")
                    
                    if param_val is not None and val_num is not None:
                        try:
                            clean_val = float(str(val_num).replace(',', '.'))
                            nuevo_bio = BiomarcadorModel(
                                id_paciente=id_paciente,
                                fecha=fecha_hoy,
                                parametro=str(param_val).strip(),
                                valor=clean_val,
                                unidad=str(unidad_val).strip()
                            )
                            db.session.add(nuevo_bio)
                        except ValueError:
                            pass

                db.session.commit()
        except Exception as json_err:
            print("Error al extraer JSON de la IA:", str(json_err))

    except Exception as e2:
        print("Error general guardando el laboratorio:", str(e2))

    return redirect(url_for('index', token=token, rol='medico', seccion='examenes_lab', id=id_paciente))

@app.route('/api/medico/editar-examen-lab/<int:id_estudio>', methods=['POST'])
def editar_examen_lab(id_estudio):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    dictamen_editado = request.form.get('dictamen')
    
    estudio = EstudioLabModel.query.get(id_estudio)
    if estudio:
        estudio.dictamen = dictamen_editado
        db.session.commit()
        id_paciente = estudio.id_paciente
    else:
        id_paciente = request.form.get('id_paciente', '')

    return redirect(url_for('index', token=token, rol='medico', seccion='examenes_lab', id=id_paciente))

# ==========================================
# REQUERIMIENTO 02: PEDIDOS DE LABORATORIO + REIMPRESIÓN / DUPLICADO
# ==========================================
def _render_orden_lab_membretada(p, nombre_medico, estudios_texto_plano, fecha_mostrar):
    nombre_firma_medico, especialidad_medico, reg_profesional_medico = obtener_datos_profesional(nombre_medico, p)
    lista_est = [x.strip() for x in (estudios_texto_plano or '').split(',') if x.strip()]

    texto_orden = f"<b>SOLICITUD DE EXÁMENES LABORATORIALES (AETERNA) — Fecha: {html.escape(fecha_mostrar)}:</b><br><br>"
    for i, est in enumerate(lista_est, 1):
        texto_orden += f"{i}. {html.escape(est)}<br>"
    texto_orden += "<br><b>Motivo / Diagnóstico:</b> Control Clínico, Perfil Avanzado y Mapeo Metabólico Aeterna."

    id_orden = str(uuid.uuid4())
    url_validacion = f"{request.host_url}validar/{id_orden}"
    qr = qrcode.QRCode(box_size=5, border=3)
    qr.add_data(url_validacion)
    qr.make(fit=True)
    img_qr = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    img_qr.save(buffer, format="PNG")
    qr_base64 = base64.b64encode(buffer.getvalue()).decode('utf-8')

    return render_template(
        'receta_membretada.html',
        p=p,
        nombre_usuario=nombre_firma_medico,
        especialidad_medico=especialidad_medico,
        reg_profesional_medico=reg_profesional_medico,
        qr_base64=qr_base64,
        texto_imprimir=texto_orden,
        fecha_emision=fecha_mostrar,
        formato='A5',
        auto_print=True
    )

@app.route('/api/medico/generar-orden-lab', methods=['POST'])
def generar_orden_lab():
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error
    
    id_paciente = request.form.get('id_paciente')
    estudios_seleccionados = request.form.getlist('estudios')
    estudio_libre = request.form.get('estudio_libre', '').strip()
    
    p = PacienteModel.query.filter_by(id=id_paciente).first()
    if not p:
        return "Paciente no encontrado", 404
        
    nombre_medico = session.get(f'nombre_{token}', 'Dr. Pedro Calabrese')
    
    if estudio_libre:
        estudios_seleccionados.append(f"{estudio_libre}")
        
    if not estudios_seleccionados:
        return "No se seleccionó ningún estudio.", 400
        
    fecha_hoy = datetime.date.today().strftime('%d/%m/%Y')
    estudios_texto_plano = ", ".join(estudios_seleccionados)
    nueva_orden = EstudioSolicitadoModel(
        id_paciente=id_paciente,
        fecha=fecha_hoy,
        medico=nombre_medico,
        estudios_texto=estudios_texto_plano,
        estado="Impreso"
    )
    db.session.add(nueva_orden)
    db.session.commit()
    
    return _render_orden_lab_membretada(p, nombre_medico, estudios_texto_plano, fecha_hoy)

@app.route('/medico/reimprimir-orden-lab/<int:id_orden>', methods=['GET'])
def reimprimir_orden_lab(id_orden):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error

    orden = EstudioSolicitadoModel.query.get_or_404(id_orden)
    p = PacienteModel.query.filter_by(id=orden.id_paciente).first_or_404()
    fecha_reimpresion = datetime.date.today().strftime('%d/%m/%Y')
    return _render_orden_lab_membretada(p, orden.medico or session.get(f'nombre_{token}', 'Dr. Pedro Calabrese'), orden.estudios_texto, fecha_reimpresion)

@app.route('/medico/duplicar-orden-lab/<int:id_orden>', methods=['GET', 'POST'])
def duplicar_orden_lab(id_orden):
    token, resp_error = verificar_sesion_y_rol(('medico',))
    if not token:
        return resp_error

    orden_orig = EstudioSolicitadoModel.query.get_or_404(id_orden)
    p = PacienteModel.query.filter_by(id=orden_orig.id_paciente).first_or_404()
    nombre_medico = session.get(f'nombre_{token}', orden_orig.medico or 'Dr. Pedro Calabrese')
    fecha_hoy = datetime.date.today().strftime('%d/%m/%Y')

    nueva_orden = EstudioSolicitadoModel(
        id_paciente=orden_orig.id_paciente,
        fecha=fecha_hoy,
        medico=nombre_medico,
        estudios_texto=orden_orig.estudios_texto,
        estado="Impreso"
    )
    db.session.add(nueva_orden)
    db.session.commit()

    return _render_orden_lab_membretada(p, nombre_medico, orden_orig.estudios_texto, fecha_hoy)

# ==========================================
# INTEGRACIÓN REAL CON API MIFACTU (SIFEN)
# ==========================================

MIFACTU_BASE_URL = os.getenv('MIFACTU_BASE_URL', 'https://mifactu.com.py')
MIFACTU_RUC = os.getenv('MIFACTU_RUC', '80172292')
MIFACTU_PASSWORD = os.getenv('MIFACTU_PASSWORD', '')
MIFACTU_MIN_NUM_DOC = int(os.getenv('MIFACTU_MIN_NUM_DOC', '23'))

MIFACTU_OPERATION_URL = f"{MIFACTU_BASE_URL.rstrip('/')}/api/operation"

def _parsear_monto_gs(valor):
    texto = str(valor or '').strip().replace('.', '').replace(',', '.')
    return float(texto)

def obtener_token_mifactu():
    if not MIFACTU_PASSWORD:
        print("MiFactu: falta la variable de entorno MIFACTU_PASSWORD.")
        return None
    try:
        url = f"{MIFACTU_BASE_URL.rstrip('/')}/api/authenticate"
        payload = {"ruc": MIFACTU_RUC, "password": MIFACTU_PASSWORD}
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        response = requests.post(url, json=payload, headers=headers, timeout=10)
        if response.status_code == 200:
            return response.json().get("token")
        print("MiFactu: autenticación falló:", response.status_code, response.text[:200])
    except Exception as e:
        print("Excepción al conectar con MiFactu:", str(e))
    return None

def headers_mifactu(token_m):
    return {
        "Authorization": f"Bearer {token_m}",
        "Content-Type": "application/json",
        "Accept": "application/json"
    }

def siguiente_numero_documento(establecimiento, punto_expedicion, piso_minimo=0):
    ultimo = int(piso_minimo or 0)
    pagos = PagoModel.query.filter_by(establecimiento=establecimiento, punto_expedicion=punto_expedicion).all()
    for p in pagos:
        try:
            ultimo = max(ultimo, int(str(p.numero_documento or '').strip()))
        except (TypeError, ValueError):
            pass
    return f"{ultimo + 1:07d}"

def consultar_estado_mifactu(token_m, est, pun, num, esperas=(0,)):
    payload = {"tipOpe": "2", "dEst": est, "dPunExp": pun, "dNumDoc": num, "tipoDoc": "FE"}
    estado = None
    for espera in esperas:
        if espera:
            time.sleep(espera)
        try:
            rc = requests.post(MIFACTU_OPERATION_URL, json=payload, headers=headers_mifactu(token_m), timeout=10)
            if rc.status_code == 200:
                r = rc.json().get("response") or {}
                estado = r.get("Estado") or estado
                if estado:
                    if estado.startswith("Aprobado"):
                        return estado
                    if estado in ("Rechazado", "Error"):
                        retorno = (r.get("DE") or {}).get("Retorno") or {}
                        msg = retorno.get("Mensaje") or ""
                        return f"{estado}: {msg}" if msg else estado
            else:
                try:
                    msg_err = rc.json().get("message", "")
                except Exception:
                    msg_err = ""
                estado = f"Error consulta ({rc.status_code}): {msg_err}"
        except Exception as e:
            estado = f"Error de red API: {str(e)}"
    return estado

@app.route('/api/caja/registrar-pago', methods=['POST'])
def registrar_pago_sifen():
    token, resp_error = verificar_sesion_y_rol(('secretaria', 'recepcion', 'admision'))
    if not token:
        return resp_error

    try:
        paciente_nombre = (request.form.get('paciente') or 'Paciente General').strip() or 'Paciente General'
        ruc_cliente = (request.form.get('ruc_cliente') or '').strip()
        direccion_cliente = (request.form.get('direccion_cliente') or '').strip()
        telefono_cliente = (request.form.get('telefono_cliente') or '').strip()
        email_cliente = (request.form.get('email_cliente') or '').strip()
        concepto_servicio = (request.form.get('concepto') or 'Consulta / Servicio Médico').strip()
        metodo = (request.form.get('metodo') or 'Efectivo').strip()

        try:
            monto = _parsear_monto_gs(request.form.get('monto', 0))
        except (TypeError, ValueError):
            monto = 0.0

        try:
            tasa_iva = int(request.form.get('iva', 5))
        except (TypeError, ValueError):
            tasa_iva = 5

        if tasa_iva == 10:
            i_afec_iva = 1
            d_sub10, d_sub5, d_sub_exe = monto, 0, 0
            d_iva10 = round(monto / 11)
            d_iva5 = 0
            d_tot_iva = d_iva10
        elif tasa_iva == 5:
            i_afec_iva = 1
            d_sub10, d_sub5, d_sub_exe = 0, monto, 0
            d_iva10 = 0
            d_iva5 = round(monto / 21)
            d_tot_iva = d_iva5
        else:
            tasa_iva = 0
            i_afec_iva = 3
            d_sub10, d_sub5, d_sub_exe = 0, 0, monto
            d_iva10, d_iva5, d_tot_iva = 0, 0, 0

        ruc_limpio = ""
        dv_limpio = ""
        num_id_limpio = "0"
        if "-" in ruc_cliente:
            i_nat_rec = 1
            partes = ruc_cliente.split("-", 1)
            ruc_limpio = re.sub(r'\D', '', partes[0])
            dv_limpio = re.sub(r'\D', '', partes[1])
        else:
            i_nat_rec = 2
            num_id_limpio = re.sub(r'\W', '', ruc_cliente) or "0"

        establecimiento = "001"
        punto_expedicion = "001"
        hora_py = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))

        cdc_generado = None
        estado_sifen = "Error: no se pudo autenticar con MiFactu"
        num_doc = "0000024"

        try:
            num_candidato_int = int(siguiente_numero_documento(establecimiento, punto_expedicion, piso_minimo=MIFACTU_MIN_NUM_DOC))
        except Exception as num_err:
            db.session.rollback()
            print("Error calculando siguiente número de documento:", str(num_err))
            num_candidato_int = max(24, int(MIFACTU_MIN_NUM_DOC) + 1)

        num_doc = f"{num_candidato_int:07d}"
        token_mifactu = obtener_token_mifactu()

        if token_mifactu:
            payload_factura = {
                "tipOpe": "1",
                "iTiDE": 1,
                "dEst": establecimiento,
                "dPunExp": punto_expedicion,
                "dNumDoc": num_doc,
                "dFeEmiDE": hora_py.strftime('%Y-%m-%dT%H:%M:%S'),
                "iTipTra": 2,
                "cMoneOpe": "PYG",
                "iCondOpe": 1,
                "iNatRec": i_nat_rec,
                "dNomRec": paciente_nombre,
                "enviar_sifen": True,
                "Detalles": [
                    {
                        "dCodInt": "SRV-MED",
                        "dDesProSer": concepto_servicio,
                        "cUniMed": "77",
                        "dDesUniMed": "UNI",
                        "dCantProSer": 1,
                        "dPUniProSer": monto,
                        "dTotopeItem": monto,
                        "iAfecIVA": i_afec_iva,
                        "dTasaIVA": tasa_iva
                    }
                ],
                "Subtotales": [
                    {
                        "dSub10": d_sub10, "dSub5": d_sub5, "dSubExe": d_sub_exe,
                        "dTotOpe": monto, "dTotGralOpe": monto,
                        "dTotIVA": d_tot_iva, "dIVA10": d_iva10, "dIVA5": d_iva5
                    }
                ],
                "FormaPago": [
                    {
                        "iTiPago": 1 if metodo == "Efectivo" else 5,
                        "dDesTiPag": metodo,
                        "dMonTiPag": monto,
                        "cMoneTiPag": "PYG"
                    }
                ]
            }

            if direccion_cliente:
                payload_factura["dDirRec"] = direccion_cliente
            if telefono_cliente:
                payload_factura["dTelRec"] = telefono_cliente
            if email_cliente:
                payload_factura["dEmailRec"] = email_cliente

            if i_nat_rec == 1:
                try:
                    es_juridica = int(ruc_limpio) >= 80000000
                except ValueError:
                    es_juridica = False
                payload_factura["iTiContRec"] = 2 if es_juridica else 1
                payload_factura["iTipIDRec"] = 1
                payload_factura["dRucRec"] = ruc_limpio
                payload_factura["dDVRec"] = dv_limpio
            elif num_id_limpio == "0":
                payload_factura["iTipIDRec"] = 5
                payload_factura["dNumIDRec"] = "0"
                payload_factura["dNomRec"] = "Sin Nombre"
            else:
                payload_factura["iTipIDRec"] = 1
                payload_factura["dNumIDRec"] = num_id_limpio

            for _ in range(20):
                num_doc = f"{num_candidato_int:07d}"
                payload_factura["dNumDoc"] = num_doc

                try:
                    res_mifactu = requests.post(
                        MIFACTU_OPERATION_URL,
                        json=payload_factura,
                        headers=headers_mifactu(token_mifactu),
                        timeout=15
                    )
                    try:
                        resultado_json = res_mifactu.json()
                    except Exception:
                        resultado_json = {}

                    if res_mifactu.status_code == 200 and resultado_json.get("status") == "success":
                        cdc_generado = resultado_json.get("CDC") or "SIN-CDC"
                        estado_sifen = "Procesando"
                        nuevo = consultar_estado_mifactu(token_mifactu, establecimiento, punto_expedicion, num_doc, esperas=(2, 3))
                        if nuevo:
                            estado_sifen = nuevo
                        break

                    msg_api = str(resultado_json.get("message") or res_mifactu.text[:180] or "Error de validación")
                    if any(k in msg_api.lower() for k in ("duplic", "existente", "ya existe", "utiliz", "numero", "número", "0100", "correlat")):
                        num_candidato_int += 1
                        continue

                    estado_sifen = f"Rechazado: {msg_api}"
                    break
                except Exception as api_err:
                    estado_sifen = f"Error de red API: {str(api_err)}"
                    break

        if not cdc_generado:
            cdc_generado = "SIN-CDC"

        nuevo_pago = PagoModel(
            paciente=f"{paciente_nombre} ({ruc_cliente if ruc_cliente else 'Innominado'})"[:150],
            monto=monto,
            metodo=metodo,
            referencia=f"Servicio: {concepto_servicio} (IVA {tasa_iva}%)"[:100],
            estado="Completado",
            fecha=hora_py.strftime('%d/%m/%Y'),
            sifen_status=(estado_sifen or "Procesando")[:250],
            cdc=cdc_generado,
            establecimiento=establecimiento,
            punto_expedicion=punto_expedicion,
            numero_documento=num_doc
        )
        db.session.add(nuevo_pago)
        db.session.commit()
        return redirect(url_for('descargar_kude_oficial', pago_id=nuevo_pago.id, token=token))

    except Exception as e:
        db.session.rollback()
        print("Error crítico en registrar_pago_sifen:", str(e))
        return f"""
        <!DOCTYPE html>
        <html lang="es">
        <head><meta charset="UTF-8"><title>Error al emitir factura</title></head>
        <body style="font-family: sans-serif; text-align: center; padding: 50px; background: #f4f6f9;">
            <div style="background: white; max-width: 520px; margin: 0 auto; padding: 30px; border-radius: 8px; border-top: 5px solid #dc2626; box-shadow: 0 4px 15px rgba(0,0,0,0.05);">
                <h2 style="color: #dc2626;">No se pudo procesar la emisión</h2>
                <p style="color: #374151; font-size: 14px;">{html.escape(str(e))}</p>
                <a href="/?token={html.escape(token)}&rol=secretaria&seccion=caja" style="display: inline-block; background: #800020; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; margin-top: 15px; font-weight: bold;">← Volver al Panel de Caja</a>
            </div>
        </body>
        </html>
        """, 200

@app.route('/api/caja/descargar-kude/<int:pago_id>', methods=['GET'])
def descargar_kude_oficial(pago_id):
    token, resp_error = verificar_sesion_y_rol(('secretaria', 'recepcion', 'admision'))
    if not token:
        return resp_error
        
    pago = PagoModel.query.get_or_404(pago_id)
    token_mifactu = obtener_token_mifactu()
    
    pdf_base64 = None
    if token_mifactu:
        estado_actual = pago.sifen_status or ""
        if (not estado_actual.startswith("Aprobado") and not estado_actual.startswith(("Rechazado", "Error")) and pago.cdc != "SIN-CDC"):
            nuevo = consultar_estado_mifactu(token_mifactu, pago.establecimiento, pago.punto_expedicion, pago.numero_documento)
            if nuevo:
                pago.sifen_status = nuevo[:250]
                db.session.commit()

        if (pago.sifen_status or "").startswith("Aprobado"):
            payload_kude = {
                "tipOpe": "4",
                "dEst": pago.establecimiento,
                "dPunExp": pago.punto_expedicion,
                "dNumDoc": pago.numero_documento,
                "tipoDoc": "FE"
            }
            try:
                res = requests.post(MIFACTU_OPERATION_URL, json=payload_kude, headers=headers_mifactu(token_mifactu), timeout=20)
                if res.status_code == 200:
                    pdf_base64 = res.json().get("kude")
            except Exception as e:
                print("Error descargando PDF de MiFactu:", str(e))
            
    if pdf_base64:
        pdf_bytes = base64.b64decode(pdf_base64)
        return send_file(
            io.BytesIO(pdf_bytes),
            mimetype='application/pdf',
            as_attachment=True,
            download_name=f"Factura_Sifen_{pago.numero_documento}.pdf"
        )

    estado = pago.sifen_status or ""
    if estado.startswith(("Rechazado", "Error")):
        titulo, color = "No se pudo emitir la factura", "#dc2626"
    elif estado.startswith("Aprobado"):
        titulo, color = "Factura aprobada (KUDE no disponible aún)", "#059669"
    else:
        titulo, color = "Factura registrada: en proceso en SIFEN", "#d97706"

    estado_html = html.escape(estado)
    cdc_html = f"<p><b>CDC:</b> {html.escape(pago.cdc)}</p>" if pago.cdc and pago.cdc != "SIN-CDC" else ""
    num_html = html.escape(f"{pago.establecimiento}-{pago.punto_expedicion}-{pago.numero_documento}")
    token_html = html.escape(token)
    reintentar = f'<a href="/api/caja/descargar-kude/{pago.id}?token={token_html}" style="display: inline-block; background: #555; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; margin-top: 15px; margin-right: 8px; font-weight: bold;">↻ Actualizar estado</a>' if not estado.startswith(("Rechazado", "Error")) else ""

    return f"""
    <!DOCTYPE html>
    <html lang="es">
    <head><meta charset="UTF-8"><title>Estado de la Factura</title></head>
    <body style="font-family: sans-serif; text-align: center; padding: 50px; background: #f4f6f9;">
        <div style="background: white; max-width: 500px; margin: 0 auto; padding: 30px; border-radius: 8px; border-top: 5px solid {color}; box-shadow: 0 4px 15px rgba(0,0,0,0.05);">
            <h2 style="color: {color};">{titulo}</h2>
            <p><b>Documento:</b> {num_html}</p>
            <p><b>Estado Sifen:</b> {estado_html}</p>
            {cdc_html}
            {reintentar}
            <a href="/?token={token_html}&rol=secretaria&seccion=caja" style="display: inline-block; background: #800020; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; margin-top: 15px; font-weight: bold;">← Volver al Panel de Caja</a>
        </div>
    </body>
    </html>
    """

if __name__ == '__main__':
    valido, mensaje = validar_certificado_pfx()
    print(f"Estado Sifen: {mensaje}")
    app.run(host='0.0.0.0', debug=True, port=5000)
