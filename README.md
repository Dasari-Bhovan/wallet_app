# Wallet API

A small FastAPI wallet backed by SQLite. Account balances and request amounts are integer paise.

## Run

```sh
pip install -r requirements.txt && uvicorn app:app
```

Set `WALLET_DB` to choose a database file; the default is `wallet.db`.

## Test

```sh
pytest -q
```

## Example

Deposit 500 paise into account 1:

```sh
curl -X POST http://127.0.0.1:8000/accounts/1/deposit \
  -H 'Content-Type: application/json' \
  -d '{"amount":500}'
```

## Transfer safety

Transfers begin with `BEGIN IMMEDIATE`, then debit with one conditional update that requires enough funds, credit the destination, and commit both changes together. SQLite serializes competing writers, and the database checks that balances stay between zero and the largest signed 64-bit integer. The debit and credit roll back together if either step cannot complete. Amounts are capped at 10^12 paise.

For a production version, I would move to PostgreSQL row locks and an append-only ledger.

See [BUILD_LOG.md](BUILD_LOG.md) for the message-by-message build history.
