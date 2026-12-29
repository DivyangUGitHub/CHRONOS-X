"""Authorization-code flow with PKCE against a local fake provider that signs real RS256 tokens."""

import base64
import hashlib
import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from chronos_x.auth import oidc
from chronos_x.core.settings import get_settings

pytestmark = pytest.mark.postgres
CLIENT = "chronos-test"


class Provider:
    """Remembers the authorization request and issues whatever claims the test asks for."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.claims: dict[str, Any] = {}
        self.signer = self.key
        self.challenge = ""
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, body: Any, status: int = 200) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if self.path.endswith("openid-configuration"):
                    i = outer.issuer
                    self.reply({"issuer": i, "authorization_endpoint": f"{i}/authorize",
                                "token_endpoint": f"{i}/token", "jwks_uri": f"{i}/jwks"})  # fmt: skip
                else:
                    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(outer.key.public_key()))
                    self.reply({"keys": [jwk | {"kid": "k1", "use": "sig", "alg": "RS256"}]})

            def do_POST(self) -> None:
                form = parse_qs(self.rfile.read(int(self.headers["content-length"])).decode())
                digest = hashlib.sha256(form["code_verifier"][0].encode()).digest()
                if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != outer.challenge:
                    return self.reply({"error": "invalid_grant"}, 400)
                self.reply({"id_token": jwt.encode(outer.claims, outer.signer, "RS256", {"kid": "k1"})})  # fmt: skip

            def log_message(self, *_: Any) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.issuer = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture(scope="module")
def provider(app: Any) -> Iterator[Provider]:
    p, mp, st = Provider(), pytest.MonkeyPatch(), get_settings()
    for k, v in {"oidc_issuer": p.issuer, "oidc_client_id": CLIENT, "oidc_client_secret": "test-only",
                 "oidc_redirect_uri": "http://testserver/api/v1/sessions/oidc/callback"}.items():  # fmt: skip
        mp.setattr(st, k, v)
    mp.setattr("chronos_x.api.routes.sessions._limit_sign_in", lambda _: None)
    yield p
    mp.undo()
    oidc._provider.cache_clear()
    p.server.shutdown()


def sign_in(app: Any, p: Provider, state: str | None = None, **over: Any) -> tuple[Any, TestClient]:
    c = TestClient(app)
    r = c.get("/api/v1/sessions/oidc/start", follow_redirects=False)
    assert r.status_code == 303
    q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    assert q["code_challenge_method"] == "S256" and "verifier" not in r.headers["location"]
    p.challenge, p.signer = q["code_challenge"], over.pop("signer", p.key)
    now = int(time.time())
    claims = {"iss": p.issuer, "aud": CLIENT, "sub": "u1", "iat": now, "exp": now + 60, "nonce": q["nonce"],
              "email": "analyst@northwind.demo", "email_verified": True} | over  # fmt: skip
    p.claims = {k: v for k, v in claims.items() if v is not None}
    return c.get("/api/v1/sessions/oidc/callback", params={"code": "c", "state": state or q["state"]}), c  # fmt: skip


def test_verified_member_gets_a_session(app: Any, provider: Provider) -> None:
    r, c = sign_in(app, provider)
    assert r.status_code == 200, r.text
    me = c.get("/api/v1/me")
    assert me.status_code == 200 and "northwind" in me.text.lower()
    assert c.get("/api/v1/sessions/options").json()["organization"] is True


@pytest.mark.parametrize("bad", [
    {"state": "forged"}, {"nonce": "forged"}, {"aud": "another-app"}, {"iss": "http://evil.example"},
    {"exp": 1}, {"email_verified": False}, {"email_verified": None}, {"nonce": None},
    {"email": "stranger@nowhere.example"},
], ids=str)  # fmt: skip
def test_forged_or_unknown_sign_ins_are_refused(app: Any, provider: Provider, bad: Any) -> None:
    r, c = sign_in(app, provider, **bad)
    assert r.status_code == 403, r.text
    assert c.get("/api/v1/me").status_code == 401


def test_token_signed_by_another_key_is_refused(app: Any, provider: Provider) -> None:
    assert sign_in(app, provider, signer=provider.wrong_key)[0].status_code == 403


def test_callback_needs_the_browser_that_started(app: Any, provider: Provider) -> None:
    r = TestClient(app).get("/api/v1/sessions/oidc/callback", params={"code": "c", "state": "s"})
    assert r.status_code == 403


def test_privileged_role_needs_a_second_factor(app: Any, provider: Provider) -> None:
    who = {"email": "reviewer@northwind.demo"}
    assert sign_in(app, provider, **who, amr=["pwd"])[0].status_code == 403
    r, c = sign_in(app, provider, **who, amr=["pwd", "otp"])
    assert r.status_code == 200 and c.get("/api/v1/me").status_code == 200
