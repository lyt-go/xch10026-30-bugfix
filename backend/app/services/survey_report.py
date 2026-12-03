"""勘察报告领域服务：跨模块约束 — 报告汇总所有模块数据，发布前需所有下游数据完备。

同号多版（初版 / 修订版）在这里开始分叉：新登记的报告记录自动带上
「初版 / 修订N版」标签；发布后才具备被归档的签审接件条件。
"""
from __future__ import annotations

from typing import Any

from app.services import archive_flow
from app.services.base import BaseModuleService
from app.store import store


class SurveyReportService(BaseModuleService):
    MODULE = "survey_report"
    ENTITY = "报告编制"
    OPERATION_TERM = "提交校核"
    ACTION_HOLD = None
    LIST_FIELDS = ["报告编号", "所属项目", "报告章节", "编写人", "校核人", "审定人", "报告状态", "备注说明",
                   "版本号", "关联备份回执", "草稿类型"]
    REQUIRED_FIELDS = ["报告编号", "所属项目", "报告章节"]
    STATUS_ORDER = ["编写中", "待校核", "待审定", "已发布"]
    ACTION_RULES = {"提交校核": "待校核", "审定通过": "待审定", "批准发布": "已发布"}
    NEGATIVE_ACTIONS = []

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        """报告查询入口：除了记录本身，还给出同号报告的实际发布版本。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        published = archive_flow.current_published(str(entry.get("报告编号", "")))
        annotated = dict(entry)
        annotated["实际发布版本"] = archive_flow.report_version(published)
        annotated["实际发布报告ID"] = (published or {}).get("id")
        annotated["是否实际发布版本"] = bool(
            published and int(published.get("id", 0)) == int(entry.get("id", 0))
        )
        return annotated

    def _after_create(self, entry: dict[str, Any]) -> None:
        """同一报告编号的后续记录初始化为新版本，待签审后再进入归档链。"""
        report_no = str(entry.get("报告编号", ""))
        siblings = [
            row for row in store.rows("survey_report")
            if str(row.get("报告编号", "")) == report_no
            and int(row.get("id", 0)) != int(entry.get("id", 0))
            and not row.get("草稿类型")
        ]
        if not siblings:
            entry["版本号"] = "初版"
        else:
            revisions = [
                row for row in siblings
                if str(row.get("status", "")) == "已发布"
                and str(row.get("版本号", "")) not in ("", "初版")
            ]
            entry["版本号"] = f"修订{len(revisions) + 1}版"
        entry.setdefault("关联备份回执", "")

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """发布前需检查关联项目的所有模块数据是否完备。"""
        if action != "批准发布":
            return None
        project_name = entry.get("所属项目", "")
        # 汇总所有关联数据
        completeness = self._assess_project_completeness(project_name)
        if not completeness["all_complete"]:
            pending_modules = completeness["incomplete_modules"]
            return f"cross_constraint_report_project_{project_name}_incomplete_{','.join(pending_modules)}"
        return None

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """批准发布时，解析并记录本版本的签审/接件凭据。"""
        if action != "批准发布":
            return
        entry.setdefault("版本号", "初版")
        entry.setdefault("版本状态", "已发布")
        entry.setdefault("关联备份回执", "")

    def _assess_project_completeness(self, project_name: str) -> dict[str, Any]:
        """评估项目下各模块的数据完备程度。"""
        check_modules = [
            ("borehole_record", "钻孔记录"),
            ("stratum_layer", "地层划分"),
            ("soil_sample", "土样采集"),
            ("lab_test", "室内试验"),
            ("in_situ_test", "原位测试"),
            ("bearing_capacity", "承载力分析"),
            ("quality_check", "质量审查"),
        ]
        incomplete = []
        summary = {}
        for mod_key, mod_name in check_modules:
            mod_rows = list(store.rows(mod_key))
            # 粗略检查：是否有记录且没有异常/待处理
            has_data = len(mod_rows) > 0
            has_done = any(
                r.get("status") in (
                    "已封孔", "已终孔", "已复核", "检测完成", "已送检",
                    "已发布", "已报告", "已记录", "已通过", "已提交",
                )
                for r in mod_rows
            )
            summary[mod_key] = {"count": len(mod_rows), "done": has_done, "name": mod_name}
            if not has_data or (mod_key != "quality_check" and not has_done):
                incomplete.append(mod_name)
        return {
            "all_complete": len(incomplete) == 0,
            "incomplete_modules": incomplete,
            "module_summary": summary,
        }

    def report_detail(self, report_id: int, restore_no: str | None = None) -> dict[str, Any] | None:
        """报告详情：实际发布版本、归档备份回执、以及按原恢复请求生成的草稿。"""
        return archive_flow.report_detail(report_id, restore_no)

    def generate_report_summary(self, report_id: int) -> dict[str, Any]:
        """生成勘察报告摘要，汇总所有跨模块数据。"""
        entry = self.get_entry(report_id)
        if not entry:
            return {"error": f"报告 {report_id} 不存在"}
        project_name = entry.get("所属项目", "")
        completeness = self._assess_project_completeness(project_name)
        chain_summary = self.cross_chain_summary(report_id)
        return {
            "report": entry,
            "project": project_name,
            "completeness": completeness,
            "chain_summary": chain_summary,
            "total_modules_checked": len(completeness["module_summary"]),
            "ready_to_publish": completeness["all_complete"],
        }
