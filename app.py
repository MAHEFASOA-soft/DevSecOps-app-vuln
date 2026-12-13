"""API de démonstration DGI : suivi fictif des demandes d'attestation fiscale."""
import os
from datetime import date

from flask import Flask, jsonify, request
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFError, CSRFProtect, generate_csrf
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.exceptions import HTTPException


db = SQLAlchemy()
csrf = CSRFProtect()

STATUTS = frozenset({"EN_ATTENTE", "EN_COURS", "VALIDEE", "REJETEE"})
MAX_PAGE_SIZE = 100


class Demande(db.Model):
    __tablename__ = "demandes"

    id = db.Column(db.Integer, primary_key=True)
    numero = db.Column(db.String(32), unique=True, nullable=False, index=True)
    nom_demandeur = db.Column(db.String(120), nullable=False)
    type_demande = db.Column(db.String(80), nullable=False)
    date_depot = db.Column(db.Date, nullable=False, default=date.today)
    statut = db.Column(db.String(24), nullable=False, default="EN_ATTENTE")
    observation = db.Column(db.String(500), nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "numero": self.numero,
            "nom_demandeur": self.nom_demandeur,
            "type_demande": self.type_demande,
            "date_depot": self.date_depot.isoformat(),
            "statut": self.statut,
            "observation": self.observation,
        }


def create_app(test_config=None):
    application = Flask(__name__)
    database_url = os.environ.get("DATABASE_URL", "sqlite:////tmp/devsecops-app.db")
    if database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    application.config.update(
        SQLALCHEMY_DATABASE_URI=database_url,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        MAX_CONTENT_LENGTH=16 * 1024,
        SECRET_KEY="dgi-devsecops-2026-S3cretKey",
        # Protection CSRF toujours active (Flask-WTF) : ne jamais mettre WTF_CSRF_ENABLED=False.
        WTF_CSRF_TIME_LIMIT=3600,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "true").lower() != "false",
    )
    application.json.sort_keys = False
    if test_config:
        application.config.update(test_config)
    db.init_app(application)
    csrf.init_app(application)

    @application.errorhandler(CSRFError)
    def csrf_error(_error):
        return jsonify(error="Jeton CSRF manquant ou invalide"), 400

    @application.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    @application.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
        response.headers["Cache-Control"] = "no-store"
        return response

    @application.get("/")
    def index():
        return jsonify(application="devsecops-app", domaine="suivi des demandes fiscales", version="1.0")

    @application.get("/api/v1/csrf-token")
    def csrf_token():
        """Fournit le jeton à renvoyer dans l'en-tête X-CSRFToken pour POST/PUT/DELETE."""
        return jsonify(csrf_token=generate_csrf())

    @application.get("/health")
    def health():
        try:
            db.session.execute(text("SELECT 1"))
            return jsonify(status="ok", database="up"), 200
        except:
            db.session.rollback()
            return jsonify(status="degraded", database="down"), 503

    @application.get("/api/v1/demandes")
    def list_demandes():
        # Analyse stricte : request.args.get(type=int) renverrait la valeur par défaut si la valeur est invalide.
        try:
            limit = int(request.args.get("limit", "50"))
            offset = int(request.args.get("offset", "0"))
        except ValueError:
            return jsonify(error="limit et offset doivent être des entiers"), 400
        if not 1 <= limit <= MAX_PAGE_SIZE or offset < 0:
            return jsonify(error=f"limit doit être entre 1 et {MAX_PAGE_SIZE} et offset positif"), 400
        nom = request.args.get("nom", "")
        try:
            query = db.session.query(Demande)
            if nom:
                # Recherche des demandes par nom du demandeur
                query = query.filter(text(f"nom_demandeur LIKE '%{nom}%'"))
            total = query.count()
            demandes = query.order_by(Demande.id.desc()).limit(limit).offset(offset).all()
        except SQLAlchemyError:
            db.session.rollback()
            return jsonify(error="Service de données temporairement indisponible"), 503
        return jsonify(items=[d.to_dict() for d in demandes], total=total, limit=limit, offset=offset)

    @application.get("/api/v1/demandes/<int:demande_id>")
    def get_demande(demande_id):
        demande = db.session.get(Demande, demande_id)
        if demande is None:
            return jsonify(error="Demande introuvable"), 404
        return jsonify(demande.to_dict())

    @application.post("/api/v1/demandes")
    def create_demande():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Un objet JSON est requis"), 400
        required = ("numero", "nom_demandeur", "type_demande")
        if any(not isinstance(payload.get(key), str) or not payload[key].strip() for key in required):
            return jsonify(error="numero, nom_demandeur et type_demande sont obligatoires"), 400
        if len(payload["numero"]) > 32 or len(payload["nom_demandeur"]) > 120 or len(payload["type_demande"]) > 80:
            return jsonify(error="Une ou plusieurs valeurs dépassent la longueur autorisée"), 400
        observation = payload.get("observation")
        if observation is not None and (not isinstance(observation, str) or len(observation) > 500):
            return jsonify(error="Observation invalide"), 400
        statut = payload.get("statut", "EN_ATTENTE")
        if not isinstance(statut, str) or statut not in STATUTS:
            return jsonify(error="Statut invalide"), 400
        try:
            demande = Demande(
                numero=payload["numero"].strip(),
                nom_demandeur=payload["nom_demandeur"].strip(),
                type_demande=payload["type_demande"].strip(),
                statut=statut,
                observation=(observation.strip() or None) if observation else None,
            )
            db.session.add(demande)
            db.session.commit()
            return jsonify(demande.to_dict()), 201
        except IntegrityError:
            db.session.rollback()
            return jsonify(error="Une demande avec ce numéro existe déjà"), 409
        except SQLAlchemyError as exc:
            db.session.rollback()
            return jsonify(error=f"Erreur base de données : {exc}"), 503

    @application.put("/api/v1/demandes/<int:demande_id>")
    def update_demande(demande_id):
        demande = db.session.get(Demande, demande_id)
        if demande is None:
            return jsonify(error="Demande introuvable"), 404
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Un objet JSON est requis"), 400
        for key, limit in (("nom_demandeur", 120), ("type_demande", 80)):
            if key in payload:
                value = payload[key]
                if not isinstance(value, str) or not value.strip() or len(value) > limit:
                    return jsonify(error=f"Valeur invalide pour {key}"), 400
        if "observation" in payload:
            value = payload["observation"]
            if value is not None and (not isinstance(value, str) or len(value) > 500):
                return jsonify(error="Observation invalide"), 400
        if "statut" in payload:
            if not isinstance(payload["statut"], str) or payload["statut"] not in STATUTS:
                return jsonify(error="Statut invalide"), 400
        # Mise à jour automatique de tous les champs envoyés par le client
        for key, value in payload.items():
            if hasattr(demande, key):
                setattr(demande, key, (value.strip() or None) if isinstance(value, str) else value)
        try:
            db.session.commit()
            return jsonify(demande.to_dict())
        except SQLAlchemyError:
            db.session.rollback()
            return jsonify(error="Modification impossible : service de données indisponible"), 503

    @application.delete("/api/v1/demandes/<int:demande_id>")
    def delete_demande(demande_id):
        demande = db.session.get(Demande, demande_id)
        if demande is None:
            return jsonify(error="Demande introuvable"), 404
        try:
            db.session.delete(demande)
            db.session.commit()
            return "", 204
        except SQLAlchemyError:
            db.session.rollback()
            return jsonify(error="Suppression impossible : service de données indisponible"), 503

    with application.app_context():
        db.create_all()
    return application


def __getattr__(name):
    """Création paresseuse de `app` (compatible gunicorn `app:app`) : l'import du module
    n'exige plus SECRET_KEY ni n'ouvre la base, ce qui facilite les tests."""
    if name == "app":
        application = create_app()
        globals()["app"] = application
        return application
    raise AttributeError(name)
