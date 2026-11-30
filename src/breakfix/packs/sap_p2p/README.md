# Pack `sap_p2p`: SAP procure-to-pay

A FastAPI portal BFF (`portal_bff/`, the app under test) on top of an S/4HANA-shaped OData
mock (`sap_mock/`), which also hosts the mock OAuth2 IdP. It has SAP field names, CSRF,
OAuth scopes and server-driven paging, and the data is synthetic and seeded.

| Scenario | Environment change | Latent defect | Symptom |
|---|---|---|---|
| `csrf_expiry` | Gateway CSRF token lifetime shortened | Token cached forever, no refetch on `x-csrf-token: Required` | Goods-receipt posting returns 502 |
| `scope_missing` | Stock API now requires its own OAuth scope | BFF does not request `API_MATERIAL_STOCK_SRV.read` | Availability returns 502 |
| `pagination_truncation` | Gateway max page size lowered | `@odata.nextLink` ignored | Large POs show 5 of 12 lines |
| `uom_mismatch` | Scanners post goods receipts in EA, not BOX | No unit-of-measure conversion | False `QTY_VARIANCE` blocks the invoice |
| `schema_drift` | PO API v2 renames `NetPriceAmount` to `NetAmount` | Strict field access | Three-way match returns 500 |
| `latency_503` | Stock service slow, intermittent 503 | No retry/backoff for idempotent reads | 2 of 3 availability calls fail |

Agents: `sap-debugger` (sap_odata + observability MCP, read-only) and `test-verifier`
(writes and runs a regression test), plus the core commander and code-fixer.

The `sap_odata` MCP server (`sap_odata_mcp.py`) uses a read-only OAuth client, redacts
supplier bank, tax and e-mail fields, and validates every argument. Incident runbook:
[docs/runbook.md](docs/runbook.md).

Settings (prefix `BREAKFIX_SAP_`): `BACKEND_URL` (default `http://127.0.0.1:8200`),
`APP_URL` (default `http://127.0.0.1:8100`).
