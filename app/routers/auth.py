from fastapi import APIRouter, Depends, HTTPException
from psycopg import errors

from ..db import transaction
from ..schemas import Credentials
from ..security import create_token, current_user, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/signup", status_code=201)
def signup(body: Credentials):
    password_hash = hash_password(body.password)
    try:
        with transaction() as conn:
            # The role is never taken from the request.
            return conn.execute(
                "INSERT INTO users (email, password_hash) VALUES (%s, %s) RETURNING id, email, role",
                [body.email.lower(), password_hash],
            ).fetchone()
    except errors.UniqueViolation:
        raise HTTPException(409, "Email already registered")


@router.post("/login")
def login(body: Credentials):
    with transaction() as conn:
        user = conn.execute(
            "SELECT id, password_hash FROM users WHERE lower(email) = %s", [body.email.lower()]
        ).fetchone()
    if not verify_password(body.password, user["password_hash"] if user else None):
        raise HTTPException(401, "Invalid email or password")
    return {"access_token": create_token(user["id"]), "token_type": "bearer"}


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return user
