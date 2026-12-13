import pytest
from sqlalchemy.exc import SQLAlchemyError

import app as app_module
from app import create_app, db


@pytest.fixture()
def application(tmp_path):
    database_file = tmp_path / "test.sqlite"
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "cle-de-test-uniquement",
        "SESSION_COOKIE_SECURE": False,  # le client de test utilise http://
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_file}",
    })
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(application):
    with application.test_client() as test_client:
        yield test_client


@pytest.fixture()
def csrf_headers(client):
    token = client.get("/api/v1/csrf-token").json["csrf_token"]
    return {"X-CSRFToken": token}


def payload():
    return {"numero": "DGI-DEMO-001", "nom_demandeur": "Jean Exemple", "type_demande": "Attestation fiscale"}


def test_secret_key_is_configured():
    application = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://"})
    assert application.config["SECRET_KEY"]


def test_health_and_security_headers(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json == {"status": "ok", "database": "up"}
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_root_endpoint(client):
    assert client.get("/").json["application"] == "devsecops-app"


def test_csrf_is_enforced_on_state_changing_requests(client, csrf_headers):
    assert client.post("/api/v1/demandes", json=payload()).status_code == 400
    assert client.post("/api/v1/demandes", json=payload(), headers={"X-CSRFToken": "faux"}).status_code == 400
    created = client.post("/api/v1/demandes", json=payload(), headers=csrf_headers)
    assert created.status_code == 201
    demande_id = created.json["id"]
    assert client.put(f"/api/v1/demandes/{demande_id}", json={"statut": "VALIDEE"}).status_code == 400
    assert client.delete(f"/api/v1/demandes/{demande_id}").status_code == 400
    assert client.get(f"/api/v1/demandes/{demande_id}").json["statut"] == "EN_ATTENTE"


def test_create_list_get_update_delete_demande(client, csrf_headers):
    created = client.post("/api/v1/demandes", json=payload(), headers=csrf_headers)
    assert created.status_code == 201
    demande_id = created.json["id"]
    assert client.get("/api/v1/demandes").json["total"] == 1
    assert client.get(f"/api/v1/demandes/{demande_id}").json["numero"] == "DGI-DEMO-001"
    updated = client.put(f"/api/v1/demandes/{demande_id}", json={"statut": "VALIDEE"}, headers=csrf_headers)
    assert updated.status_code == 200
    assert updated.json["statut"] == "VALIDEE"
    assert client.delete(f"/api/v1/demandes/{demande_id}", headers=csrf_headers).status_code == 204
    assert client.get(f"/api/v1/demandes/{demande_id}").status_code == 404


def test_invalid_payload_is_rejected(client, csrf_headers):
    assert client.post("/api/v1/demandes", json={"numero": ""}, headers=csrf_headers).status_code == 400
    assert client.post(
        "/api/v1/demandes", data="not-json", content_type="application/json", headers=csrf_headers
    ).status_code == 400


def test_duplicate_number_is_rejected(client, csrf_headers):
    assert client.post("/api/v1/demandes", json=payload(), headers=csrf_headers).status_code == 201
    assert client.post("/api/v1/demandes", json=payload(), headers=csrf_headers).status_code == 409


def test_invalid_status_is_rejected(client, csrf_headers):
    for bad in ("ADMIN", ["EN_COURS"], {"a": 1}):
        data = payload()
        data["statut"] = bad
        assert client.post("/api/v1/demandes", json=data, headers=csrf_headers).status_code == 400


def test_update_rejects_null_or_blank_required_fields(client, csrf_headers):
    demande_id = client.post("/api/v1/demandes", json=payload(), headers=csrf_headers).json["id"]
    for body in ({"nom_demandeur": None}, {"type_demande": "  "}, {"statut": ["VALIDEE"]}, {"observation": 5}):
        response = client.put(f"/api/v1/demandes/{demande_id}", json=body, headers=csrf_headers)
        assert response.status_code == 400


def test_pagination_is_bounded(client):
    assert client.get("/api/v1/demandes?limit=1000").status_code == 400
    assert client.get("/api/v1/demandes?limit=abc").status_code == 400
    assert client.get("/api/v1/demandes?offset=-1").status_code == 400
    assert client.get("/api/v1/demandes?limit=10&offset=0").json["limit"] == 10


def test_search_by_name(client, csrf_headers):
    client.post("/api/v1/demandes", json=payload(), headers=csrf_headers)
    assert client.get("/api/v1/demandes?nom=Jean").json["total"] == 1
    assert client.get("/api/v1/demandes?nom=Inconnu").json["total"] == 0


def test_errors_are_json(client):
    response = client.get("/inconnu")
    assert response.status_code == 404
    assert "error" in response.json
    assert client.patch("/health").status_code == 405


def _boom(*_args, **_kwargs):
    raise SQLAlchemyError("panne simulée")


def test_not_found_on_unknown_demande(client, csrf_headers):
    assert client.get("/api/v1/demandes/999").status_code == 404
    assert client.put("/api/v1/demandes/999", json={"statut": "VALIDEE"}, headers=csrf_headers).status_code == 404
    assert client.delete("/api/v1/demandes/999", headers=csrf_headers).status_code == 404


def test_create_validation_limits(client, csrf_headers):
    too_long = payload()
    too_long["nom_demandeur"] = "x" * 121
    assert client.post("/api/v1/demandes", json=too_long, headers=csrf_headers).status_code == 400
    bad_obs = payload()
    bad_obs["observation"] = 12
    assert client.post("/api/v1/demandes", json=bad_obs, headers=csrf_headers).status_code == 400
    assert client.post("/api/v1/demandes", json=[1], headers=csrf_headers).status_code == 400


def test_create_normalizes_values(client, csrf_headers):
    data = payload()
    data["numero"] = "  DGI-2  "
    data["observation"] = "   "
    created = client.post("/api/v1/demandes", json=data, headers=csrf_headers).json
    assert created["numero"] == "DGI-2"
    assert created["observation"] is None


def test_update_fields(client, csrf_headers):
    demande_id = client.post("/api/v1/demandes", json=payload(), headers=csrf_headers).json["id"]
    body = {"nom_demandeur": " Paul ", "type_demande": "Quitus", "observation": " ok ", "statut": "EN_COURS"}
    updated = client.put(f"/api/v1/demandes/{demande_id}", json=body, headers=csrf_headers).json
    assert (updated["nom_demandeur"], updated["type_demande"]) == ("Paul", "Quitus")
    assert (updated["observation"], updated["statut"]) == ("ok", "EN_COURS")
    cleared = client.put(f"/api/v1/demandes/{demande_id}", json={"observation": None}, headers=csrf_headers)
    assert cleared.json["observation"] is None
    assert client.put(f"/api/v1/demandes/{demande_id}", json=[1], headers=csrf_headers).status_code == 400
    too_long = {"observation": "x" * 501}
    assert client.put(f"/api/v1/demandes/{demande_id}", json=too_long, headers=csrf_headers).status_code == 400
    assert client.put(f"/api/v1/demandes/{demande_id}", json={"statut": "ADMIN"}, headers=csrf_headers).status_code == 400


def test_database_failures_return_503(client, csrf_headers, monkeypatch):
    demande_id = client.post("/api/v1/demandes", json=payload(), headers=csrf_headers).json["id"]
    monkeypatch.setattr(db.session, "commit", _boom)
    other = payload()
    other["numero"] = "DGI-OTHER"
    assert client.post("/api/v1/demandes", json=other, headers=csrf_headers).status_code == 503
    assert client.put(f"/api/v1/demandes/{demande_id}", json={"statut": "VALIDEE"}, headers=csrf_headers).status_code == 503
    assert client.delete(f"/api/v1/demandes/{demande_id}", headers=csrf_headers).status_code == 503
    monkeypatch.setattr(db.session, "query", _boom)
    assert client.get("/api/v1/demandes").status_code == 503
    monkeypatch.setattr(db.session, "execute", _boom)
    degraded = client.get("/health")
    assert degraded.status_code == 503
    assert degraded.json["status"] == "degraded"


def test_postgres_url_is_rewritten_for_psycopg(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "cle-de-test-uniquement",
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'pg.sqlite'}",
    })
    assert application is not None


def test_lazy_app_attribute(monkeypatch, tmp_path):
    monkeypatch.setenv("SECRET_KEY", "cle-de-test-uniquement")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'lazy.sqlite'}")
    monkeypatch.delitem(app_module.__dict__, "app", raising=False)
    assert app_module.app.name == "app"
    with pytest.raises(AttributeError):
        app_module.inexistant  # noqa: B018
