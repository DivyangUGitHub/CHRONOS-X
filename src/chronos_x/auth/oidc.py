"""OpenID Connect authorization-code flow with PKCE, state and nonce for connected deployments.

The provider proves who someone is; membership and role still come from this database, so an unknown
address gets no access. Privileged roles need a second factor asserted by the provider (`amr`).
"""

import base64
import hashlib
import json
import secrets
from functools import lru_cache
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken

from chronos_x.core.errors import ApiError
from chronos_x.core.settings import get_settings

ALGORITHMS = ["RS256", "ES256"]
FLOW_SECONDS = 600
PRIVILEGED = {"ml_engineer", "reviewer", "tenant_admin"}
SECOND_FACTOR = {"mfa", "otp", "hwk", "swk", "fido", "sms"}


class SignInRefused(Exception):
    pass


@lru_cache
def _provider(issuer: str) -> dict[str, Any]:
    r = httpx.get(f"{issuer.rstrip('/')}/.well-known/openid-configuration", timeout=5)
    r.raise_for_status()
    meta = r.json()
    if meta["issuer"] != issuer:
        raise SignInRefused("provider metadata names another issuer")
    return meta


@lru_cache
def _keys(uri: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(uri, timeout=5)


@lru_cache
def _box(secret: str) -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def configured() -> bool:
    return bool(get_settings().oidc_issuer)


def _settings() -> Any:
    st = get_settings()
    if not configured():
        raise ApiError(404, "not_found", "organization sign-in is not configured")
    return st


def begin() -> tuple[str, str]:
    """(provider URL, encrypted flow cookie). The verifier never leaves this server in clear text."""
    st = _settings()
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    q = {"response_type": "code", "client_id": st.oidc_client_id, "redirect_uri": st.oidc_redirect_uri,
         "scope": "openid email", "state": state, "nonce": nonce,
         "code_challenge": challenge.decode(), "code_challenge_method": "S256"}  # fmt: skip
    flow = _box(st.oidc_client_secret).encrypt(json.dumps([state, nonce, verifier]).encode())
    return f"{_provider(st.oidc_issuer)['authorization_endpoint']}?{urlencode(q)}", flow.decode()


def finish(code: str, state: str, flow: str | None) -> dict[str, Any]:
    """Exchange the code and return verified ID-token claims."""
    st = _settings()
    try:
        want, nonce, verifier = json.loads(_box(st.oidc_client_secret).decrypt((flow or "").encode(), ttl=FLOW_SECONDS))  # fmt: skip
    except InvalidToken:
        raise SignInRefused("sign-in expired or was started elsewhere") from None
    if not secrets.compare_digest(want, state):
        raise SignInRefused("state does not match")
    meta = _provider(st.oidc_issuer)
    r = httpx.post(meta["token_endpoint"], timeout=5, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": st.oidc_redirect_uri,
        "client_id": st.oidc_client_id, "client_secret": st.oidc_client_secret, "code_verifier": verifier})  # fmt: skip
    if r.status_code != 200:
        raise SignInRefused("the provider rejected the code")
    token = r.json().get("id_token", "")
    try:
        key = _keys(meta["jwks_uri"]).get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key.key, algorithms=ALGORITHMS, audience=st.oidc_client_id, issuer=st.oidc_issuer,
                            leeway=30, options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce"]})  # fmt: skip
    except jwt.PyJWTError as e:
        raise SignInRefused(f"identity token refused: {type(e).__name__}") from None
    if not secrets.compare_digest(str(claims["nonce"]), nonce):
        raise SignInRefused("nonce does not match")
    if not claims.get("email") or claims.get("email_verified") is not True:
        raise SignInRefused("the provider has not verified this email address")
    return claims


def second_factor(claims: dict[str, Any]) -> bool:
    return bool(SECOND_FACTOR & set(claims.get("amr") or []))
