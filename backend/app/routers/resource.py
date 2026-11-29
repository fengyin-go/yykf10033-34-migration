"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, NumberPayload, PageResult
from app.services import service_for

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


# ---------------------------------------------------------------------------
# 合同身份迁移：详情、编号更正、迁移结果、收款核实
# 这些固定路径必须在 /{module}/{entry_id} 之前注册，否则会被动态路径抢先匹配。
# ---------------------------------------------------------------------------
@router.get("/migration/summary", response_model=dict)
def migration_summary() -> dict[str, Any]:
    from app.migration import migration_summary as load_summary
    from app.store import store

    return load_summary(store)


@router.post("/migration/run", response_model=dict)
def migration_run() -> dict[str, Any]:
    from app.migration import migration_summary as load_summary
    from app.store import store

    return load_summary(store)


@router.post("/contract/{entry_id}/rename", response_model=ActionResult)
def rename_contract(entry_id: int, payload: NumberPayload) -> ActionResult:
    from app.migration import rename_contract as do_rename
    from app.store import store

    entry, message = do_rename(store, entry_id, payload.合同编号)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/contract/{entry_id}/detail", response_model=dict)
def contract_detail(entry_id: int) -> dict[str, Any]:
    from app.migration import contract_detail as load_detail
    from app.store import store

    detail = load_detail(store, entry_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"合同 {entry_id} 不存在或已归档")
    return detail


@router.post("/contract/{entry_id}/receipts/{receipt_id}/verify", response_model=ActionResult)
def verify_contract_receipt(entry_id: int, receipt_id: int) -> ActionResult:
    from app.migration import verify_receipt
    from app.store import store

    receipt, message = verify_receipt(store, entry_id, receipt_id)
    return ActionResult(ok=receipt is not None, message=message, entry=receipt)


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.patch("/{module}/{entry_id}", response_model=ActionResult)
def update_entry(module: str, entry_id: int, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, message = service.update_entry(entry_id, payload.values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    ok, entry, message = service.run_action_with_status(
        entry_id, payload.action.strip(), payload.values)
    return ActionResult(ok=ok, message=message, entry=entry)
