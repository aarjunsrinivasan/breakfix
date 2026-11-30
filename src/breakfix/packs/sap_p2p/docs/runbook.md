# Runbook: SAP integration incidents (procurement portal)

This runbook is for on-call engineers and for the `sap-debugger` agent. In every case, start
from the **correlation id** the user saw.

## 0. Triage (every incident)
1. Use `search_logs(correlation_id=<id>)` to read the BFF `http_request` record, then
   `upstream_sap_error` or `unhandled_exception`.
2. Use `find_traces(<id>)` and then `get_trace(trace_id)` to find the failing span: either
   BFF to SAP (CLIENT) or SAP (SERVER).
3. Use `metrics_summary(since_minutes=60)` to tell whether the problem is intermittent or
   total, and whether it is slow or erroring.
4. Ask what changed in SAP: a support package, a gateway or Basis setting, a security
   rollout, or master data.

## Failure signatures

| Signature | Likely cause | Confirm with | Fix pattern |
|---|---|---|---|
| SAP 403 `/IWFND/CM_BEC/026` "CSRF token validation failed" with `x-csrf-token: Required` | CSRF token expired or session reset | `csrf_fetch_check`; time between token issue and use | Refetch the token on `Required` and retry **once** |
| SAP 403 `/IWFND/CM_CONSUMER/101` "required scope not granted" | OAuth scope missing from the client's token request | Log `sap_token_acquired.granted_scopes` vs the service; `whoami` | Request the **specific read scope**. Never request blanket or write scopes |
| Fewer rows than SAP GUI shows; response has `@odata.nextLink` | Server-driven paging | `query_entity(..., count=true)`: compare `count` and `returned` | Follow `nextLink`, with a page cap |
| Quantity variance where one side is in BOX/CS and the other in EA | Unit-of-measure mismatch | `A_ProductUnitsOfMeasure`, `EntryUnit` vs `PurchaseOrderQuantityUnit` | Convert through the base unit using numerator/denominator |
| 500 with `KeyError: '<SAP field>'` in the stack trace | API contract drift after an upgrade | `get_metadata(service)` vs the fields the code reads | Tolerant reader or field mapping; pin the API version |
| Intermittent 503 `/IWFND/CM_BEC/076` with `Retry-After`, high p95 | Backend degraded | `probe(service, entity_set, repeat=5)`; `metrics_summary` | Bounded retry with backoff for **idempotent** calls only; honour `Retry-After` |

## Escalation
- SAP Basis: gateway and session settings, page size, work processes.
- IAM: scope roll-outs.
- The SAP API owner: field renames and versioning.
