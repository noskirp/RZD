"""Short-lived, operation-specific capabilities for the local office bridge."""
import base64
import hashlib
import hmac
import json
import time


def issue(secret, document, owner, operation, *, expires):
    payload = json.dumps([document, owner, operation, expires], separators=(',', ':')).encode()
    encoded = base64.urlsafe_b64encode(payload).rstrip(b'=').decode('ascii')
    signature = hmac.new(secret, encoded.encode('ascii'), hashlib.sha256).hexdigest()
    return encoded + '.' + signature


def verify(secret, token, operation, *, now=None):
    try:
        if len(token) > 2048:
            return None
        encoded, signature = token.split('.')
        expected = hmac.new(secret, encoded.encode('ascii'), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return None
        document, owner, action, expires = json.loads(base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)))
        if not all(isinstance(v, str) and v for v in (document, owner, action)):
            return None
        if isinstance(expires, bool) or not isinstance(expires, (int, float)) or expires <= (time.time() if now is None else now):
            return None
        return (document, owner) if action == operation else None
    except (ValueError, TypeError, UnicodeError, OverflowError):
        return None
