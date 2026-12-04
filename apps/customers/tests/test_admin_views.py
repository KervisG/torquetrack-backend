import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.auth.models import AccountToken
from apps.common.tokens import hash_token
from apps.customers.models import Customer
from tests.factories import (
    activity_count,
    create_customer,
    create_staff_user,
    create_user,
    session_client,
)

TAX_REVIEW = "tax_exemptions.review"


def _insert_user(user_id, permissions=None, active=True):
    create_staff_user(user_id, permissions=permissions, active=active)


def _admin_client(user_id):
    client, _ = session_client(user_id)
    return client


def _make_customer(customer_id="cus_1", email="pat@example.com", data=None, **kwargs):
    return Customer.objects.create(
        id=customer_id,
        email=email,
        data=data or {},
        created_at=timezone.now(),
        updated_at=timezone.now(),
        **kwargs,
    )


# --- list (GET) -------------------------------------------------------------


@pytest.mark.django_db
def test_list_returns_403_without_customers_view_permission():
    _insert_user("usr_list_no_perm", permissions=[])
    client = _admin_client("usr_list_no_perm")

    response = client.get("/api/admin/customers/")

    assert response.status_code == 403


@pytest.mark.django_db
def test_list_masks_tax_id_and_strips_certificate_data():
    _insert_user("usr_list", permissions=["customers.view"])
    _make_customer(
        data={
            "name": "Pat Diesel",
            "taxId": "12-3456789",
            "certificateData": "base64stuff",
        }
    )
    client = _admin_client("usr_list")

    response = client.get("/api/admin/customers/")

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    row = body[0]
    assert row["taxIdMasked"] == "••••••6789"
    assert "taxId" not in row
    assert "certificateData" not in row
    assert row["name"] == "Pat Diesel"


# --- create/update (POST) --------------------------------------------------


@pytest.mark.django_db
def test_create_returns_403_without_customers_edit_permission():
    _insert_user("usr_create_no_perm", permissions=["customers.view"])
    client = _admin_client("usr_create_no_perm")

    response = client.post("/api/admin/customers/", {"email": "new@example.com"}, format="json")

    assert response.status_code == 403


@pytest.mark.django_db
def test_create_new_customer_without_id():
    _insert_user("usr_create", permissions=["customers.edit"])
    client = _admin_client("usr_create")

    response = client.post(
        "/api/admin/customers/",
        {"email": "brand-new@example.com", "name": "Brand New"},
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["reusedExistingCustomer"] is False
    customer = Customer.objects.get(pk=body["customer"]["id"])
    assert customer.email == "brand-new@example.com"
    assert customer.data["name"] == "Brand New"
    assert customer.number == "C10001"
    assert body["customer"]["number"] == "C10001"


@pytest.mark.django_db
def test_each_new_customer_gets_the_next_readable_number():
    _insert_user("usr_numbers", permissions=["customers.edit"])
    client = _admin_client("usr_numbers")

    first = client.post("/api/admin/customers/", {"name": "First"}, format="json").json()
    second = client.post("/api/admin/customers/", {"name": "Second"}, format="json").json()

    assert first["customer"]["number"] == "C10001"
    assert second["customer"]["number"] == "C10002"


@pytest.mark.django_db
def test_create_customer_rejects_an_invalid_state_and_normalizes_a_valid_one():
    _insert_user("usr_create_state", permissions=["customers.edit"])
    client = _admin_client("usr_create_state")

    rejected = client.post(
        "/api/admin/customers/",
        {"email": "state@example.com", "name": "State Co", "state": "Florida"},
        format="json",
    )
    accepted = client.post(
        "/api/admin/customers/",
        {"email": "state@example.com", "name": "State Co", "state": "fl"},
        format="json",
    )

    assert rejected.status_code == 400
    assert rejected.json() == {
        "error": "State must be a valid 2-letter US state code",
        "field": "state",
    }
    assert accepted.status_code == 200
    assert Customer.objects.get(email="state@example.com").data["state"] == "FL"


@pytest.mark.django_db
def test_create_customer_rejects_a_zip_from_another_state():
    _insert_user("usr_create_zip", permissions=["customers.edit"])
    client = _admin_client("usr_create_zip")

    response = client.post(
        "/api/admin/customers/",
        {"email": "zip@example.com", "name": "Zip Co", "state": "GA", "zip": "33701"},
        format="json",
    )

    assert response.status_code == 400
    assert response.json() == {
        "error": "ZIP code does not match the selected state.",
        "field": "zip",
    }
    assert not Customer.objects.filter(email="zip@example.com").exists()


@pytest.mark.django_db
def test_create_new_customer_without_email_is_not_flagged_as_reused():
    _insert_user("usr_create_no_email", permissions=["customers.edit"])
    client = _admin_client("usr_create_no_email")

    response = client.post(
        "/api/admin/customers/", {"name": "No Email Customer"}, format="json"
    )

    assert response.status_code == 200
    assert response.json()["reusedExistingCustomer"] is False


@pytest.mark.django_db
def test_create_without_id_reuses_existing_customer_by_email():
    _insert_user("usr_create2", permissions=["customers.edit"])
    existing = _make_customer(customer_id="cus_existing", email="repeat@example.com")
    client = _admin_client("usr_create2")

    response = client.post(
        "/api/admin/customers/",
        {"email": "repeat@example.com", "name": "Repeat Customer"},
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["customer"]["id"] == existing.pk
    assert body["reusedExistingCustomer"] is True
    existing.refresh_from_db()
    assert existing.data["name"] == "Repeat Customer"


@pytest.mark.django_db
def test_update_returns_409_when_email_belongs_to_another_customer():
    _insert_user("usr_update", permissions=["customers.edit"])
    _make_customer(customer_id="cus_a", email="a@example.com")
    _make_customer(customer_id="cus_b", email="b@example.com")
    client = _admin_client("usr_update")

    response = client.post(
        "/api/admin/customers/",
        {"id": "cus_a", "email": "b@example.com"},
        format="json",
    )

    assert response.status_code == 409
    assert response.json() == {
        "error": "That email already belongs to another customer.",
        "field": "email",
    }


@pytest.mark.django_db
def test_update_returns_404_for_unknown_customer_id():
    _insert_user("usr_update_404", permissions=["customers.edit"])
    client = _admin_client("usr_update_404")

    response = client.post(
        "/api/admin/customers/",
        {"id": "cus_ghost", "email": "ghost@example.com"},
        format="json",
    )

    assert response.status_code == 404
    assert response.json() == {"error": "Customer not found"}
    assert not Customer.objects.exists()


@pytest.mark.django_db
def test_update_with_id_is_not_flagged_as_reused():
    _insert_user("usr_update_reuse", permissions=["customers.edit"])
    _make_customer(customer_id="cus_a", email="a@example.com")
    client = _admin_client("usr_update_reuse")

    response = client.post(
        "/api/admin/customers/", {"id": "cus_a", "email": "a@example.com"}, format="json"
    )

    assert response.status_code == 200
    assert response.json()["reusedExistingCustomer"] is False


@pytest.mark.django_db
def test_upsert_stores_only_profile_fields_in_data():
    _insert_user("usr_whitelist", permissions=["customers.edit"])
    _make_customer(customer_id="cus_a", email="a@example.com", data={"taxId": "12-3456789"})
    client = _admin_client("usr_whitelist")

    response = client.post(
        "/api/admin/customers/",
        {
            "id": "cus_a",
            "email": "a@example.com",
            "name": "Pat",
            "city": "Tampa",
            "taxStatus": "VERIFIED",
            "portalStatus": "ACTIVE",
            "taxId": "99-0000000",
            "certificateData": "data:application/pdf;base64,AAAA",
            "taxReviewedBy": "forged@example.com",
        },
        format="json",
    )

    assert response.status_code == 200
    customer = Customer.objects.get(pk="cus_a")
    assert customer.data == {"taxId": "12-3456789", "name": "Pat", "city": "Tampa"}
    assert customer.tax_status == "NOT SUBMITTED"
    assert response.json()["customer"]["taxStatus"] == "NOT SUBMITTED"


@pytest.mark.django_db
def test_upsert_rejects_non_string_profile_fields():
    _insert_user("usr_whitelist2", permissions=["customers.edit"])
    client = _admin_client("usr_whitelist2")

    response = client.post(
        "/api/admin/customers/", {"email": "x@example.com", "name": {"a": 1}}, format="json"
    )

    assert response.status_code == 400
    assert response.json() == {"error": "name must be a string", "field": "name"}
    assert not Customer.objects.exists()


@pytest.mark.django_db
def test_list_columns_win_over_stale_data_keys():
    _insert_user("usr_stale", permissions=["customers.view", TAX_REVIEW])
    _make_customer(
        customer_id="cus_1",
        email="real@example.com",
        data={
            "id": "cus_forged",
            "email": "stale@example.com",
            "taxStatus": "REJECTED",
            "portalStatus": "ACTIVE",
            "taxIdMasked": "1234",
            "name": "Pat",
        },
    )
    client = _admin_client("usr_stale")

    client.post("/api/admin/customers/cus_1/tax-status/", {"status": "VERIFIED"}, format="json")
    row = client.get("/api/admin/customers/").json()[0]

    assert row["id"] == "cus_1"
    assert row["email"] == "real@example.com"
    assert row["taxStatus"] == "VERIFIED"
    assert row["portalStatus"] == "NOT ACTIVATED"
    assert row["taxIdMasked"] == ""
    assert row["name"] == "Pat"


# --- delete (DELETE) --------------------------------------------------------


@pytest.mark.django_db
def test_delete_returns_403_without_customers_delete_permission():
    _insert_user("usr_delete_no_perm", permissions=["customers.view"])
    _make_customer()
    client = _admin_client("usr_delete_no_perm")

    response = client.delete("/api/admin/customers/cus_1/")

    assert response.status_code == 403


@pytest.mark.django_db
def test_delete_removes_customer():
    _insert_user("usr_delete", permissions=["customers.delete"])
    _make_customer()
    client = _admin_client("usr_delete")

    response = client.delete("/api/admin/customers/cus_1/")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "deletedCustomerId": "cus_1"}
    assert not Customer.objects.filter(pk="cus_1").exists()


@pytest.mark.django_db
def test_delete_returns_404_for_unknown_customer():
    _insert_user("usr_delete2", permissions=["customers.delete"])
    client = _admin_client("usr_delete2")

    response = client.delete("/api/admin/customers/does-not-exist/")

    assert response.status_code == 404


# --- tax-exemption (GET) -----------------------------------------------


@pytest.mark.django_db
def test_tax_exemption_returns_401_without_session():
    _make_customer()

    response = APIClient().get("/api/admin/customers/cus_1/tax-exemption/")

    assert response.status_code == 401


@pytest.mark.django_db
def test_tax_exemption_returns_401_for_a_customer_session():
    create_user("usr_tax_customer")
    _make_customer()
    client = _admin_client("usr_tax_customer")

    response = client.get("/api/admin/customers/cus_1/tax-exemption/")

    assert response.status_code == 401


@pytest.mark.django_db
def test_tax_exemption_returns_403_without_tax_exemptions_review_permission():
    _insert_user("usr_tax_view_no_perm", permissions=["customers.view", "customers.edit"])
    _make_customer(data={"taxId": "12-3456789", "certificateData": "b64"})
    client = _admin_client("usr_tax_view_no_perm")

    response = client.get("/api/admin/customers/cus_1/tax-exemption/")

    assert response.status_code == 403
    assert response.json() == {"error": "Forbidden"}


@pytest.mark.django_db
def test_tax_exemption_returns_unmasked_tax_id_with_tax_exemptions_review():
    _insert_user("usr_tax_view", permissions=[TAX_REVIEW])
    _make_customer(
        data={"taxId": "12-3456789", "taxCompany": "Diesel Co", "certificateData": "b64"}
    )
    client = _admin_client("usr_tax_view")

    response = client.get("/api/admin/customers/cus_1/tax-exemption/")

    assert response.status_code == 200
    body = response.json()
    assert body["tax"]["taxId"] == "12-3456789"
    assert body["tax"]["company"] == "Diesel Co"
    assert body["tax"]["certificateData"] == "b64"


@pytest.mark.django_db
def test_tax_exemption_returns_404_for_unknown_customer():
    _insert_user("usr_tax_view2", permissions=[TAX_REVIEW])
    client = _admin_client("usr_tax_view2")

    response = client.get("/api/admin/customers/does-not-exist/tax-exemption/")

    assert response.status_code == 404


# --- tax-status (POST) ---------------------------------------------------


@pytest.mark.django_db
def test_tax_status_returns_401_without_session():
    _make_customer()

    response = APIClient().post(
        "/api/admin/customers/cus_1/tax-status/", {"status": "VERIFIED"}, format="json"
    )

    assert response.status_code == 401


@pytest.mark.django_db
def test_tax_status_returns_403_without_tax_exemptions_review_permission():
    _insert_user("usr_tax_status_no_perm", permissions=["customers.view", "customers.edit"])
    _make_customer()
    client = _admin_client("usr_tax_status_no_perm")

    response = client.post(
        "/api/admin/customers/cus_1/tax-status/", {"status": "VERIFIED"}, format="json"
    )

    assert response.status_code == 403
    assert response.json() == {"error": "Forbidden"}
    customer = Customer.objects.get(pk="cus_1")
    assert customer.tax_status != "VERIFIED"
    assert activity_count(action="TAX_EXEMPTION_STATUS_CHANGED") == 0


@pytest.mark.django_db
def test_tax_status_is_allowed_for_a_full_access_role():
    create_staff_user("usr_tax_status_owner", full_access=True)
    _make_customer()
    client = _admin_client("usr_tax_status_owner")

    response = client.post(
        "/api/admin/customers/cus_1/tax-status/", {"status": "VERIFIED"}, format="json"
    )

    assert response.status_code == 200
    assert response.json()["status"] == "VERIFIED"


@pytest.mark.django_db
def test_tax_status_rejects_invalid_status():
    _insert_user("usr_tax_status", permissions=[TAX_REVIEW])
    _make_customer()
    client = _admin_client("usr_tax_status")

    response = client.post(
        "/api/admin/customers/cus_1/tax-status/", {"status": "BOGUS"}, format="json"
    )

    assert response.status_code == 400
    assert response.json() == {"error": "Invalid tax status", "field": "status"}


@pytest.mark.django_db
def test_tax_status_verified_sets_reviewed_metadata_and_logs_activity():
    _insert_user("usr_tax_status2", permissions=[TAX_REVIEW])
    _make_customer()
    client = _admin_client("usr_tax_status2")

    response = client.post(
        "/api/admin/customers/cus_1/tax-status/", {"status": "verified"}, format="json"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "VERIFIED"
    assert body["reviewedBy"] == "usr_tax_status2@example.com"

    customer = Customer.objects.get(pk="cus_1")
    assert customer.tax_status == "VERIFIED"
    assert customer.data["taxReviewedBy"] == "usr_tax_status2@example.com"
    assert activity_count(
        action="TAX_EXEMPTION_STATUS_CHANGED", entity_id="cus_1"
    ) >= 1


@pytest.mark.django_db
def test_tax_status_pending_verification_does_not_set_reviewed_metadata():
    _insert_user("usr_tax_status3", permissions=[TAX_REVIEW])
    _make_customer()
    client = _admin_client("usr_tax_status3")

    response = client.post(
        "/api/admin/customers/cus_1/tax-status/",
        {"status": "PENDING VERIFICATION"},
        format="json",
    )

    assert response.status_code == 200
    customer = Customer.objects.get(pk="cus_1")
    assert "taxReviewedBy" not in customer.data


# --- portal-invite (POST) ------------------------------------------------


@pytest.mark.django_db
def test_portal_invite_returns_403_without_customers_edit_permission():
    _insert_user("usr_invite_no_perm", permissions=["customers.view"])
    _make_customer()
    client = _admin_client("usr_invite_no_perm")

    response = client.post(
        "/api/admin/customers/portal-invite/", {"customerId": "cus_1"}, format="json"
    )

    assert response.status_code == 403


@pytest.mark.django_db
def test_portal_invite_returns_400_without_customer_id():
    _insert_user("usr_invite_no_id", permissions=["customers.edit"])
    client = _admin_client("usr_invite_no_id")

    response = client.post("/api/admin/customers/portal-invite/", {}, format="json")

    assert response.status_code == 400


@pytest.mark.django_db
def test_portal_invite_returns_404_for_unknown_customer():
    _insert_user("usr_invite_unknown", permissions=["customers.edit"])
    client = _admin_client("usr_invite_unknown")

    response = client.post(
        "/api/admin/customers/portal-invite/", {"customerId": "does-not-exist"}, format="json"
    )

    assert response.status_code == 404
    assert response.json() == {"error": "Customer not found"}


@pytest.mark.django_db
def test_portal_invite_returns_400_for_a_customer_without_email():
    _insert_user("usr_invite_no_email", permissions=["customers.edit"])
    _make_customer(email=None)
    client = _admin_client("usr_invite_no_email")

    response = client.post(
        "/api/admin/customers/portal-invite/", {"customerId": "cus_1"}, format="json"
    )

    assert response.status_code == 400


@pytest.mark.django_db
def test_portal_invite_returns_409_when_the_customer_already_has_an_account():
    _insert_user("usr_invite_linked", permissions=["customers.edit"])
    owner = create_user("U_LINKED", email="pat@example.com")
    create_customer("cus_linked", email="pat@example.com", user=owner)
    client = _admin_client("usr_invite_linked")

    response = client.post(
        "/api/admin/customers/portal-invite/", {"customerId": "cus_linked"}, format="json"
    )

    assert response.status_code == 409


@pytest.mark.django_db
def test_portal_invite_sets_token_and_returns_the_spa_activation_url(settings):
    settings.APP_URL = "https://torquetrackdiesel.com/"
    _insert_user("usr_invite", permissions=["customers.edit"])
    _make_customer()
    client = _admin_client("usr_invite")

    response = client.post(
        "/api/admin/customers/portal-invite/", {"customerId": "cus_1"}, format="json"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["activationUrl"].startswith("https://torquetrackdiesel.com/activate?token=")

    customer = Customer.objects.get(pk="cus_1")
    token = body["activationUrl"].split("token=", 1)[1]
    record = AccountToken.objects.get(token_hash=hash_token(token))
    assert record.purpose == AccountToken.ACTIVATION
    assert record.email == customer.email
    assert record.user is None
    assert (
        timezone.timedelta(days=6, hours=23)
        < record.expires_at - timezone.now()
        <= timezone.timedelta(days=7)
    )

    listed = _admin_client_with_view("usr_invite_list")
    rows = listed.get("/api/admin/customers/").json()
    assert rows[0]["portalStatus"] == "INVITED"


@pytest.mark.django_db
def test_a_new_portal_invite_voids_the_previous_link():
    _insert_user("usr_reinvite", permissions=["customers.edit"])
    _make_customer()
    client = _admin_client("usr_reinvite")

    def invite():
        response = client.post(
            "/api/admin/customers/portal-invite/", {"customerId": "cus_1"}, format="json"
        )
        return response.json()["activationUrl"].split("token=", 1)[1]

    first, second = invite(), invite()

    pending = AccountToken.objects.filter(purpose=AccountToken.ACTIVATION, used_at__isnull=True)
    assert list(pending.values_list("token_hash", flat=True)) == [hash_token(second)]
    stale = APIClient().post(
        "/api/activate/", {"token": first, "password": "Diesel-Torque-2026!"}, format="json"
    )
    assert stale.status_code == 400


def _admin_client_with_view(user_id):
    _insert_user(user_id, permissions=["customers.view"])
    return _admin_client(user_id)


@pytest.mark.django_db
def test_list_reports_active_portal_status_for_a_linked_customer():
    owner = create_user("U_OWNER_ROW", email="pat@example.com")
    create_customer("cus_active", email="pat@example.com", user=owner)
    client = _admin_client_with_view("usr_portal_status")

    rows = client.get("/api/admin/customers/").json()

    assert rows[0]["portalStatus"] == "ACTIVE"
