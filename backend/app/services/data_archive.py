"""数据归档领域服务：跨模块约束 — 归档前需质量审查通过，归档后数据集只读。

「执行备份」不再是单纯的状态标记：必须先完成确认归档，且归档时锁定的
报告版本与备份回执一一对应；生成回执后档案才进入「已备份」。
"""
from __future__ import annotations

from typing import Any

from app.services import archive_flow
from app.services.base import BaseModuleService
from app.store import store


class DataArchiveService(BaseModuleService):
    MODULE = "data_archive"
    ENTITY = "归档档案"
    OPERATION_TERM = "确认归档"
    ACTION_HOLD = None
    LIST_FIELDS = ["归档对象", "归档类型", "数据量", "归档日期", "保管期限", "归档人", "归档状态", "备注说明",
                   "报告版本", "归档凭据", "备份回执号", "归档报告ID"]
    REQUIRED_FIELDS = ["归档对象", "归档类型", "数据量"]
    STATUS_ORDER = ["待归档", "已归档", "已备份", "已借阅"]
    ACTION_RULES = {"确认归档": "已归档", "执行备份": "已备份", "借阅登记": "已借阅"}
    NEGATIVE_ACTIONS = []

    def action_target(self, entry: dict[str, Any], action: str) -> str | None:
        """执行备份后仍以回执为准：没有真实回执不得给出已备份结论。

        已经备份过的档案，重复申请备份或后续借阅都保持已备份事实，
        不会被“已备份”之外的中间状态覆盖。
        """
        if action == "执行备份":
            current = str(entry.get("status", ""))
            if current in ("已归档", "已备份"):
                return "已备份"
            if current == "已借阅" and entry.get("备份回执号"):
                return "已借阅"
        if action == "借阅登记" and str(entry.get("status", "")) not in ("已备份", "已借阅"):
            return None
        if action == "确认归档" and str(entry.get("status", "")) not in ("待归档",):
            return None
        return super().action_target(entry, action)

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """确认归档前需质量审查已通过；执行备份前需真实归档凭据。"""
        if action == "确认归档":
            archive_target = entry.get("归档对象", "")
            qc_rows = store.rows("quality_check")
            passed = any(
                r.get("审查对象") == archive_target and r.get("status") == "已通过"
                for r in qc_rows
            )
            if not passed:
                return f"cross_constraint_archive_{archive_target}_quality_not_passed"
        if action == "执行备份":
            blocker = archive_flow.backup_blocker(entry)
            if blocker:
                return blocker
        return None

    def _apply_action(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        if action == "确认归档":
            return archive_flow.confirm_archive(entry)
        if action == "执行备份":
            _receipt, error = archive_flow.ensure_receipt(entry)
            return error
        return None

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """归档办理后，将关联的勘察项目状态标记为已结题。"""
        if action in ("确认归档", "执行备份"):
            archive_target = entry.get("归档对象", "")
            report_rows = store.rows("survey_report")
            report = archive_flow.current_published(archive_target) or next(
                (r for r in report_rows if r.get("报告编号") == archive_target), None
            )
            if report:
                project_name = report.get("所属项目", "")
                with store.edit("project_register"):
                    proj_rows = store.rows("project_register")
                    for proj in proj_rows:
                        if proj.get("项目名称") == project_name:
                            proj["status"] = "已结题"
                            proj["pending"] = False
                            break

    def archive_detail(self, entry_id: int) -> dict[str, Any] | None:
        return archive_flow.archive_detail(entry_id)

    def get_archive_statistics(self) -> dict[str, Any]:
        """归档数据统计。"""
        rows = store.rows(self.MODULE)
        archived = sum(1 for r in rows if r.get("status") in ("已归档", "已备份"))
        return {
            "total_archives": len(rows),
            "archived": archived,
            "pending": len(rows) - archived,
            "archive_rate_pct": round(archived / len(rows) * 100, 1) if rows else 0,
        }
