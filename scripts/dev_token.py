"""Dev token script (Blueprint 6.2 / Phase 12).

Reads JWT_PRIVATE_KEY from .env and prints a valid access token for
local demo use. Not an API endpoint; no auth bypass in the app.

Usage: .venv\\Scripts\\python.exe scripts/dev_token.py

If JWT_PRIVATE_KEY in .env is a placeholder (contains "replace-me"),
the script generates a temporary RSA key pair for demo purposes.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import UTC, datetime, timedelta

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import jwt  # PyJWT
except ImportError:
    print(
        "ERROR: PyJWT not installed. "
        "Run: .venv\\Scripts\\python.exe -m pip install PyJWT"
    )
    sys.exit(1)


def generate_rsa_key_pem() -> tuple[str, str]:
    """Generate a temporary RSA key pair in PEM format.

    Returns:
        tuple of (private_key_pem, public_key_pem)
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    private_key_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    public_key_pem = (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )

    return private_key_pem, public_key_pem


def load_private_key() -> str:
    """Load JWT_PRIVATE_KEY from .env file.

    The .env may have:
    1. A real RSA private key in PEM format with actual newlines
    2. A placeholder with "replace-me" (the script will generate a temp key)
    3. An escaped key with \\n newlines

    Returns:
        Private key string in PEM format
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_path = os.path.join(root, ".env")

    if not os.path.exists(env_path):
        print("ERROR: .env file not found", file=sys.stderr)
        sys.exit(1)

    with open(env_path, encoding="utf-8") as f:
        content = f.read()

    # Extract JWT_PRIVATE_KEY value
    private_key = None

    # Try: JWT_PRIVATE_KEY="..." (double-quoted)
    match = re.search(r'JWT_PRIVATE_KEY="([^"]*)"', content)
    if match:
        private_key = match.group(1)
    else:
        # Try: JWT_PRIVATE_KEY='...' (single-quoted)
        match = re.search(r"JWT_PRIVATE_KEY='([^']*)'", content)
        if match:
            private_key = match.group(1)
        else:
            # Try: JWT_PRIVATE_KEY=... (unquoted, single line)
            for line in content.split("\n"):
                line = line.strip()
                if line.startswith("JWT_PRIVATE_KEY="):
                    value = line.split("=", 1)[1].strip()
                    # Remove surrounding quotes if present
                    if (value.startswith('"') and value.endswith('"')) or (
                        value.startswith("'") and value.endswith("'")
                    ):
                        value = value[1:-1]
                    private_key = value
                    break

    # Check if this is a placeholder key
    if private_key and "replace-me" in private_key:
        print("INFO: Placeholder JWT_PRIVATE_KEY detected, generating temporary key")
        private_key_pem, _ = generate_rsa_key_pem()
        # Just return the generated key; user can copy it
        return private_key_pem

    # Unescape \\n to actual newlines for PEM format
    # The .env file may store newlines as \\n (two chars: backslash + n)
    if private_key and "\\n" in private_key:
        private_key = private_key.replace("\\n", "\n")

    if private_key is None:
        print("ERROR: JWT_PRIVATE_KEY not found in .env", file=sys.stderr)
        sys.exit(1)

    return private_key


def generate_token(private_key: str, subject: str = "demo-user") -> str:
    """Generate a JWT access token.

    Args:
        private_key: The RSA private key for signing (PEM format)
        subject: The token subject/identifier

    Returns:
        Encoded JWT token string
    """
    # Token expires in 15 minutes (Blueprint 2.5 default)
    expires = datetime.now(UTC) + timedelta(minutes=15)

    # The claims set per Blueprint 2.5 / Rule R-53
    payload = {
        "sub": subject,
        "iat": datetime.now(UTC),
        "exp": expires,
        "iss": "omnirag",
        "email": "demo@omnirag.local",
        # Workspace-scoped claims per Blueprint 2.5
        "workspace_id": "default",
        # Token type
        "type": "access",
        # JWT ID for replay detection
        "jti": f"demo-{datetime.now(UTC).timestamp()}",
    }

    # Encode with RS256 algorithm
    encoded = jwt.encode(payload, private_key, algorithm="RS256")

    return encoded


def main() -> None:
    """Main entry point: load key and print token."""
    private_key = load_private_key()
    token = generate_token(private_key)

    # Print only the token (no wrapper) for easy copying
    print(token)


if __name__ == "__main__":
    main()
