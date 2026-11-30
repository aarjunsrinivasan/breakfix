"""S/4HANA-shaped OData mock (plus mock IdP): the line-of-business backend of this pack.

Run: ``uvicorn breakfix.packs.sap_p2p.sap_mock.app:create_app --factory --port 8200``
"""

from __future__ import annotations

import asyncio
import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response

from breakfix.core.config import get_settings
from breakfix.core.secrets import get_secret
from breakfix.idp.auth import (
    AuthError,
    KeyStore,
    TokenIssuer,
    bearer_from_header,
    core_clients,
    idp_router,
    token_scopes,
)
from breakfix.telemetry.http import instrument_app
from breakfix.telemetry.logging import configure_logging, correlation_id_var, get_logger
from breakfix.telemetry.tracing import configure_tracing

from ..sap_api import ODATA_ROOT, SAP_AUDIENCE, SERVICES, Row, sap_clients, sap_scope
from .data import SapDataset, build_dataset
from .faults import CATALOG, FaultRegistry
from .odata import ODataError, QueryOptions, metadata_for, next_link, parse_key, run_query

SERVICE_NAME = "sap-s4-mock"
DEFAULT_PAGE_CAP = 100
DEFAULT_CSRF_TTL = 1800
MAX_CSRF_TOKENS = 1000

log = get_logger()


@dataclass
class CsrfToken:
    subject: str
    expires_at: float


@dataclass
class SapState:
    seed: int
    issuer: TokenIssuer
    admin_token: str
    dataset: SapDataset = field(init=False)
    faults: FaultRegistry = field(default_factory=FaultRegistry)
    csrf: dict[str, CsrfToken] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.dataset = build_dataset(self.seed)

    def prune_csrf(self) -> None:
        now = time.time()
        for token in [t for t, rec in self.csrf.items() if rec.expires_at < now]:
            del self.csrf[token]
        while len(self.csrf) >= MAX_CSRF_TOKENS:  # oldest first (dicts keep insertion order)
            del self.csrf[next(iter(self.csrf))]

    def reset(self) -> None:
        self.dataset = build_dataset(self.seed)
        self.faults.reset()
        self.csrf.clear()

    # ------------------------------------------------------------ fault-aware views
    def rows(self, entity_set: str) -> list[Row]:
        rows = self.dataset.entity_rows(entity_set)
        if entity_set == "A_PurchaseOrderItem" and self.faults.is_on("po_api_v2_field_rename"):
            rows = [_rename(r, "NetPriceAmount", "NetAmount") for r in rows]
        if entity_set == "A_MaterialDocumentItem" and self.faults.is_on("gr_entry_unit_each"):
            rows = [_gr_in_base_unit(r, self.dataset) for r in rows]
        return rows

    def page_cap(self) -> int:
        if self.faults.is_on("server_page_cap"):
            return max(1, int(self.faults.params("server_page_cap")["page_cap"]))
        return DEFAULT_PAGE_CAP

    def csrf_ttl(self) -> float:
        if self.faults.is_on("csrf_session_timeout"):
            return float(self.faults.params("csrf_session_timeout")["ttl_seconds"])
        return DEFAULT_CSRF_TTL


def _rename(row: Row, old: str, new: str) -> Row:
    return {(new if k == old else k): v for k, v in row.items()}


def _gr_in_base_unit(row: Row, ds: SapDataset) -> Row:
    """Express a GR in the material's base unit (what a handheld scanner would post)."""
    unit = row.get("EntryUnit")
    material = row.get("Material")
    product = next((p for p in ds.products if p["Product"] == material), None)
    if product is None or unit == product["BaseUnit"]:
        return row
    uom = next(
        (u for u in ds.product_uoms if u["Product"] == material and u["AlternativeUnit"] == unit),
        None,
    )
    if uom is None:
        return row
    factor = uom["QuantityNumerator"] / uom["QuantityDenominator"]
    return {
        **row,
        "QuantityInEntryUnit": round(row["QuantityInEntryUnit"] * factor, 3),
        "EntryUnit": product["BaseUnit"],
    }


def _sap_error(status: int, code: str, message: str, target: str | None = None, **headers: str):
    body: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
            "target": target,
            "details": [],
            "innererror": {"transactionid": correlation_id_var.get()},
        }
    }
    return JSONResponse(body, status_code=status, headers=headers or None)


def create_app(
    *,
    seed: int | None = None,
    telemetry_dir: Path | None = None,
    keys_dir: Path | None = None,
    admin_token: str | None = None,
    use_settings_paths: bool = True,
    secret: Callable[[str], str] = get_secret,
) -> FastAPI:
    """``secret`` resolves client secrets / admin token (in-process tests pass fixed ones)."""
    settings = get_settings()
    if use_settings_paths:
        telemetry_dir = telemetry_dir or settings.telemetry_dir
        keys_dir = keys_dir or settings.keys_dir
    configure_logging(SERVICE_NAME, telemetry_dir)
    configure_tracing(SERVICE_NAME, telemetry_dir)

    state = SapState(
        seed=seed if seed is not None else settings.data_seed,
        issuer=TokenIssuer(
            KeyStore(keys_dir),
            {c.client_id: c for c in [*core_clients(secret), *sap_clients(secret)]},
        ),
        admin_token=admin_token or secret("admin-token"),
    )
    app = FastAPI(title="SAP S/4HANA mock", version="2026.11")
    app.state.sap = state
    instrument_app(app, SERVICE_NAME)

    # ------------------------------------------------------------------ errors
    @app.exception_handler(ODataError)
    async def _odata_error(_: Request, exc: ODataError) -> Response:
        log.warning("odata_error", code=exc.code, message=exc.message, status=exc.status)
        return _sap_error(exc.status, exc.code, exc.message, exc.target)

    @app.exception_handler(AuthError)
    async def _auth_error(_: Request, exc: AuthError) -> Response:
        log.warning("authorization_failed", code=exc.code, reason=exc.message, status=exc.status)
        headers = {"WWW-Authenticate": f'Bearer error="{exc.code}"'} if exc.status == 401 else {}
        return _sap_error(exc.status, exc.code, exc.message, **headers)

    def authorize(authorization: str | None, service: str, access: str) -> dict[str, Any]:
        claims = state.issuer.verify(bearer_from_header(authorization), SAP_AUDIENCE)
        scopes = token_scopes(claims)
        required = sap_scope(service, access)
        strict = access == "write" or (
            service == "API_MATERIAL_STOCK_SRV" and state.faults.is_on("strict_scope_enforcement")
        )
        allowed = required in scopes if strict else any(s.endswith(".read") for s in scopes)
        if not allowed:
            log.warning(
                "scope_check_failed",
                client=claims.get("sub"),
                service=service,
                access=access,
                granted_scopes=sorted(scopes),
            )
            raise AuthError(
                403,
                "/IWFND/CM_CONSUMER/101",
                f"Not authorized for service '{service}' (required scope not granted)",
            )
        return claims

    # ------------------------------------------------------------------ IdP
    app.include_router(
        idp_router(
            state.issuer,
            on_issue=lambda client, scopes: log.info(
                "token_issued", client=client, granted_scopes=scopes
            ),
        )
    )

    # ------------------------------------------------------------------ admin
    def require_admin(token: str | None) -> None:
        if not hmac.compare_digest(token or "", state.admin_token):
            raise AuthError(403, "forbidden", "Admin token required")

    @app.get("/__faults")
    async def list_faults(x_admin_token: Annotated[str | None, Header()] = None) -> dict[str, Any]:
        require_admin(x_admin_token)
        return {
            "active": state.faults.snapshot(),
            "catalog": {k: v.summary for k, v in CATALOG.items()},
        }

    @app.post("/__faults")
    async def set_fault(
        body: dict[str, Any], x_admin_token: Annotated[str | None, Header()] = None
    ) -> dict[str, Any]:
        require_admin(x_admin_token)
        fault_id = str(body.get("fault"))
        if fault_id not in CATALOG:
            raise ODataError(404, "unknown_fault", f"Unknown fault '{fault_id}'")
        if body.get("enabled", True):
            params = state.faults.enable(fault_id, body.get("params"))
            return {"fault": fault_id, "enabled": True, "params": params}
        state.faults.disable(fault_id)
        return {"fault": fault_id, "enabled": False}

    @app.post("/__reset")
    async def reset(x_admin_token: Annotated[str | None, Header()] = None) -> dict[str, str]:
        require_admin(x_admin_token)
        state.reset()
        return {"status": "reset"}

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    # ------------------------------------------------------------------ OData
    def check_service(service: str) -> dict[str, tuple[str, ...]]:
        if service not in SERVICES:
            raise ODataError(404, "/IWFND/MED/170", f"No service found for namespace '{service}'")
        return SERVICES[service]

    @app.get(ODATA_ROOT + "/{service}/$metadata")
    async def metadata(
        service: str, authorization: Annotated[str | None, Header()] = None
    ) -> dict[str, Any]:
        check_service(service)
        authorize(authorization, service, "read")
        samples = {es: state.rows(es)[:1] for es in SERVICES[service]}
        return metadata_for(service, samples)

    @app.get(ODATA_ROOT + "/{service}/{resource}")
    async def read(
        request: Request,
        service: str,
        resource: str,
        authorization: Annotated[str | None, Header()] = None,
        x_csrf_token: Annotated[str | None, Header()] = None,
    ) -> Response:
        entity_sets = check_service(service)
        claims = authorize(authorization, service, "read")
        entity_set, _, key_part = resource.partition("(")
        if entity_set not in entity_sets:
            raise ODataError(404, "/IWBEP/CM_V4_COS/002", f"Resource '{entity_set}' not found")

        headers: dict[str, str] = {}
        if (x_csrf_token or "").lower() == "fetch":
            token = secrets.token_urlsafe(24)
            state.prune_csrf()
            state.csrf[token] = CsrfToken(str(claims["sub"]), time.time() + state.csrf_ttl())
            headers["x-csrf-token"] = token
            log.info("csrf_token_issued", client=claims["sub"], ttl_seconds=state.csrf_ttl())

        if entity_set == "A_MaterialStock" and state.faults.is_on("stock_api_degraded"):
            params = state.faults.params("stock_api_degraded")
            await asyncio.sleep(params["latency_ms"] / 1000)
            pattern = params["fail_pattern"] or [False]
            if pattern[state.faults.tick("stock_api_degraded") % len(pattern)]:
                log.error(
                    "backend_unavailable",
                    entity_set=entity_set,
                    reason="work process pool exhausted",
                )
                return _sap_error(
                    503,
                    "/IWFND/CM_BEC/076",
                    "Service temporarily unavailable; backend system busy",
                    **{"Retry-After": "1"},
                )

        rows = state.rows(entity_set)
        base = f"{ODATA_ROOT}/{service}/{entity_set}"
        if key_part:
            if not key_part.endswith(")") or key_part.count(")") != 1:
                raise ODataError(400, "/IWBEP/CM_V4_COS/013", f"Malformed key in '{resource}'")
            key = parse_key(key_part[:-1], entity_sets[entity_set])
            match = next((r for r in rows if all(str(r[k]) == v for k, v in key.items())), None)
            if match is None:
                raise ODataError(404, "/IWBEP/CM_V4_RT/021", f"Entity {resource} not found")
            body = {"@odata.context": f"$metadata#{entity_set}/$entity", **match}
            return JSONResponse(body, headers=headers)

        q = request.query_params
        try:
            opts = QueryOptions(
                filter=q.get("$filter"),
                select=q.get("$select"),
                orderby=q.get("$orderby"),
                top=int(q["$top"]) if "$top" in q else None,
                skip=int(q.get("$skip", 0)),
                count=q.get("$count", "false").lower() == "true",
            )
        except ValueError as exc:
            raise ODataError(
                400, "/IWBEP/CM_V4_COS/011", f"Invalid system query option: {exc}"
            ) from exc
        result = run_query(rows, opts, state.page_cap())
        payload: dict[str, Any] = {"@odata.context": f"$metadata#{entity_set}"}
        if opts.count:
            payload["@odata.count"] = result.total
        payload["value"] = result.rows
        if result.next_skip is not None:
            payload["@odata.nextLink"] = next_link(base, opts, result.next_skip)
        return JSONResponse(payload, headers=headers)

    @app.post(ODATA_ROOT + "/API_MATERIAL_DOCUMENT_SRV/A_MaterialDocumentItem", status_code=201)
    async def post_goods_receipt(
        body: dict[str, Any],
        authorization: Annotated[str | None, Header()] = None,
        x_csrf_token: Annotated[str | None, Header()] = None,
    ) -> Response:
        claims = authorize(authorization, "API_MATERIAL_DOCUMENT_SRV", "write")
        record = state.csrf.get(x_csrf_token or "")
        reason = None
        if record is None:
            reason = "missing" if not x_csrf_token else "unknown"
        elif record.subject != claims["sub"]:
            reason = "subject_mismatch"
        elif record.expires_at < time.time():
            reason = "expired"
            state.csrf.pop(x_csrf_token or "", None)
        if reason:
            log.warning("csrf_validation_failed", reason=reason, client=claims["sub"])
            return _sap_error(
                403,
                "/IWFND/CM_BEC/026",
                "CSRF token validation failed",
                **{"x-csrf-token": "Required"},
            )

        ds = state.dataset
        po, item = str(body.get("PurchaseOrder", "")), str(body.get("PurchaseOrderItem", ""))
        po_item = next(
            (
                r
                for r in ds.purchase_order_items
                if r["PurchaseOrder"] == po and r["PurchaseOrderItem"] == item
            ),
            None,
        )
        if po_item is None:
            raise ODataError(400, "M7/036", f"Purchase order item {po}/{item} does not exist")
        qty = body.get("QuantityInEntryUnit")
        if not isinstance(qty, int | float) or qty <= 0:
            raise ODataError(
                400, "M7/042", "Quantity must be greater than zero", "QuantityInEntryUnit"
            )
        unit = body.get("EntryUnit") or po_item["PurchaseOrderQuantityUnit"]
        valid_units = {
            u["AlternativeUnit"] for u in ds.product_uoms if u["Product"] == po_item["Material"]
        }
        if unit not in valid_units:
            raise ODataError(400, "M7/055", f"Unit {unit} not defined for material", "EntryUnit")
        doc = str(5000000000 + len(ds.material_document_items) + 1)
        row = {
            "MaterialDocument": doc,
            "MaterialDocumentYear": time.strftime("%Y"),
            "MaterialDocumentItem": "0001",
            "GoodsMovementType": "101",
            "PurchaseOrder": po,
            "PurchaseOrderItem": item,
            "Material": po_item["Material"],
            "Plant": po_item["Plant"],
            "StorageLocation": po_item["StorageLocation"],
            "QuantityInEntryUnit": float(qty),
            "EntryUnit": unit,
            "PostingDate": time.strftime("%Y-%m-%d"),
        }
        ds.material_document_items.append(row)
        log.info("goods_receipt_posted", material_document=doc, purchase_order=po, item=item)
        return JSONResponse(
            {"@odata.context": "$metadata#A_MaterialDocumentItem/$entity", **row}, 201
        )

    return app
