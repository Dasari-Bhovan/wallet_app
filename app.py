import os
import sqlite3
from contextlib import asynccontextmanager, closing
from typing import Annotated, Iterator

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator


MAX_BALANCE = 2**63 - 1


@asynccontextmanager
async def lifespan(_: FastAPI):
    with closing(connect()) as db:
        db.execute(
            f"""CREATE TABLE IF NOT EXISTS accounts (
                   id INTEGER PRIMARY KEY,
                   balance INTEGER NOT NULL DEFAULT 0
                       CHECK (balance >= 0 AND balance <= {MAX_BALANCE})
               )"""
        )
        db.commit()
    yield


app = FastAPI(lifespan=lifespan)


class Amount(BaseModel):
    model_config = ConfigDict(strict=True)

    amount: Annotated[int, Field(gt=0, le=10**12)]


class Transfer(Amount):
    from_account_id: Annotated[int, Field(strict=True, gt=0)]
    to_account_id: Annotated[int, Field(strict=True, gt=0)]

    @model_validator(mode="after")
    def accounts_must_differ(self):
        if self.from_account_id == self.to_account_id:
            raise ValueError("source and destination accounts must differ")
        return self


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(
        os.environ.get("WALLET_DB", "wallet.db"),
        timeout=float(os.environ.get("WALLET_DB_TIMEOUT", "5")),
        check_same_thread=False,
    )
    db.row_factory = sqlite3.Row
    return db


def get_db() -> Iterator[sqlite3.Connection]:
    with closing(connect()) as db:
        yield db


Db = Annotated[sqlite3.Connection, Depends(get_db)]


@app.exception_handler(sqlite3.OperationalError)
async def sqlite_operational_error(_: Request, exc: sqlite3.OperationalError):
    if "locked" in str(exc).lower():
        return JSONResponse(status_code=503, content={"detail": "database is busy; retry the request"})
    return JSONResponse(status_code=500, content={"detail": "database operation failed"})


@app.exception_handler(sqlite3.IntegrityError)
async def sqlite_integrity_error(_: Request, __: sqlite3.IntegrityError):
    return JSONResponse(status_code=422, content={"detail": "balance limit exceeded"})


@app.post("/accounts", status_code=201)
def create_account(db: Db):
    cursor = db.execute("INSERT INTO accounts DEFAULT VALUES")
    db.commit()
    return {"account_id": cursor.lastrowid, "balance": 0}


@app.post("/accounts/{account_id}/deposit")
def deposit(account_id: int, request: Amount, db: Db):
    cursor = db.execute(
        """UPDATE accounts SET balance = balance + ?
           WHERE id = ? AND balance <= ? - ?""",
        (request.amount, account_id, MAX_BALANCE, request.amount),
    )
    if cursor.rowcount == 0:
        exists = db.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if exists is None:
            raise HTTPException(status_code=404, detail="account not found")
        raise HTTPException(status_code=422, detail="balance limit exceeded")
    row = db.execute("SELECT balance FROM accounts WHERE id = ?", (account_id,)).fetchone()
    db.commit()
    return {"account_id": account_id, "balance": row["balance"]}


@app.post("/transfers")
def transfer(request: Transfer, db: Db):
    db.execute("BEGIN IMMEDIATE")
    source = db.execute("SELECT 1 FROM accounts WHERE id = ?", (request.from_account_id,)).fetchone()
    destination = db.execute("SELECT 1 FROM accounts WHERE id = ?", (request.to_account_id,)).fetchone()
    if source is None or destination is None:
        db.rollback()
        raise HTTPException(status_code=404, detail="account not found")

    debit = db.execute(
        "UPDATE accounts SET balance = balance - ? WHERE id = ? AND balance >= ?",
        (request.amount, request.from_account_id, request.amount),
    )
    if debit.rowcount == 0:
        db.rollback()
        raise HTTPException(status_code=409, detail="insufficient funds")

    credit = db.execute(
        """UPDATE accounts SET balance = balance + ?
           WHERE id = ? AND balance <= ? - ?""",
        (request.amount, request.to_account_id, MAX_BALANCE, request.amount),
    )
    if credit.rowcount == 0:
        db.rollback()
        raise HTTPException(status_code=422, detail="balance limit exceeded")

    balances = db.execute(
        "SELECT id, balance FROM accounts WHERE id IN (?, ?)",
        (request.from_account_id, request.to_account_id),
    ).fetchall()
    db.commit()
    by_id = {row["id"]: row["balance"] for row in balances}
    return {
        "from_account_id": request.from_account_id,
        "from_balance": by_id[request.from_account_id],
        "to_account_id": request.to_account_id,
        "to_balance": by_id[request.to_account_id],
    }


@app.get("/accounts/{account_id}/balance")
def balance(account_id: int, db: Db):
    row = db.execute("SELECT balance FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="account not found")
    return {"account_id": account_id, "balance": row["balance"]}
