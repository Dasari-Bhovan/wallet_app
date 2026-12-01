import pytest
from fastapi.testclient import TestClient

import app as wallet


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("WALLET_DB", str(tmp_path / "wallet.sqlite"))
    return TestClient(wallet.app)


def create_account(client):
    response = client.post("/accounts")
    assert response.status_code == 201
    return response.json()["account_id"]


def test_create_deposit_and_read_balance(client):
    account_id = create_account(client)
    assert client.get(f"/accounts/{account_id}/balance").json()["balance"] == 0
    response = client.post(f"/accounts/{account_id}/deposit", json={"amount": 250})
    assert response.status_code == 200
    assert response.json()["balance"] == 250


def test_transfer_moves_funds(client):
    source, destination = create_account(client), create_account(client)
    client.post(f"/accounts/{source}/deposit", json={"amount": 400})

    response = client.post(
        "/transfers",
        json={"from_account_id": source, "to_account_id": destination, "amount": 125},
    )

    assert response.status_code == 200
    assert client.get(f"/accounts/{source}/balance").json()["balance"] == 275
    assert client.get(f"/accounts/{destination}/balance").json()["balance"] == 125


def test_insufficient_funds_does_not_change_balances(client):
    source, destination = create_account(client), create_account(client)
    response = client.post(
        "/transfers",
        json={"from_account_id": source, "to_account_id": destination, "amount": 1},
    )
    assert response.status_code == 409
    assert client.get(f"/accounts/{source}/balance").json()["balance"] == 0
    assert client.get(f"/accounts/{destination}/balance").json()["balance"] == 0


@pytest.mark.parametrize("amount", [0, -1, 1.5, 2.0])
def test_amount_must_be_a_positive_integer(client, amount):
    account_id = create_account(client)
    assert client.post(f"/accounts/{account_id}/deposit", json={"amount": amount}).status_code == 422


def test_transfer_to_same_account_is_rejected(client):
    account_id = create_account(client)
    response = client.post(
        "/transfers",
        json={"from_account_id": account_id, "to_account_id": account_id, "amount": 1},
    )
    assert response.status_code == 422


def test_unknown_accounts_return_404(client):
    assert client.get("/accounts/999/balance").status_code == 404
    assert client.post("/accounts/999/deposit", json={"amount": 1}).status_code == 404
    response = client.post(
        "/transfers",
        json={"from_account_id": 999, "to_account_id": 1000, "amount": 1},
    )
    assert response.status_code == 404


def test_simultaneous_transfers_cannot_overspend(client):
    from concurrent.futures import ThreadPoolExecutor

    source, first, second = create_account(client), create_account(client), create_account(client)
    client.post(f"/accounts/{source}/deposit", json={"amount": 100})

    def send(to_account_id):
        return client.post(
            "/transfers",
            json={"from_account_id": source, "to_account_id": to_account_id, "amount": 80},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(send, [first, second]))

    assert sorted(statuses) == [200, 409]
    balances = [client.get(f"/accounts/{account_id}/balance").json()["balance"] for account_id in (source, first, second)]
    assert balances[0] == 20
    assert sum(balances) == 100
