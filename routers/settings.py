from typing import Any, Dict

from fastapi import APIRouter, Depends, Query
import sqlite3

import database
import security

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def read_settings(owner: str = Query(...), db: sqlite3.Connection = Depends(database.get_db)):
    user = database.get_user(db, owner)
    if user and user["is_aggregate"]:
        s = database.get_settings_gemeinsam(db)
        phases = database.get_phases_gemeinsam(db)
    else:
        s = database.get_settings(db, owner)
        phases = database.get_phases(db, owner)
    result = {k: v for k, v in s.items() if k != "password"}
    result["phases"] = phases
    return result


@router.post("")
def write_settings(
    data: Dict[str, Any],
    owner: str = Query(...),
    db: sqlite3.Connection = Depends(database.get_db),
):
    if owner != "Gemeinsam":
        if "password" in data:
            # Explicit set (hash it) or explicit clear (empty string) — both respected.
            if data["password"]:
                data = {**data, "password": security.hash_password(data["password"])}
        else:
            # GET strips password from the response, so any settings save that
            # round-trips "current settings + one changed field" (nearly every
            # settings UI in the app) would otherwise submit a payload with no
            # password key at all — and save_settings replaces the whole blob,
            # silently wiping a previously-set password. Preserve it instead.
            current = database.get_settings(db, owner)
            if current.get("password"):
                data = {**data, "password": current["password"]}
        database.save_settings(db, data, owner)
    return {"ok": True}
