"""Passkey-only accounts for the private demo listener."""
import hashlib
import os
import re
import secrets
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException
from webauthn import (
    generate_authentication_options, generate_registration_options,
    verify_authentication_response, verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, options_to_json
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import AuthenticatorSelectionCriteria, ResidentKeyRequirement, UserVerificationRequirement

VERIFY = UserVerificationRequirement.REQUIRED
STORE = Path("/admin-data/accounts.sqlite3")


def digest(value):
    return hashlib.sha256(value.encode()).digest()


class Passkeys:
    def __init__(self, path=STORE):
        self.path = path
        self.pending = {}
        self.sessions = {}
        with self.db() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS admins (
                    name TEXT PRIMARY KEY, handle BLOB UNIQUE NOT NULL, credential BLOB UNIQUE NOT NULL,
                    public_key BLOB NOT NULL, counter INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS invites (
                    name TEXT PRIMARY KEY, hash BLOB UNIQUE NOT NULL, expires INTEGER NOT NULL
                );
            """)

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def accounts(self):
        with self.db() as conn:
            return [r[0] for r in conn.execute("SELECT name FROM admins ORDER BY name")]

    def invite(self, name):
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,40}", name) or name in self.accounts():
            raise HTTPException(400, "請使用未註冊的英數帳號")
        code = secrets.token_urlsafe(32)
        with self.db() as conn:
            conn.execute("INSERT OR REPLACE INTO invites VALUES (?,?,?)", (name, digest(code), int(time.time()) + 1800))
        return code

    def options(self, origin, rp, code):
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
        handle = secrets.token_bytes(32)
        invite = digest(code) if code else None
        if invite:
            with self.db() as conn:
                row = conn.execute("SELECT name FROM invites WHERE hash=? AND expires>?", (invite, time.time())).fetchone()
            if not row:
                raise HTTPException(403, "邀請已失效")
            options = generate_registration_options(
                rp_id=rp, rp_name="eCourse Admin", user_name=row[0], user_id=handle,
                authenticator_selection=AuthenticatorSelectionCriteria(
                    resident_key=ResidentKeyRequirement.REQUIRED, require_resident_key=True, user_verification=VERIFY))
        else:
            options = generate_authentication_options(rp_id=rp, user_verification=VERIFY)
        flow = secrets.token_urlsafe(32)
        self.pending[flow] = (now + 120, options.challenge, invite, handle, origin, rp)
        return flow, options_to_json(options)

    def complete(self, flow, credential):
        ceremony = self.pending.pop(flow, None)
        if not ceremony or ceremony[0] < time.monotonic():
            raise HTTPException(403)
        _, challenge, invite, handle, origin, rp = ceremony
        params = dict(credential=credential, expected_rp_id=rp, expected_origin=origin,
                      expected_challenge=challenge, require_user_verification=True)
        try:
            with self.db() as conn:
                if invite:
                    checked = verify_registration_response(**params)
                    row = conn.execute("DELETE FROM invites WHERE hash=? AND expires>? RETURNING name",
                                       (invite, time.time())).fetchone()
                    if not row:
                        raise HTTPException(403)
                    name = row[0]
                    conn.execute("INSERT INTO admins VALUES (?,?,?,?,?)",
                                 (name, handle, checked.credential_id, checked.credential_public_key, checked.sign_count))
                else:
                    key = base64url_to_bytes(credential["rawId"])
                    row = conn.execute("SELECT name,handle,public_key,counter FROM admins WHERE credential=?", (key,)).fetchone()
                    if not row or base64url_to_bytes(credential["response"]["userHandle"]) != row[1]:
                        raise HTTPException(403)
                    name, _, public_key, counter = row
                    checked = verify_authentication_response(**params, credential_public_key=public_key,
                                                             credential_current_sign_count=counter)
                    conn.execute("UPDATE admins SET counter=? WHERE credential=?", (checked.new_sign_count, key))
        except (WebAuthnException, ValueError, TypeError, KeyError, sqlite3.IntegrityError) as exc:
            raise HTTPException(403, "Passkey 驗證失敗") from exc
        return self.start_session(name)

    def start_session(self, name):
        raw = secrets.token_urlsafe(32)
        now = time.monotonic()
        self.sessions = {k: v for k, v in self.sessions.items() if v[2] > now}
        self.sessions[digest(raw)] = (name, secrets.token_urlsafe(32), now + 3600)
        return raw

    def authenticate(self, raw):
        session = self.sessions.get(digest(raw))
        return session if session and session[2] > time.monotonic() else None

    def remove(self, name, current):
        if name == current:
            raise HTTPException(400, "不能移除自己的管理權限")
        with self.db() as conn:
            conn.execute("DELETE FROM admins WHERE name=?", (name,))
            conn.execute("DELETE FROM invites WHERE name=?", (name,))
        self.sessions = {k: v for k, v in self.sessions.items() if v[0] != name}


if __name__ == "__main__":
    store = Passkeys()
    print(os.environ["DEMO_ADMIN_ORIGIN"] + "/admin/login#invite=" + store.invite(sys.argv[1]))
