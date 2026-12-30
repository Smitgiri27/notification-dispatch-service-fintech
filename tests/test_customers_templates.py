"""Tests for Customer Management and Notification Template Management APIs."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_customer_crud_validation_and_soft_delete(
    client: TestClient,
    user_auth: dict[str, object],
    admin_auth: dict[str, object],
) -> None:
    headers = user_auth["headers"]  # type: ignore[assignment]
    admin_headers = admin_auth["headers"]  # type: ignore[assignment]

    # Unauthorized request is rejected
    assert client.get("/customers").status_code == 401

    # Invalid email and phone rejected
    bad = client.post(
        "/customers",
        headers=headers,
        json={
            "full_name": "Bad User",
            "shop_name": "Bad Shop",
            "email": "not-an-email",
            "mobile_number": "12",
            "preferred_channel": "email",
        },
    )
    assert bad.status_code == 422

    # Create valid customer
    create_res = client.post(
        "/customers",
        headers=headers,
        json={
            "full_name": "Rahul Sharma",
            "shop_name": "Rahul General Store",
            "email": "rahul@shop.example",
            "mobile_number": "+919876543210",
            "whatsapp_number": "+919876543210",
            "preferred_channel": "whatsapp",
            "account_status": "active",
        },
    )
    assert create_res.status_code == 201, create_res.text
    cust = create_res.json()["data"]
    cust_id = cust["id"]
    assert cust["shop_name"] == "Rahul General Store"
    assert cust["preferred_channel"] == "whatsapp"

    # Duplicate email returns 409
    dup_res = client.post(
        "/customers",
        headers=headers,
        json={
            "full_name": "Rahul Dup",
            "shop_name": "Dup Store",
            "email": "rahul@shop.example",
            "mobile_number": "+919999999999",
        },
    )
    assert dup_res.status_code == 409

    # Get by ID
    get_res = client.get(f"/customers/{cust_id}", headers=headers)
    assert get_res.status_code == 200
    assert get_res.json()["data"]["email"] == "rahul@shop.example"

    # Update customer
    upd_res = client.put(
        f"/customers/{cust_id}",
        headers=headers,
        json={"shop_name": "Rahul Super Mart", "preferred_channel": "sms"},
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["data"]["shop_name"] == "Rahul Super Mart"
    assert upd_res.json()["data"]["preferred_channel"] == "sms"

    # List & search pagination
    list_res = client.get("/customers?search=Super&page=1&limit=5", headers=headers)
    assert list_res.status_code == 200
    assert list_res.json()["pagination"]["total"] == 1

    # Soft delete
    del_res = client.delete(f"/customers/{cust_id}", headers=headers)
    assert del_res.status_code == 200
    assert del_res.json()["data"]["is_deleted"] is True
    assert del_res.json()["data"]["account_status"] == "inactive"

    # Hidden from normal GET
    assert client.get(f"/customers/{cust_id}", headers=headers).status_code == 404

    # Visible to admin when include_deleted=true
    admin_list = client.get("/customers?include_deleted=true", headers=admin_headers)
    assert admin_list.status_code == 200
    assert admin_list.json()["pagination"]["total"] == 1


def test_template_creation_rendering_safety_and_default_seeds(
    client: TestClient,
    user_auth: dict[str, object],
) -> None:
    headers = user_auth["headers"]  # type: ignore[assignment]

    # Default 6 scenarios * 3 channels = 18 seeded templates
    seeded = client.get("/templates?limit=50", headers=headers)
    assert seeded.status_code == 200
    assert seeded.json()["pagination"]["total"] >= 18

    # Reject email template without subject
    no_subject = client.post(
        "/templates",
        headers=headers,
        json={
            "name": "custom_email_no_subject",
            "channel": "email",
            "body": "Hello {{customer_name}}",
        },
    )
    assert no_subject.status_code == 422

    # Reject unsafe template syntax (SSTI attempt)
    unsafe = client.post(
        "/templates",
        headers=headers,
        json={
            "name": "unsafe_tpl",
            "channel": "sms",
            "body": "Hello {{customer_name.__class__}}",
        },
    )
    assert unsafe.status_code == 422

    # Reject control block tags
    unsafe_block = client.post(
        "/templates",
        headers=headers,
        json={
            "name": "unsafe_block_tpl",
            "channel": "sms",
            "body": "{% for x in items %}{{x}}{% endfor %}",
        },
    )
    assert unsafe_block.status_code == 422

    # Create valid SMS template
    ok = client.post(
        "/templates",
        headers=headers,
        json={
            "name": "welcome_shop_sms",
            "channel": "sms",
            "body": "Welcome {{customer_name}} of {{shop_name}}! Loan {{loan_id}} ready.",
        },
    )
    assert ok.status_code == 201, ok.text
    tpl = ok.json()["data"]
    assert tpl["variables"] == ["customer_name", "shop_name", "loan_id"]

    # Update template
    upd = client.put(
        f"/templates/{tpl['id']}",
        headers=headers,
        json={"is_active": False},
    )
    assert upd.status_code == 200
    assert upd.json()["data"]["is_active"] is False

    # Soft delete template
    deleted = client.delete(f"/templates/{tpl['id']}", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["data"]["is_deleted"] is True
    assert client.get(f"/templates/{tpl['id']}", headers=headers).status_code == 404
