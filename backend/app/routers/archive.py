"""归档备份与远端恢复接口。

这些端点先于通用资源路由注册，避免 `/api/{module}` 动态路径把固定路径
（如 `/api/restores`）当成未知模块。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.schemas import ActionResult, EntryPayload
from app.services import archive_flow
from app.services.data_archive import DataArchiveService
from app.services.survey_report import SurveyReportService

router = APIRouter(prefix="/api", tags=["归档备份与恢复"])

archives = DataArchiveService()
reports = SurveyReportService()


# ---------------------------------------------------------------------------
# 归档详情 / 备份
# ---------------------------------------------------------------------------

def _archive_detail(entry_id: int) -> dict[str, Any]:
    detail = archives.archive_detail(entry_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"归档档案 {entry_id} 不存在")
    return detail


@router.get("/archives/{entry_id}")
def archive_detail(entry_id: int) -> dict[str, Any]:
    return _archive_detail(entry_id)


@router.get("/archives/{entry_id}/detail")
def archive_detail_alias(entry_id: int) -> dict[str, Any]:
    return _archive_detail(entry_id)


@router.get("/data_archive/{entry_id}/detail")
def archive_detail_module_path(entry_id: int) -> dict[str, Any]:
    return _archive_detail(entry_id)


@router.get("/archives/{entry_id}/receipts")
def archive_receipts(entry_id: int) -> dict[str, Any]:
    detail = _archive_detail(entry_id)
    return {"archive": detail["archive"], "receipts": detail["backup_receipts"]}


@router.post("/archives/{entry_id}/backup", response_model=ActionResult)
def archive_backup(entry_id: int) -> ActionResult:
    entry, message = archives.run_action(entry_id, "执行备份")
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/data_archive/{entry_id}/backup", response_model=ActionResult)
def archive_backup_module_path(entry_id: int) -> ActionResult:
    return archive_backup(entry_id)


# ---------------------------------------------------------------------------
# 备份回执
# ---------------------------------------------------------------------------

@router.get("/receipts")
def list_receipts() -> dict[str, Any]:
    receipts = archive_flow.receipt_rows()
    return {"items": receipts, "total": len(receipts)}


@router.get("/receipts/{receipt_no}")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    detail = archive_flow.receipt_detail(receipt_no)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"备份回执 {receipt_no} 不存在")
    return detail


@router.get("/backup-receipts/{receipt_no}")
def get_receipt_alias(receipt_no: str) -> dict[str, Any]:
    return get_receipt(receipt_no)


# ---------------------------------------------------------------------------
# 报告详情（含实际发布版本 / 备份凭据 / 恢复草稿）
# ---------------------------------------------------------------------------

def _report_detail(report_id: int, restore_no: str | None = None) -> dict[str, Any]:
    detail = archive_flow.report_detail(report_id, restore_no)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"报告 {report_id} 不存在")
    return detail


@router.get("/reports/{report_id}/detail")
def report_detail(report_id: int, restore_no: str | None = None) -> dict[str, Any]:
    return _report_detail(report_id, restore_no)


@router.get("/survey_report/{report_id}/detail")
def report_detail_module_path(
    report_id: int, restore_no: str | None = None
) -> dict[str, Any]:
    return _report_detail(report_id, restore_no)


@router.get("/reports/{report_id}/receipts")
def report_receipts(report_id: int) -> dict[str, Any]:
    detail = _report_detail(report_id)
    return {"report": detail["report"], "receipts": detail["backup_receipts"]}


@router.get("/reports/{report_id}/drafts")
def report_drafts(report_id: int, restore_no: str | None = None) -> dict[str, Any]:
    detail = _report_detail(report_id, restore_no)
    return {"items": detail["restore_drafts"], "total": len(detail["restore_drafts"])}


# ---------------------------------------------------------------------------
# 远端恢复
# ---------------------------------------------------------------------------

@router.post("/restores", response_model=ActionResult)
def create_restore(payload: EntryPayload) -> ActionResult:
    result = archive_flow.create_restore(payload.values)
    ok = result.get("状态") == archive_flow.RESTORE_DONE
    return ActionResult(
        ok=ok,
        message=result.get("message", ""),
        entry={key: value for key, value in result.items() if key != "message"},
    )


@router.post("/restore", response_model=ActionResult)
def create_restore_alias(payload: EntryPayload) -> ActionResult:
    return create_restore(payload)


@router.post("/restore-requests", response_model=ActionResult)
def create_restore_request(payload: EntryPayload) -> ActionResult:
    return create_restore(payload)


@router.get("/restores")
def list_restores() -> dict[str, Any]:
    rows = archive_flow.restore_rows()
    return {"items": rows, "total": len(rows)}


@router.get("/restores/{restore_no}")
def get_restore(restore_no: str) -> dict[str, Any]:
    detail = archive_flow.restore_detail(restore_no)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"恢复请求 {restore_no} 不存在")
    return detail


@router.get("/restore-requests/{restore_no}")
def get_restore_alias(restore_no: str) -> dict[str, Any]:
    return get_restore(restore_no)


@router.post("/restores/{restore_no}/resume", response_model=ActionResult)
def resume_restore(restore_no: str) -> ActionResult:
    """材料补办后从原恢复继续；不会改用同号的另一版备份。"""
    return _resume_restore(restore_no)


@router.post("/restore-requests/{restore_no}/resume", response_model=ActionResult)
def resume_restore_alias(restore_no: str) -> ActionResult:
    return _resume_restore(restore_no)


@router.post("/restores/{restore_no}/submit", response_model=ActionResult)
def resubmit_restore(restore_no: str) -> ActionResult:
    return _resume_restore(restore_no)


def _resume_restore(restore_no: str) -> ActionResult:
    row = archive_flow.find_restore(restore_no)
    if row is None:
        raise HTTPException(status_code=404, detail=f"恢复请求 {restore_no} 不存在")
    result = archive_flow.resume_restore(row)
    ok = result.get("状态") == archive_flow.RESTORE_DONE
    return ActionResult(
        ok=ok,
        message=result.get("message", ""),
        entry={key: value for key, value in result.items() if key != "message"},
    )
