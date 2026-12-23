import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models import User
from app.services.geo import CITY_CENTRES

PASSWORD = "test-password-1"


def new_email() -> str:
    return f"{uuid.uuid4().hex}@example.com"


def signup(client, email=None):
    body = {"email": email or new_email(), "password": PASSWORD}
    return client.post("/api/auth/signup", json=body)


def bearer(response) -> dict[str, str]:
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_health(client):
    response = client.get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_signup_then_login(client, session):
    email = new_email()
    assert signup(client, email).status_code == 201
    stored = session.scalar(select(User.password_hash).where(User.email == email))
    assert stored.startswith("$argon2id$")

    response = client.post(
        "/api/auth/login", json={"email": email.upper(), "password": PASSWORD}
    )
    assert response.status_code == 200
    assert client.get("/api/profile", headers=bearer(response)).status_code == 200


def test_duplicate_signup(client):
    email = new_email()
    signup(client, email)
    response = signup(client, email.upper())
    assert (response.status_code, response.json()["code"]) == (409, "email_taken")


def test_wrong_password_and_unknown_email_look_the_same(client):
    email = new_email()
    signup(client, email)
    wrong = client.post("/api/auth/login", json={"email": email, "password": "wrong-password"})
    unknown = client.post(
        "/api/auth/login", json={"email": new_email(), "password": "wrong-password"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_validation_error_does_not_echo_password(client):
    response = client.post("/api/auth/signup", json={"email": "bad", "password": "s3cret"})
    assert response.status_code == 422
    assert "s3cret" not in response.text


def test_bad_tokens_are_rejected(client, user_id):
    secret = get_settings().jwt_secret
    later = datetime.now(UTC) + timedelta(hours=1)
    earlier = datetime.now(UTC) - timedelta(hours=1)
    tokens = [
        "garbage",
        jwt.encode({"sub": str(user_id), "exp": earlier}, secret, "HS256"),
        jwt.encode({"sub": str(user_id), "exp": later}, "x" * 32, "HS256"),
        jwt.encode({"sub": str(user_id), "exp": later}, None, "none"),
        jwt.encode({"sub": str(user_id)}, secret, "HS256"),
        jwt.encode({"sub": "999999999", "exp": later}, secret, "HS256"),
    ]
    assert client.get("/api/profile").status_code == 401
    for token in tokens:
        response = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401


def test_profile_round_trip(client):
    headers = bearer(signup(client))
    empty = client.get("/api/profile", headers=headers).json()
    assert empty == {
        "address": None, "lat": None, "lng": None, "city": None,
        "diet": None, "allergens": [], "budget": None,
    }  # fmt: skip
    profile = {
        "address": "1 MG Road", "lat": 12.9, "lng": 77.6, "city": "Bengaluru",
        "diet": "jain", "allergens": ["egg", "peanut"], "budget": 400,
    }  # fmt: skip
    assert client.put("/api/profile", headers=headers, json=profile).json() == profile
    assert client.get("/api/profile", headers=headers).json() == profile

    # Fields that are left out are kept; null clears.
    changed = client.put("/api/profile", headers=headers, json={"budget": None}).json()
    assert changed == profile | {"budget": None}


def test_changing_city_without_coordinates_uses_the_city_centre(client, auth):
    profile = client.put("/api/profile", headers=auth, json={"city": "Pune"}).json()
    assert (profile["lat"], profile["lng"]) == CITY_CENTRES["Pune"]


@pytest.mark.parametrize(
    "body",
    [{"diet": "vegan"}, {"allergens": ["fish"]}, {"city": "Paris"}, {"budget": -1}, {"lat": 12.9}],
)
def test_invalid_profile_is_rejected(client, auth, body):
    assert client.put("/api/profile", headers=auth, json=body).status_code == 422


@pytest.mark.parametrize("city", CITY_CENTRES)
def test_eval_token_sets_profile(client, city):
    body = {"diet": "eggetarian", "allergens": ["soy"], "city": city, "budget": 250}
    response = client.post("/api/eval/token", json=body)
    assert list(response.json()) == ["token"]
    lat, lng = CITY_CENTRES[city]
    assert client.get("/api/profile", headers=bearer(response)).json() == body | {
        "address": None,
        "lat": lat,
        "lng": lng,
    }


def test_eval_token_optional_fields_and_new_user_each_time(client):
    body = {"diet": "veg", "city": "Pune"}
    first, second = (client.post("/api/eval/token", json=body) for _ in range(2))
    subjects = {
        jwt.decode(r.json()["token"], options={"verify_signature": False})["sub"]
        for r in (first, second)
    }
    assert len(subjects) == 2
    profile = client.get("/api/profile", headers=bearer(first)).json()
    assert (profile["allergens"], profile["budget"]) == ([], None)


def test_eval_token_requires_diet_and_city(client):
    assert client.post("/api/eval/token", json={"diet": "veg"}).status_code == 422
    assert client.post("/api/eval/token", json={"city": "Pune"}).status_code == 422
