import os
import sqlite3
from contextlib import closing
from typing import Annotated, Iterator

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator


app = FastAPI()


class Amount(BaseModel):
    model_config = ConfigDict(strict=True)

    amount: Annotated[int, Field(gt=0)]


class Transfer(Amount):
    from_account_id: Annotated[int, Field(strict=True, gt=0)]
    to_account_id: Annotated[int, Field(strict=True, gt=0)]

    @model_validator(mode="after")
    def accounts_must_differ(self):
        if self.from_account_id == self.to_account_id:
            raise ValueError("source and destination accounts must differ")
        return self


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(os.environ.get("WALLET_DB", "wallet.db"))
    db.row_factory = sqlite3.Row
    db.execute(
        """CREATE TABLE IF NOT EXISTS accounts (
               id INTEGER PRIMARY KEY,
               balance INTEGER NOT NULL DEFAULT 0 CHECK (balance >= 0)
           )"""
    )
    return db


def get_db() -> Iterator[sqlite3.Connection]:
    with closing(connect()) as db:
        yield db


Db = Annotated[sqlite3.Connection, Depends(get_db)]


@app.post("/accounts", status_code=201)
def create_account(db: Db):
    cursor = db.execute("INSERT INTO accounts DEFAULT VALUES")
    db.commit()
    return {"account_id": cursor.lastrowid, "balance": 0}


@app.post("/accounts/{account_id}/deposit")
def deposit(account_id: int, request: Amount, db: Db):
    cursor = db.execute(
        "UPDATE accounts SET balance = balance + ? WHERE id = ?",
        (request.amount, account_id),
    )
    if cursor.rowcount == 0:
        raise HTTPException(status_code=404, detail="account not found")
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
    db.execute(
        "UPDATE accounts SET balance = balance + ? WHERE id = ?",
        (request.amount, request.to_account_id),
    )
    db.commit()
    return {"status": "transferred"}


@app.get("/accounts/{account_id}/balance")
def balance(account_id: int, db: Db):
    row = db.execute("SELECT balance FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="account not found")
    return {"account_id": account_id, "balance": row["balance"]}
