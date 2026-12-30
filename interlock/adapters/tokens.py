"""Checks access tokens for the MCP guard and the approval service.

Follows the MCP authorization rules of 2026-07-28: a server accepts only tokens issued for itself, and
never passes a token on. Tokens are JWTs as in RFC 9068. Interlock does not issue them; that is the job
of your authorization server.

Needs: pip install "interlock-ot[mcp]"
"""

from __future__ import annotations

import time
from typing import Any, Optional

import jwt
from mcp.server.auth.provider import AccessToken, TokenVerifier

LONGEST = 3600  # seconds. A token that lives longer is refused, whoever signed it
NOT_KEPT = "[not kept]"


class JwtVerifier(TokenVerifier):
    def __init__(self, key: Any, *, issuer: str, audience: str, algorithm: str = "ES256"):
        """key: the issuer's public key in PEM form, or a jwt.PyJWKClient for its JWKS address."""
        if not algorithm.startswith(("ES", "RS", "PS", "Ed")):
            raise ValueError("use a public-key algorithm: whoever checks tokens must not be able to make them")
        self._key, self._issuer, self._audience, self._algorithm = key, issuer, audience, algorithm

    async def verify_token(self, token: str) -> Optional[AccessToken]:
        try:
            if jwt.get_unverified_header(token).get("typ", "").lower() not in ("at+jwt", "application/at+jwt"):
                return None  # an ID token, for example, says who somebody is and permits nothing
            key = self._key.get_signing_key_from_jwt(token).key if hasattr(self._key, "get_signing_key_from_jwt") \
                else self._key
            claims = jwt.decode(token, key, algorithms=[self._algorithm], audience=self._audience, issuer=self._issuer,
                                options={"require": ["exp", "iat", "aud", "iss", "sub", "client_id"],
                                         "strict_aud": True})  # one audience, and it is this server
        except (jwt.PyJWTError, AttributeError, TypeError, ValueError):
            return None
        if not all(type(claims[name]) in (int, float) for name in ("exp", "iat")):
            return None
        if claims["exp"] - claims["iat"] > LONGEST or claims["exp"] <= time.time():
            return None
        if not all(type(claims[name]) is str and claims[name] for name in ("sub", "client_id")):
            return None
        # The token itself is dropped here, so nothing behind this point can log it or pass it on.
        return AccessToken(token=NOT_KEPT, client_id=claims["client_id"], subject=claims["sub"],
                           scopes=str(claims.get("scope", "")).split(), expires_at=int(claims["exp"]),
                           resource=self._audience, claims={"iss": claims["iss"]})
