"""内部台账的只读业务视图：备份回执、恢复请求。

这两个台账不作为常规业务模块出现在运营概览里，但需要能被统一资源路由
查询，方便档案员按回执号 / 恢复号核对原件。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class BackupReceiptService(BaseModuleService):
    MODULE = "backup_receipt"
    ENTITY = "备份回执"
    OPERATION_TERM = None
    ACTION_HOLD = None
    LIST_FIELDS = [
        "回执号", "归档对象", "报告编号", "报告版本", "报告记录ID",
        "归档凭据", "归档档案ID", "备份时间", "备份状态",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["已备份"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        # 支持按数字 id 或回执号查询。
        rows = store.rows(self.MODULE)
        by_id = super().get_entry(entry_id)
        if by_id is not None:
            return by_id
        key = str(entry_id)
        return next(
            (row for row in rows if str(row.get("回执号", "")) == key), None
        )

    def create_entry(self, values: dict[str, Any]):
        return None, ["ledger_read_only_backup_receipt"]


class RestoreRequestService(BaseModuleService):
    MODULE = "restore_request"
    ENTITY = "恢复请求"
    OPERATION_TERM = None
    ACTION_HOLD = None
    LIST_FIELDS = [
        "恢复号", "请求编号", "归档对象", "报告编号", "报告版本",
        "备份回执号", "实际恢复自回执", "实际恢复版本", "草稿ID", "状态",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["待材料", "已恢复"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        rows = store.rows(self.MODULE)
        by_id = super().get_entry(entry_id)
        if by_id is not None:
            return by_id
        key = str(entry_id)
        return next(
            (
                row for row in rows
                if str(row.get("恢复号", "")) == key
                or str(row.get("请求编号", "")) == key
            ),
            None,
        )

    def create_entry(self, values: dict[str, Any]):
        return None, ["ledger_read_only_restore_request"]
