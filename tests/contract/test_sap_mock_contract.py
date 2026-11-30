"""Contract: the SAP mock behaves like S/4HANA Gateway where the portal depends on it."""

from breakfix.packs.sap_p2p.stack import fixed_secret

ODATA = "/sap/opu/odata/sap"
ADMIN = {"x-admin-token": fixed_secret("admin-token")}
BFF_SECRET = fixed_secret("bff-client")


async def _token(stack, client="portal-bff", secret=BFF_SECRET, scope=""):
    r = await stack.sap.post(
        "/oauth/token",
        data={
            "grant_type": "client_credentials",
            "client_id": client,
            "client_secret": secret,
            "scope": scope,
        },
    )
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_requires_bearer_token(stack):
    r = await stack.sap.get(f"{ODATA}/API_PURCHASEORDER_PROCESS_SRV/A_PurchaseOrder")
    assert r.status_code == 401 and "WWW-Authenticate" in r.headers


async def test_collection_shape_and_server_paging(stack):
    h = await _token(stack, scope="API_PURCHASEORDER_PROCESS_SRV.read")
    stack.enable("server_page_cap", page_cap=5)
    r = await stack.sap.get(
        f"{ODATA}/API_PURCHASEORDER_PROCESS_SRV/A_PurchaseOrderItem",
        params={"$filter": "PurchaseOrder eq '4500000002'", "$count": "true"},
        headers=h,
    )
    body = r.json()
    assert body["@odata.count"] == 12 and len(body["value"]) == 5
    nxt = await stack.sap.get(body["@odata.nextLink"], headers=h)
    assert len(nxt.json()["value"]) == 5


async def test_error_envelope_carries_transaction_id(stack):
    h = await _token(stack, scope="API_PURCHASEORDER_PROCESS_SRV.read")
    r = await stack.sap.get(
        f"{ODATA}/API_PURCHASEORDER_PROCESS_SRV/A_PurchaseOrder('0')",
        headers={**h, "x-correlation-id": "corr-test-1"},
    )
    assert r.status_code == 404
    assert r.json()["error"]["innererror"]["transactionid"] == "corr-test-1"


async def test_csrf_protocol(stack):
    h = await _token(stack, scope="API_MATERIAL_DOCUMENT_SRV.write API_MATERIAL_DOCUMENT_SRV.read")
    body = {"PurchaseOrder": "4500000004", "PurchaseOrderItem": "00010", "QuantityInEntryUnit": 1}
    url = f"{ODATA}/API_MATERIAL_DOCUMENT_SRV/A_MaterialDocumentItem"
    missing = await stack.sap.post(url, json=body, headers=h)
    assert missing.status_code == 403 and missing.headers["x-csrf-token"] == "Required"
    fetched = await stack.sap.get(url, params={"$top": 0}, headers={**h, "x-csrf-token": "Fetch"})
    ok = await stack.sap.post(
        url, json=body, headers={**h, "x-csrf-token": fetched.headers["x-csrf-token"]}
    )
    assert ok.status_code == 201 and ok.json()["GoodsMovementType"] == "101"


async def test_writes_require_write_scope(stack):
    h = await _token(stack, client="debug-agent", secret=fixed_secret("agent-client"))
    url = f"{ODATA}/API_MATERIAL_DOCUMENT_SRV/A_MaterialDocumentItem"
    r = await stack.sap.post(url, json={}, headers=h)
    assert r.status_code == 403


async def test_fault_admin_requires_token(stack):
    assert (await stack.sap.get("/__faults")).status_code == 403
    r = await stack.sap.post("/__faults", json={"fault": "server_page_cap"}, headers=ADMIN)
    assert r.json()["params"] == {"page_cap": 5}


async def test_jwks_published(stack):
    keys = (await stack.sap.get("/.well-known/jwks.json")).json()["keys"]
    assert keys[0]["kty"] == "RSA" and keys[0]["alg"] == "RS256"
