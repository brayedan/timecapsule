"""Stdlib-only authenticated encryption for hermes-timecapsule.

Primitive suite: ``hmac-sha256-ctr-etm-v1``
  - KDF (key expansion): HKDF-SHA256 (RFC 5869) over stdlib ``hmac`` + ``hashlib``.
  - KDF (passphrase):    ``hashlib.scrypt`` (N=2^14, r=8, p=1, 32-byte key) with
                         automatic fallback to PBKDF2-HMAC-SHA256 (600,000 iters)
                         on platforms where OpenSSL is built without scrypt.
  - Stream cipher:       HMAC-SHA256 in counter mode (PRF-CTR):
                         block_i = HMAC-SHA256(k_enc, nonce_16 || uint64_be(i)).
  - Authentication:      Encrypt-then-MAC using HMAC-SHA256 over
                         (len(aad) || aad || nonce || ciphertext), verified in
                         constant time with ``hmac.compare_digest`` before any
                         decryption occurs.

Why this construction:
  Python's standard library does not expose AES-GCM or ChaCha20-Poly1305.
  HMAC-SHA256 is a well-studied PRF backed by OpenSSL's C implementation in
  stdlib ``hashlib``/``hmac``. Combining HKDF-SHA256 subkey separation,
  PRF-CTR encryption with a 128-bit random nonce, and Encrypt-then-MAC with
  Associated Data (AAD) yields IND-CCA2 authenticated encryption with zero
  third-party dependencies.

Key model (two tiers, honestly separated):
  - ``vault`` mode:      Per-capsule random 256-bit DEK wrapped by a 256-bit
                         store master key (env ``TIMECAPSULE_MASTER_KEY`` or
                         ``<root>/.timecapsule.key`` with mode 0o600). Enables
                         autonomous opening for date/silence capsules while
                         keeping ``store.json`` free of plaintext and binding
                         release metadata into the AAD.
  - ``passphrase`` mode: Per-capsule random 256-bit DEK wrapped by a KEK derived
                         from a user-supplied passphrase via scrypt. The
                         passphrase is never persisted. Protects confidentiality
                         even against a hostile reader with full disk access.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import uuid
from pathlib import Path

ALG_ID = "hmac-sha256-ctr-etm-v1"
SEAL_MODES = ("vault", "passphrase")
KEY_BYTES = 32
NONCE_BYTES = 16
SALT_BYTES = 16
SCRYPT_N = 1 << 14
SCRYPT_R = 8
SCRYPT_P = 1
PBKDF2_ITERS = 600_000


class CryptoError(Exception):
    """Raised when sealing, unsealing, or key verification fails."""


def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(text: str, field_name: str = "field") -> bytes:
    if not isinstance(text, str) or not text:
        raise CryptoError(f"invalid base64 in {field_name}")
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except Exception as exc:
        raise CryptoError(f"corrupt base64 in {field_name}") from exc


def _hkdf_extract(salt: bytes, ikm: bytes) -> bytes:
    if not salt:
        salt = b"\x00" * 32
    return hmac.new(salt, ikm, hashlib.sha256).digest()


def _hkdf_expand(prk: bytes, info: bytes, length: int = 32) -> bytes:
    if length <= 0 or length > 255 * 32:
        raise CryptoError("invalid HKDF output length")
    out = bytearray()
    prev = b""
    counter = 1
    while len(out) < length:
        prev = hmac.new(prk, prev + info + bytes([counter]), hashlib.sha256).digest()
        out.extend(prev)
        counter += 1
    return bytes(out[:length])


def _derive_subkeys(key: bytes, context: bytes) -> tuple[bytes, bytes]:
    prk = _hkdf_extract(b"hermes-timecapsule-v2", key)
    k_enc = _hkdf_expand(prk, b"enc|" + context, 32)
    k_mac = _hkdf_expand(prk, b"mac|" + context, 32)
    return k_enc, k_mac


def _keystream(k_enc: bytes, nonce: bytes, length: int) -> bytes:
    if length == 0:
        return b""
    blocks = (length + 31) // 32
    out = bytearray(blocks * 32)
    for i in range(blocks):
        blk = hmac.new(k_enc, nonce + struct.pack(">Q", i), hashlib.sha256).digest()
        start = i * 32
        out[start : start + 32] = blk
    return bytes(out[:length])


def _xor_bytes(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


def _compute_mac(k_mac: bytes, aad: bytes, nonce: bytes, ciphertext: bytes) -> bytes:
    mac = hmac.new(k_mac, digestmod=hashlib.sha256)
    mac.update(struct.pack(">Q", len(aad)))
    mac.update(aad)
    mac.update(nonce)
    mac.update(struct.pack(">Q", len(ciphertext)))
    mac.update(ciphertext)
    return mac.digest()


def aead_encrypt(key: bytes, plaintext: bytes, aad: bytes, context: bytes) -> dict:
    """Encrypt and authenticate ``plaintext`` with ``aad`` using ``ALG_ID``."""
    if len(key) != KEY_BYTES:
        raise CryptoError("encryption key must be 32 bytes")
    nonce = secrets.token_bytes(NONCE_BYTES)
    k_enc, k_mac = _derive_subkeys(key, context)
    ks = _keystream(k_enc, nonce, len(plaintext))
    ciphertext = _xor_bytes(plaintext, ks)
    tag = _compute_mac(k_mac, aad, nonce, ciphertext)
    return {
        "alg": ALG_ID,
        "nonce": _b64e(nonce),
        "ct": _b64e(ciphertext),
        "tag": _b64e(tag),
    }


def aead_decrypt(key: bytes, blob: dict, aad: bytes, context: bytes) -> bytes:
    """Verify MAC in constant time, then decrypt ``blob``."""
    if len(key) != KEY_BYTES:
        raise CryptoError("decryption key must be 32 bytes")
    if not isinstance(blob, dict) or blob.get("alg") != ALG_ID:
        raise CryptoError(f"unsupported cipher algorithm: {blob.get('alg') if isinstance(blob, dict) else type(blob).__name__}")
    nonce = _b64d(blob.get("nonce", ""), "nonce")
    ciphertext = _b64d(blob.get("ct", ""), "ct") if blob.get("ct") != "" else b""
    tag = _b64d(blob.get("tag", ""), "tag")
    if len(nonce) != NONCE_BYTES or len(tag) != 32:
        raise CryptoError("malformed encrypted envelope")
    k_enc, k_mac = _derive_subkeys(key, context)
    expected_tag = _compute_mac(k_mac, aad, nonce, ciphertext)
    if not hmac.compare_digest(expected_tag, tag):
        raise CryptoError("authentication failed — wrong passphrase, wrong key, or tampered capsule metadata")
    ks = _keystream(k_enc, nonce, len(ciphertext))
    return _xor_bytes(ciphertext, ks)


def derive_passphrase_key(passphrase: str, salt: bytes, kdf_params: dict | None = None) -> tuple[bytes, dict]:
    """Derive a 256-bit KEK from a user passphrase using scrypt (or PBKDF2 fallback)."""
    if not isinstance(passphrase, str) or not passphrase:
        raise CryptoError("passphrase is required")
    pw = passphrase.encode("utf-8")
    if kdf_params is not None:
        name = kdf_params.get("kdf")
        if name == "scrypt":
            if not hasattr(hashlib, "scrypt"):
                raise CryptoError("this Python build lacks hashlib.scrypt required to open this capsule")
            n = int(kdf_params.get("n", SCRYPT_N))
            r = int(kdf_params.get("r", SCRYPT_R))
            p = int(kdf_params.get("p", SCRYPT_P))
            key = hashlib.scrypt(pw, salt=salt, n=n, r=r, p=p, dklen=KEY_BYTES)
            return key, {"kdf": "scrypt", "n": n, "r": r, "p": p}
        if name == "pbkdf2-sha256":
            iters = int(kdf_params.get("iterations", PBKDF2_ITERS))
            key = hashlib.pbkdf2_hmac("sha256", pw, salt, iters, dklen=KEY_BYTES)
            return key, {"kdf": "pbkdf2-sha256", "iterations": iters}
        raise CryptoError(f"unsupported KDF: {name!r}")

    if hasattr(hashlib, "scrypt"):
        key = hashlib.scrypt(pw, salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=KEY_BYTES)
        return key, {"kdf": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P}
    key = hashlib.pbkdf2_hmac("sha256", pw, salt, PBKDF2_ITERS, dklen=KEY_BYTES)
    return key, {"kdf": "pbkdf2-sha256", "iterations": PBKDF2_ITERS}


def build_capsule_aad(
    capsule_id: str,
    condition: dict,
    sealed_at: str,
    sealed_by: str,
    seal_mode: str,
) -> bytes:
    """Canonical JSON AAD binding immutable capsule metadata to its ciphertext."""
    obj = {
        "v": 2,
        "id": capsule_id,
        "condition": condition,
        "sealed_at": sealed_at,
        "sealed_by": sealed_by,
        "seal_mode": seal_mode,
    }
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def seal_payload(
    payload_dict: dict,
    *,
    capsule_id: str,
    condition: dict,
    sealed_at: str,
    sealed_by: str,
    master_key: bytes | None = None,
    passphrase: str | None = None,
) -> tuple[str, dict]:
    """Encrypt ``payload_dict`` into a v2 sealed envelope.

    Returns ``(seal_mode, envelope_dict)``.
    """
    use_passphrase = bool(passphrase)
    seal_mode = "passphrase" if use_passphrase else "vault"
    aad = build_capsule_aad(capsule_id, condition, sealed_at, sealed_by, seal_mode)
    dek = secrets.token_bytes(KEY_BYTES)
    plaintext = json.dumps(payload_dict, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    body_blob = aead_encrypt(dek, plaintext, aad, context=f"body:{capsule_id}".encode("utf-8"))

    if use_passphrase:
        salt = secrets.token_bytes(SALT_BYTES)
        kek, kdf_meta = derive_passphrase_key(passphrase, salt)
        wrapped = aead_encrypt(kek, dek, aad, context=f"wrap:{capsule_id}".encode("utf-8"))
        envelope = {
            "v": 2,
            "alg": ALG_ID,
            "mode": "passphrase",
            "kdf": {**kdf_meta, "salt": _b64e(salt)},
            "wrapped_dek": wrapped,
            "body": body_blob,
        }
    else:
        if master_key is None or len(master_key) != KEY_BYTES:
            raise CryptoError("vault master key is unavailable")
        wrapped = aead_encrypt(master_key, dek, aad, context=f"wrap:{capsule_id}".encode("utf-8"))
        envelope = {
            "v": 2,
            "alg": ALG_ID,
            "mode": "vault",
            "wrapped_dek": wrapped,
            "body": body_blob,
        }
    return seal_mode, envelope


def unseal_payload(
    envelope: dict,
    *,
    capsule_id: str,
    condition: dict,
    sealed_at: str,
    sealed_by: str,
    master_key: bytes | None = None,
    passphrase: str | None = None,
) -> dict:
    """Authenticate and decrypt a v2 sealed envelope back to its payload dict."""
    if not isinstance(envelope, dict) or envelope.get("v") != 2:
        raise CryptoError("unsupported sealed envelope version")
    mode = envelope.get("mode")
    if mode not in SEAL_MODES:
        raise CryptoError(f"unknown seal mode: {mode!r}")
    aad = build_capsule_aad(capsule_id, condition, sealed_at, sealed_by, mode)

    if mode == "passphrase":
        if not passphrase:
            raise CryptoError("this capsule is passphrase-sealed — provide the passphrase to open it")
        kdf_info = envelope.get("kdf")
        if not isinstance(kdf_info, dict):
            raise CryptoError("malformed KDF metadata in passphrase capsule")
        salt = _b64d(kdf_info.get("salt", ""), "kdf.salt")
        kek, _ = derive_passphrase_key(passphrase, salt, kdf_params=kdf_info)
        dek = aead_decrypt(kek, envelope.get("wrapped_dek"), aad, context=f"wrap:{capsule_id}".encode("utf-8"))
    else:
        if master_key is None or len(master_key) != KEY_BYTES:
            raise CryptoError("vault master key is unavailable")
        dek = aead_decrypt(master_key, envelope.get("wrapped_dek"), aad, context=f"wrap:{capsule_id}".encode("utf-8"))

    plaintext = aead_decrypt(dek, envelope.get("body"), aad, context=f"body:{capsule_id}".encode("utf-8"))
    try:
        parsed = json.loads(plaintext.decode("utf-8"))
    except Exception as exc:
        raise CryptoError("decrypted payload is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise CryptoError("decrypted payload has unexpected shape")
    return parsed


def load_or_create_master_key(root: Path, env_hex: str | None = None) -> tuple[bytes, str]:
    """Resolve the 256-bit vault master key.

    Precedence:
      1. ``env_hex`` (from ``TIMECAPSULE_MASTER_KEY`` / Hermes secret config).
      2. ``<root>/.timecapsule.key`` (created atomically with mode 0o600 if absent).

    Returns ``(key_bytes, source_label)`` where ``source_label`` is ``"env"`` or
    ``"keyfile"`` (never returns the key material itself).
    """
    raw_hex = (env_hex if env_hex is not None else os.environ.get("TIMECAPSULE_MASTER_KEY", "")).strip()
    if raw_hex:
        try:
            key = bytes.fromhex(raw_hex)
        except ValueError as exc:
            raise CryptoError("TIMECAPSULE_MASTER_KEY must be valid hex (64 hex characters / 32 bytes)") from exc
        if len(key) != KEY_BYTES:
            raise CryptoError("TIMECAPSULE_MASTER_KEY must decode to exactly 32 bytes (64 hex characters)")
        return key, "env"

    key_path = Path(root) / ".timecapsule.key"
    if key_path.exists():
        try:
            text = key_path.read_text(encoding="utf-8").strip()
            key = bytes.fromhex(text)
        except Exception as exc:
            raise CryptoError(".timecapsule.key is unreadable or corrupt — refusing to overwrite it") from exc
        if len(key) != KEY_BYTES:
            raise CryptoError(".timecapsule.key has unexpected length — refusing to overwrite it")
        return key, "keyfile"

    key = secrets.token_bytes(KEY_BYTES)
    Path(root).mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = key_path.with_name(f".timecapsule.key.{uuid.uuid4().hex[:8]}.tmp")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(key.hex() + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.replace(tmp, key_path)
        except PermissionError:
            if key_path.exists():
                tmp.unlink(missing_ok=True)
                return load_or_create_master_key(root, env_hex="")
            raise
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return key, "keyfile"
