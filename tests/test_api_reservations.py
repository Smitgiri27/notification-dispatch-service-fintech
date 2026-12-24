"""Tests for reservations, validation, concurrent safety, soft deletion, and restoration."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

from fastapi.testclient import TestClient

from app.database import get_session_factory
from app.schemas.reservation import ReservationCreate
from app.services.reservation_service import create_reservation
from app.utils.exceptions import InsufficientStockAppError


def test_reservation_lifecycle_validation_soft_delete_and_restore(
    client: TestClient,
    user_auth: dict[str, object],
    admin_auth: dict[str, object],
) -> None:
    user_headers = user_auth["headers"]  # type: ignore[assignment]
    admin_headers = admin_auth["headers"]  # type: ignore[assignment]

    prod = client.post(
        "/products",
        headers=user_headers,
        json={"sku": "RES-ITEM-1", "name": "Laptop", "total_stock": 10},
    )
    assert prod.status_code == 201
    product_id = prod.json()["data"]["id"]

    # Invalid quantities rejected
    assert client.post("/reservations", headers=user_headers, json={"product_id": product_id, "quantity": 0}).status_code == 422
    assert client.post("/reservations", headers=user_headers, json={"product_id": product_id, "quantity": -2}).status_code == 422
    assert client.post("/reservations", headers=user_headers, json={"product_id": product_id, "quantity": 100}).status_code == 409

    # Valid reservation
    res = client.post(
        "/reservations",
        headers=user_headers,
        json={"product_id": product_id, "quantity": 4, "expiry_seconds": 600, "notes": "Order #1"},
    )
    assert res.status_code == 201
    res_id = res.json()["data"]["id"]
    assert res.json()["data"]["status"] == "active"
    assert client.get(f"/products/{product_id}", headers=user_headers).json()["data"]["available_stock"] == 6

    # Update quantity upward (+2 -> total reserved 6, available 4)
    upd = client.put(f"/reservations/{res_id}", headers=user_headers, json={"quantity": 6})
    assert upd.status_code == 200
    assert client.get(f"/products/{product_id}", headers=user_headers).json()["data"]["available_stock"] == 4

    # Soft delete releases held stock atomically
    deleted = client.delete(f"/reservations/{res_id}", headers=user_headers)
    assert deleted.status_code == 200
    assert deleted.json()["data"]["is_deleted"] is True
    assert deleted.json()["data"]["status"] == "cancelled"
    assert client.get(f"/products/{product_id}", headers=user_headers).json()["data"]["available_stock"] == 10

    # Excluded from normal listing
    assert client.get(f"/reservations/{res_id}", headers=user_headers).status_code == 404

    # Restore safely (historical cancelled status, stock stays 10)
    restored = client.post(f"/reservations/{res_id}/restore", headers=admin_headers, json={"reactivate": False})
    assert restored.status_code == 200
    assert restored.json()["data"]["is_deleted"] is False
    assert restored.json()["data"]["status"] == "cancelled"
    assert client.get(f"/products/{product_id}", headers=user_headers).json()["data"]["available_stock"] == 10

    # Pagination works
    pag = client.get("/reservations?page=1&limit=5", headers=user_headers)
    assert pag.status_code == 200
    assert pag.json()["pagination"]["total"] == 1


def test_concurrent_api_service_reservations_never_oversell(
    client: TestClient,
    user_auth: dict[str, object],
) -> None:
    headers = user_auth["headers"]  # type: ignore[assignment]
    prod = client.post(
        "/products",
        headers=headers,
        json={"sku": "RACE-ITEM", "name": "GPU", "total_stock": 8},
    )
    assert prod.status_code == 201
    product_id = prod.json()["data"]["id"]

    total_threads = 30
    barrier = threading.Barrier(total_threads)
    succeeded = 0
    insufficient = 0
    unexpected: list[Exception] = []
    lock = threading.Lock()
    factory = get_session_factory()

    def worker() -> None:
        nonlocal succeeded, insufficient
        db = factory()
        try:
            barrier.wait(timeout=10)
            create_reservation(db, ReservationCreate(product_id=product_id, quantity=1))
            with lock:
                succeeded += 1
        except InsufficientStockAppError:
            with lock:
                insufficient += 1
        except Exception as exc:
            with lock:
                unexpected.append(exc)
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=total_threads) as pool:
        futures = [pool.submit(worker) for _ in range(total_threads)]
        for f in futures:
            f.result()

    assert unexpected == []
    assert succeeded == 8
    assert insufficient == 22
    final_prod = client.get(f"/products/{product_id}", headers=headers).json()["data"]
    assert final_prod["available_stock"] == 0
    assert final_prod["total_stock"] == 8
