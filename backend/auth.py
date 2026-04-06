"""
auth.py — Microsoft Entra ID JWT Verification Middleware
=========================================================
OT Document Sync & RAG Portal — Backend

This module provides a FastAPI dependency (verify_admin_token) that protects
sensitive routes by validating Microsoft Entra ID (formerly Azure AD) JWTs.

How it works:
  1. React's MSAL library authenticates the user and obtains a JWT access token.
  2. React attaches the token in the HTTP header:  Authorization: Bearer <token>
  3. FastAPI's HTTPBearer security scheme extracts the raw token string.
  4. verify_admin_token() fetches Microsoft's public keys (JWKS), then uses
     them to cryptographically verify the token's RS256 signature.
  5. The token's "roles" claim is inspected for "Document.Admin".
     If missing → 403 Forbidden.

FedRAMP Note:
  If your environment uses Azure Government (US Gov cloud), update AUTHORITY
  from "login.microsoftonline.com" to "login.microsoftonline.us".

Dependencies:
  pip install PyJWT cryptography requests
"""

import os
import requests
import jwt  # PyJWT — NOT the deprecated 'python-jwt' package
from fastapi import Security, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
# These values come from the Azure App Registration for the FastAPI backend.
# Set them in your .env file or Azure App Service environment variables.
TENANT_ID = os.getenv("AZURE_TENANT_ID")
CLIENT_ID = os.getenv("AZURE_CLIENT_ID")  # Client ID of the BACKEND app registration

# NOTE: For Azure Government (FedRAMP IL4/IL5), change ".com" to ".us"
AUTHORITY = f"https://login.microsoftonline.com/{TENANT_ID}"
JWKS_URL = f"{AUTHORITY}/discovery/v2.0/keys"

# HTTPBearer tells FastAPI to extract the "Authorization: Bearer <token>" header.
# If the header is absent, FastAPI returns 403 automatically before our code runs.
security = HTTPBearer()


# ---------------------------------------------------------------------------
# Public Key Fetching
# ---------------------------------------------------------------------------
def get_azure_public_keys() -> dict:
    """
    Fetches Microsoft's public RSA keys from the well-known JWKS endpoint.

    These keys are used to verify that the JWT was genuinely signed by
    Microsoft's Entra ID servers and has not been tampered with.

    Performance note:
        This makes a network call on every request. In production, cache
        the result for ~24 hours using functools.lru_cache or Redis to avoid
        unnecessary latency. Microsoft rotates these keys infrequently.

    Returns:
        A dict mapping Key ID (kid) strings to RSA public key objects.
    """
    try:
        jwks_data = requests.get(JWKS_URL, timeout=5).json()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=503,
            detail="Unable to reach Microsoft identity endpoint for key validation.",
        ) from e

    # Convert each raw JSON Web Key into a usable RSA public key object.
    return {
        key["kid"]: jwt.algorithms.RSAAlgorithm.from_jwk(key)
        for key in jwks_data["keys"]
    }


# ---------------------------------------------------------------------------
# JWT Verification Dependency
# ---------------------------------------------------------------------------
async def verify_admin_token(
    credentials: HTTPAuthorizationCredentials = Security(security),
) -> dict:
    """
    FastAPI dependency that validates the Bearer JWT and enforces RBAC.

    Inject this into any route that should be restricted to admins:
        @app.post("/api/documents/upload")
        async def my_route(..., token_payload: dict = Depends(verify_admin_token)):
            admin_email = token_payload.get("preferred_username")

    Raises:
        401 — Token is expired, invalid, or the signing key is unrecognized.
        403 — Token is valid but the user lacks the "Document.Admin" app role.

    Returns:
        The decoded JWT payload dict (contains claims like preferred_username,
        name, oid, roles, etc.).
    """
    token = credentials.credentials

    try:
        # ------------------------------------------------------------------
        # Step 1: Read the unverified header to identify the signing key.
        # We do NOT trust this header — we only use the "kid" to look up
        # the correct Microsoft public key for verification.
        # ------------------------------------------------------------------
        unverified_header = jwt.get_unverified_header(token)
        public_keys = get_azure_public_keys()
        rsa_key = public_keys.get(unverified_header.get("kid"))

        if not rsa_key:
            raise HTTPException(
                status_code=401,
                detail="Unrecognized token signing key. The token may have been forged.",
            )

        # ------------------------------------------------------------------
        # Step 2: Cryptographically decode and verify the full token.
        # PyJWT validates: signature, expiry (exp), audience (aud), issuer (iss).
        # If any of these checks fail, a jwt exception is raised.
        # ------------------------------------------------------------------
        decoded_token = jwt.decode(
            token,
            key=rsa_key,
            algorithms=["RS256"],
            audience=CLIENT_ID,
            issuer=f"{AUTHORITY}/v2.0",
        )

        # ------------------------------------------------------------------
        # Step 3: Enforce Role-Based Access Control (RBAC).
        # The "roles" claim is populated by the Azure App Role assignment.
        # Users without the "Document.Admin" role assigned in Entra ID
        # will have an empty roles list and receive a 403.
        # ------------------------------------------------------------------
        roles = decoded_token.get("roles", [])
        if "Document.Admin" not in roles:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Forbidden: Your account does not have the 'Document.Admin' role. "
                    "Contact your Azure administrator to request access."
                ),
            )

        # Return the full decoded payload so routes can access user claims.
        return decoded_token

    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=401,
            detail="Your session has expired. Please sign in again.",
        )
    except jwt.InvalidTokenError as e:
        raise HTTPException(
            status_code=401,
            detail=f"Invalid token: {str(e)}",
        )
