"""Tests for Product CRUD, pagination, filtering, sorting, soft delete, and restore."""

from __future__ import annotations

from datetime import datetime
import sqlite3

from fastapi.testclient import TestClient
import pytest


def test_product_crud_pagination_filtering_and_sorting(
    client: TestClient,
    user_auth: dict[str, object],
) -> None:
    headers = user_auth["headers"]  # type: ignore[assignment]

    for i in range(1, 16):
        res = client.post(
            "/products",
            headers=headers,
            json={
                "sku": f"SKU-{i:03d}",
                "name": f"Hardware Item {i:02d}",
                "description": "Batch inventory item",
                "price": i * 10.5,
                "total_stock": i * 2,
                "status": "active" if i <= 12 else "inactive",
            },
        )
        assert res.status_code == 201, res.text

    # Duplicate SKU rejected
    dup = client.post(
        "/products",
        headers=headers,
        json={"sku": "SKU-001", "name": "Dup", "total_stock": 5},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE_SKU"

    # Paginated list (page 2, limit 5)
    page2 = client.get("/products?page=2&limit=5&sort_by=sku&sort_order=asc", headers=headers)
    assert page2.status_code == 200
    body = page2.json()
    assert body["success"] is True
    assert len(body["data"]) == 5
    assert body["data"][0]["sku"] == "SKU-006"
    assert body["pagination"] == {"page": 2, "limit": 5, "total": 15, "total_pages": 3}

    # Offset-based pagination
    off = client.get("/products?offset=10&limit=3&sort_by=sku&sort_order=asc", headers=headers)
    assert off.status_code == 200
    assert [p["sku"] for p in off.json()["data"]] == ["SKU-011", "SKU-012", "SKU-013"]

    # Status + search filter
    filtered = client.get("/products?status=inactive&search=Item%2014", headers=headers)
    assert filtered.status_code == 200
    assert len(filtered.json()["data"]) == 1
    assert filtered.json()["data"][0]["sku"] == "SKU-014"

    # Max page-size limit enforced (configured to 20 in conftest)
    clamped = client.get("/products?limit=999", headers=headers)
    assert clamped.status_code == 200
    assert clamped.json()["pagination"]["limit"] == 20

    # Update product & stock delta
    upd = client.put(
        "/products/SKU-001",
        headers=headers,
        json={"name": "Updated Hardware 01", "stock_delta": 5},
    )
    assert upd.status_code == 200
    assert upd.json()["data"]["name"] == "Updated Hardware 01"
    assert upd.json()["data"]["total_stock"] == 7
    assert upd.json()["data"]["available_stock"] == 7


def test_product_soft_delete_restore_and_7_year_retention(
    client: TestClient,
    api_env: dict[str, object],
    user_auth: dict[str, object],
    admin_auth: dict[str, object],
) -> None:
    user_headers = user_auth["headers"]  # type: ignore[assignment]
    admin_headers = admin_auth["headers"]  # type: ignore[assignment]

    created = client.post(
        "/products",
        headers=user_headers,
        json={"sku": "RET-SKU-1", "name": "Retained Product", "total_stock": 10},
    )
    assert created.status_code == 201
    product_id = created.json()["data"]["id"]

    # Soft delete
    deleted = client.delete(f"/products/{product_id}", headers=user_headers)
    assert deleted.status_code == 200
    d_data = deleted.json()["data"]
    assert d_data["is_deleted"] is True
    assert d_data["deleted_at"] is not None
    assert d_data["retention_until"] is not None

    deleted_dt = datetime.fromisoformat(d_data["deleted_at"].replace("Z", "+00:00"))
    retention_dt = datetime.fromisoformat(d_data["retention_until"].replace("Z", "+00:00"))
    assert retention_dt.year - deleted_dt.year == 7

    # Excluded from normal listings & GET
    assert client.get(f"/products/{product_id}", headers=user_headers).status_code == 404
    assert all(p["id"] != product_id for p in client.get("/products", headers=user_headers).json()["data"])

    # Regular user cannot access deleted records or restore
    assert client.get("/products?include_deleted=true", headers=user_headers).status_code == 403
    assert client.post(f"/products/{product_id}/restore", headers=user_headers).status_code == 403

    # Admin can inspect deleted records
    admin_list = client.get("/products?include_deleted=true", headers=admin_headers)
    assert admin_list.status_code == 200
    assert any(p["id"] == product_id for p in admin_list.json()["data"])

    # Physical DELETE is blocked by SQLite retention trigger
    conn = sqlite3.connect(str(api_env["db_path"]))
    try:
        with pytest.raises(sqlite3.IntegrityError, match="prohibited"):
            conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE audit_logs SET action = 'TAMPERED'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM audit_logs")
    finally:
        conn.close()

    # Admin restores product
    restored = client.post(f"/products/{product_id}/restore", headers=admin_headers)
    assert restored.status_code == 200
    assert restored.json()["data"]["is_deleted"] is False
    assert restored.json()["data"]["deleted_at"] is None
    assert client.get(f"/products/{product_id}", headers=user_headers).status_code == 200

    # Audit trail records deletion and restoration
    audits = client.get(f"/audit-logs?entity_id={product_id}", headers=admin_headers)
    assert audits.status_code == 200
    actions = {entry["action"] for entry in audits.json()["data"]}
    assert {"PRODUCT_CREATED", "PRODUCT_SOFT_DELETED", "PRODUCT_RESTORED"}.issubset(actions)
