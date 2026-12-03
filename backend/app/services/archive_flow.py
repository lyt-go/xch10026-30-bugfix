"""归档-备份-恢复台账：把“确认归档 → 执行备份 → 远端恢复”串成可核查的凭据链。

核心约束：
  * 只有状态为「已归档」且带真实归档快照的档案才能办理备份；
  * 备份回执锁定归档时的那一版报告（报告记录 ID + 版本号 + 章节快照），
    同号更正版不能替换已归档版本的证据；
  * 备份回执是幂等的，重复申请只返回同一次受理结果；
  * 远端恢复必须先找到该版本的实际备份回执，恢复结果写成待校核稿，
    并保留与原件发布版、备份回执的关联；
  * 恢复请求幂等，重投不会复制第二份草稿，也不会改用同号的另一版备份。
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import re
from typing import Any

from app.store import store

RECEIPT_MODULE = "backup_receipt"
RESTORE_MODULE = "restore_request"

RESTORE_PENDING = "待材料"
RESTORE_DONE = "已恢复"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def report_version(report: dict[str, Any] | None) -> str:
    if not report:
        return ""
    return str(report.get("版本号") or "初版")


def chapter_list(text: Any) -> list[str]:
    if isinstance(text, list):
        return [str(part).strip() for part in text if str(part).strip()]
    parts = re.split(r"[、,，;；\n]+", str(text or ""))
    return [part.strip() for part in parts if part.strip()]


def chapter_text(parts: Any) -> str:
    if isinstance(parts, list):
        return "、".join(str(part) for part in parts)
    return str(parts or "")


def make_credential(
    archive_id: Any, report_id: Any, version: str, chapters: Any
) -> str:
    raw = f"{archive_id}|{report_id}|{version}|{chapter_text(chapters)}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"ARC-{digest}"


def report_rows(report_no: str) -> list[dict[str, Any]]:
    return [
        row for row in store.rows("survey_report")
        if str(row.get("报告编号", "")) == str(report_no)
    ]


def published_reports(report_no: str) -> list[dict[str, Any]]:
    return [
        row for row in report_rows(report_no)
        if str(row.get("status", "")) == "已发布"
        and row.get("草稿类型") != "恢复待校核稿"
    ]


def current_published(report_no: str) -> dict[str, Any] | None:
    """同号多版时，取最近发布的一版作为报告查询入口的“实际发布版本”。"""
    rows = published_reports(report_no)
    return max(rows, key=lambda row: int(row.get("id", 0)), default=None)


def select_report_for_archive(
    entry: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[str]]:
    """确认归档时锁定报告版本；返回 (报告, 缺失项)。

    entry 里显式给出的「报告版本」优先；未给出时锁定最早一个“尚未被其他
    归档记录锁定”的已发布版本。这样初版先归档后，同号更正版只能另立
    归档记录，无法顶替初版的归档凭据。
    """
    report_no = str(entry.get("归档对象", ""))
    rows = [
        row for row in report_rows(report_no)
        if row.get("草稿类型") != "恢复待校核稿"
    ]
    if not rows:
        return None, ["接件"]
    hint = str(entry.get("报告版本") or "").strip()
    candidates = rows
    if hint:
        candidates = [row for row in candidates if report_version(row) == hint]
        if not candidates:
            return None, ["接件"]
    published = [
        row for row in candidates if str(row.get("status", "")) == "已发布"
    ]
    if not published:
        return None, ["签审"]
    if hint:
        return min(published, key=lambda row: int(row.get("id", 0))), []

    locked_versions = set()
    for other in store.rows("data_archive"):
        if int(other.get("id", 0)) == int(entry.get("id", 0)):
            continue
        if str(other.get("归档对象", "")) != report_no:
            continue
        if other.get("归档凭据") and other.get("报告版本"):
            locked_versions.add(str(other.get("报告版本")))
    available = [
        row for row in published if report_version(row) not in locked_versions
    ]
    if not available:
        available = published
    return min(available, key=lambda row: int(row.get("id", 0))), []


def receipt_rows() -> list[dict[str, Any]]:
    return list(store.rows(RECEIPT_MODULE))


def receipts_for(report_no: str) -> list[dict[str, Any]]:
    return [
        row for row in receipt_rows()
        if str(row.get("报告编号", "")) == str(report_no)
        or str(row.get("归档对象", "")) == str(report_no)
    ]


def find_receipt(receipt_no: str) -> dict[str, Any] | None:
    return next(
        (row for row in receipt_rows() if str(row.get("回执号", "")) == str(receipt_no)),
        None,
    )


def restore_rows() -> list[dict[str, Any]]:
    return list(store.rows(RESTORE_MODULE))


def find_restore(restore_no: str) -> dict[str, Any] | None:
    key = str(restore_no)
    return next(
        (
            row for row in restore_rows()
            if str(row.get("恢复号", "")) == key
            or str(row.get("请求编号", "")) == key
            or str(row.get("id", "")) == key
        ),
        None,
    )


# ---------------------------------------------------------------------------
# 确认归档 / 执行备份
# ---------------------------------------------------------------------------

def confirm_archive(entry: dict[str, Any]) -> str | None:
    """核对报告的真实归档版本并写入归档凭据；失败时返回错误码。"""
    report, missing = select_report_for_archive(entry)
    if report is None:
        if "接件" in missing:
            return f"archive_confirm_missing_receipt_{entry.get('归档对象', '')}"
        return f"archive_confirm_missing_signoff_{entry.get('归档对象', '')}"

    version = report_version(report)
    original_chapters = report.get("报告章节", "")
    chapters = chapter_list(original_chapters)
    credential = make_credential(
        entry.get("id"), report.get("id"), version, original_chapters
    )
    entry["报告版本"] = version
    entry["归档报告ID"] = int(report.get("id", 0))
    entry["归档报告编号"] = str(report.get("报告编号", ""))
    entry["归档章节原文"] = original_chapters
    entry["章节清单"] = chapters
    entry["归档报告快照"] = {
        key: report.get(key)
        for key in (
            "id", "报告编号", "所属项目", "报告章节", "编写人", "校核人",
            "审定人", "报告状态", "版本号", "status",
        )
    }
    entry["归档凭据"] = credential
    entry["归档时间"] = now_text()
    entry["归档状态"] = "已归档"
    return None


def backup_blocker(entry: dict[str, Any]) -> str | None:
    """执行备份前的审批规则：必须已确认归档，且归档凭据真实可核。"""
    if str(entry.get("status", "")) not in ("已归档", "已备份"):
        return f"backup_requires_confirmed_archive_{entry.get('归档对象', '')}"
    report_id = entry.get("归档报告ID")
    credential = entry.get("归档凭据")
    if not report_id or not credential:
        return f"backup_missing_archive_evidence_{entry.get('归档对象', '')}"
    report = next(
        (
            row for row in store.rows("survey_report")
            if int(row.get("id", 0)) == int(report_id)
        ),
        None,
    )
    if report is None:
        return f"backup_archive_report_not_found_{report_id}"
    version = str(entry.get("报告版本") or "")
    if str(report.get("报告编号", "")) != str(entry.get("归档对象", "")):
        return f"backup_archive_report_mismatch_{report_id}"
    if report_version(report) != version:
        return f"backup_archive_version_mismatch_{report_id}"
    chapters = entry.get("归档章节原文", "")
    expected = make_credential(
        entry.get("id"), report_id, version, chapters
    )
    if str(credential) != expected:
        return f"backup_archive_credential_invalid_{entry.get('归档对象', '')}"
    return None


def ensure_receipt(entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """生成（或复用）备份回执；同一归档只有一次实际受理。"""
    blocker = backup_blocker(entry)
    if blocker:
        return None, blocker

    existing_no = str(entry.get("备份回执号") or "")
    if existing_no:
        existing = find_receipt(existing_no)
        if existing:
            return existing, None

    with store.edit(RECEIPT_MODULE):
        rows = store.rows(RECEIPT_MODULE)
        existing = next(
            (
                row for row in rows
                if int(row.get("归档档案ID", 0) or 0) == int(entry.get("id", 0))
            ),
            None,
        )
        if existing is None:
            # 同一个报告版本即使被另立归档记录，也只能有一份备份回执。
            existing = next(
                (
                    row for row in rows
                    if int(row.get("报告记录ID", 0) or 0)
                    == int(entry.get("归档报告ID", 0) or 0)
                    and str(row.get("报告版本", ""))
                    == str(entry.get("报告版本", ""))
                ),
                None,
            )
        if existing:
            entry["备份回执号"] = existing["回执号"]
            entry["备份时间"] = existing.get("备份时间", "")
            entry["归档状态"] = "已备份"
            return existing, None

        receipt_id = next_id(rows)
        receipt = {
            "id": receipt_id,
            "回执号": f"RCPT-{receipt_id:04d}",
            "归档档案ID": int(entry.get("id", 0)),
            "归档对象": entry.get("归档对象", ""),
            "报告编号": entry.get("归档对象", ""),
            "报告版本": entry.get("报告版本", ""),
            "报告记录ID": int(entry.get("归档报告ID", 0) or 0),
            "归档凭据": entry.get("归档凭据", ""),
            "章节原文": entry.get("归档章节原文", ""),
            "章节清单": list(entry.get("章节清单") or []),
            "归档报告快照": dict(entry.get("归档报告快照") or {}),
            "归档类型": entry.get("归档类型", ""),
            "数据量": entry.get("数据量", ""),
            "备份时间": now_text(),
            "备份状态": "已备份",
        }
        rows.append(receipt)
        entry["备份回执号"] = receipt["回执号"]
        entry["备份时间"] = receipt["备份时间"]
        entry["归档状态"] = "已备份"
        return receipt, None


# ---------------------------------------------------------------------------
# 查询视图
# ---------------------------------------------------------------------------

def archive_detail(entry_id: int) -> dict[str, Any] | None:
    entry = store.find("data_archive", entry_id)
    if entry is None:
        return None
    report_no = str(entry.get("归档对象", ""))
    rows = report_rows(report_no)
    resolved, missing = select_report_for_archive(entry)
    receipts = receipts_for(report_no)
    requests = [
        row for row in restore_rows()
        if str(row.get("归档对象", "")) == report_no
        or str(row.get("报告编号", "")) == report_no
    ]
    archived_snapshot = entry.get("归档报告快照") or {}
    completed = [
        row for row in requests if row.get("状态") == RESTORE_DONE
    ]
    last_restore = max(
        completed, key=lambda row: int(row.get("id", 0)), default=None
    )
    return {
        "archive": entry,
        "report": resolved,
        "published_version": report_version(current_published(report_no)),
        "archived_report": archived_snapshot,
        "archived_version": entry.get("报告版本", ""),
        "backup_receipts": receipts,
        "restore_requests": requests,
        # 档案员在备份侧可直接看到原恢复最后实际恢复了哪一份。
        "last_restore_no": (last_restore or {}).get("恢复号"),
        "last_restored_version": (last_restore or {}).get("实际恢复版本", ""),
        "last_restored_receipt": (last_restore or {}).get("实际恢复自回执", ""),
        "missing_confirmations": missing,
        # 兼容不同调用方的字段习惯
        "missing": missing,
        "can_confirm": not missing and str(entry.get("status", "")) == "待归档",
        "can_backup": str(entry.get("status", "")) in ("已归档", "已备份"),
    }


def receipt_detail(receipt_no: str) -> dict[str, Any] | None:
    receipt = find_receipt(receipt_no)
    if receipt is None:
        return None
    report_id = receipt.get("报告记录ID")
    report = next(
        (
            row for row in store.rows("survey_report")
            if int(row.get("id", 0)) == int(report_id or 0)
        ),
        None,
    )
    requests = [
        row for row in restore_rows()
        if str(row.get("备份回执号", "")) == str(receipt_no)
        or str(row.get("实际恢复自回执", "")) == str(receipt_no)
    ]
    drafts = [
        row for row in store.rows("survey_report")
        if str(row.get("关联备份回执", "")) == str(receipt_no)
    ]
    requests = [
        dict(row) | {"draft": _draft_for_request(row)}
        for row in requests
    ]
    return {
        "receipt": receipt,
        "report": report,
        "report_version": receipt.get("报告版本", ""),
        "chapters": receipt.get("章节清单", []),
        "archived_snapshot": receipt.get("归档报告快照", {}),
        "restore_requests": requests,
        "restore_drafts": drafts,
    }


def report_detail(report_id: int, restore_no: str | None = None) -> dict[str, Any] | None:
    entry = store.find("survey_report", report_id)
    if entry is None:
        return None
    report_no = str(entry.get("报告编号", ""))
    receipts = receipts_for(report_no)
    drafts = [
        row for row in store.rows("survey_report")
        if str(row.get("关联报告编号", "")) == report_no
        and row.get("草稿类型") == "恢复待校核稿"
    ]
    if restore_no:
        # 兼容请求编号 REQ-1 与恢复号 RSTR-0001 两种写法。
        request = find_restore(restore_no)
        restore_key = str(request.get("恢复号", restore_no)) if request else str(restore_no)
        drafts = [
            row for row in drafts
            if str(row.get("关联恢复号", "")) == restore_key
        ]
    source_report = None
    receipt = None
    related_restore = None
    if entry.get("草稿类型") == "恢复待校核稿":
        source_id = entry.get("关联发布报告ID")
        source_report = next(
            (
                row for row in store.rows("survey_report")
                if int(row.get("id", 0)) == int(source_id or 0)
            ),
            None,
        )
        receipt = find_receipt(str(entry.get("关联备份回执", "")))
        related_restore = next(
            (
                row for row in restore_rows()
                if str(row.get("草稿ID", "")) == str(entry.get("id", ""))
            ),
            None,
        )
    current = current_published(report_no)
    return {
        "report": entry,
        "published_report": current,
        "published_version": report_version(current),
        "backup_receipts": receipts,
        "restore_drafts": drafts,
        "source_report": source_report,
        "receipt": receipt,
        "restore_request": related_restore,
        "versions": [
            {
                "id": row.get("id"),
                "版本号": report_version(row),
                "status": row.get("status"),
                "草稿类型": row.get("草稿类型", ""),
            }
            for row in report_rows(report_no)
        ],
    }


# ---------------------------------------------------------------------------
# 远端恢复
# ---------------------------------------------------------------------------

def _normalize_request(payload: dict[str, Any]) -> dict[str, Any]:
    def pick(*keys: str) -> Any:
        for key in keys:
            value = payload.get(key)
            if value not in (None, ""):
                return value
        return ""

    return {
        "归档对象": str(pick("归档对象", "报告编号", "report_no", "report")),
        "报告版本": str(pick("报告版本", "版本号", "version")),
        "备份回执号": str(pick("备份回执号", "回执号", "receipt_no", "receipt")),
        "请求编号": str(pick("请求编号", "恢复号", "request_no", "restore_no")),
        "归档档案ID": pick("归档档案ID", "archive_id", "id"),
        "备注": str(pick("备注说明", "remark", "note")),
    }


def _resolve_archive(req: dict[str, Any]) -> None:
    """从归档记录补全报告编号 / 版本 / 回执。"""
    entry_id = req.get("归档档案ID")
    if not entry_id:
        return
    entry = store.find("data_archive", int(entry_id))
    if entry is None:
        return
    req["归档对象"] = req["归档对象"] or str(entry.get("归档对象", ""))
    req["报告版本"] = req["报告版本"] or str(entry.get("报告版本", ""))
    req["备份回执号"] = req["备份回执号"] or str(entry.get("备份回执号", ""))


def _find_existing_request(req: dict[str, Any]) -> dict[str, Any] | None:
    rows = restore_rows()
    if req.get("请求编号"):
        found = next(
            (
                row for row in rows
                if str(row.get("请求编号", "")) == req["请求编号"]
                or str(row.get("恢复号", "")) == req["请求编号"]
            ),
            None,
        )
        if found:
            return found
    if req.get("备份回执号"):
        same_receipt = [
            row for row in rows
            if str(row.get("备份回执号", "")) == req["备份回执号"]
            and str(row.get("报告编号", "")) == req["归档对象"]
        ]
        if same_receipt:
            return same_receipt[-1]
    same_version = [
        row for row in rows
        if str(row.get("报告编号", "")) == req["归档对象"]
        and str(row.get("报告版本", "")) == req["报告版本"]
        and (
            not req.get("备份回执号")
            or not row.get("备份回执号")
            or str(row.get("备份回执号", "")) == req["备份回执号"]
        )
    ]
    if same_version:
        return same_version[-1]
    return None


def _available_receipt(req: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    """按请求绑定的版本找备份回执；绝不切到同号的另一版。"""
    report_no = req.get("归档对象", "")
    receipt_no = req.get("备份回执号", "")
    version = req.get("报告版本", "")
    if receipt_no:
        receipt = find_receipt(receipt_no)
        if receipt is None:
            return None, ["备份"]
        if report_no and str(receipt.get("报告编号", "")) != str(report_no):
            return None, ["备份"]
        if version and str(receipt.get("报告版本", "")) != version:
            return None, ["该版本备份"]
        req["归档对象"] = str(receipt.get("报告编号", ""))
        req["报告版本"] = str(receipt.get("报告版本", ""))
        return receipt, []

    matching = [
        row for row in receipts_for(report_no)
        if not version or str(row.get("报告版本", "")) == version
    ]
    if not matching:
        if not report_no:
            return None, ["接件"]
        return None, ["备份"]
    if not version:
        if len({str(row.get("报告版本", "")) for row in matching}) > 1:
            # 同号多版都有备份：不能猜，必须由调用方指定版本或回执。
            return None, ["报告版本"]
        matching.sort(key=lambda row: int(row.get("id", 0)))
        version = str(matching[-1].get("报告版本", ""))
    matching.sort(key=lambda row: int(row.get("id", 0)))
    receipt = matching[-1]
    req["报告版本"] = str(receipt.get("报告版本", ""))
    req["备份回执号"] = str(receipt.get("回执号", ""))
    return receipt, []


def _archive_confirmed(report_no: str, version: str, receipt: dict[str, Any]) -> bool:
    archive_id = receipt.get("归档档案ID")
    entry = store.find("data_archive", int(archive_id or 0))
    if entry is None:
        return False
    if str(entry.get("归档对象", "")) != str(report_no):
        return False
    if str(entry.get("报告版本", "")) != str(version):
        return False
    return bool(entry.get("归档报告ID") and entry.get("归档凭据"))


def _source_report(receipt: dict[str, Any]) -> dict[str, Any] | None:
    report_id = receipt.get("报告记录ID")
    source = next(
        (
            row for row in store.rows("survey_report")
            if int(row.get("id", 0)) == int(report_id or 0)
        ),
        None,
    )
    if source is not None:
        return source
    return current_published(str(receipt.get("报告编号", "")))


def _write_draft(
    request_row: dict[str, Any], receipt: dict[str, Any]
) -> dict[str, Any]:
    source = _source_report(receipt)
    with store.edit("survey_report"):
        rows = store.rows("survey_report")
        existing = next(
            (
                row for row in rows
                if str(row.get("关联恢复号", "")) == str(request_row.get("恢复号", ""))
                and row.get("草稿类型") == "恢复待校核稿"
            ),
            None,
        )
        if existing:
            return existing

        chapters = chapter_text(receipt.get("章节清单", []))
        draft = {
            "id": next_id(rows),
            "status": "待校核",
            "pending": True,
            "abnormal": False,
            "报告编号": receipt.get("报告编号", request_row.get("归档对象", "")),
            "所属项目": (source or {}).get("所属项目", ""),
            "报告章节": chapters,
            "编写人": (source or {}).get("编写人", ""),
            "校核人": "",
            "审定人": "",
            "报告状态": "待校核",
            "备注说明": f"由远端恢复 {request_row.get('恢复号', '')} 按备份回执 "
                        f"{receipt.get('回执号', '')} 生成",
            "版本号": f"恢复稿-{receipt.get('报告版本', '')}",
            "草稿类型": "恢复待校核稿",
            "关联恢复号": request_row.get("恢复号", ""),
            "关联发布报告ID": int((source or {}).get("id", 0) or receipt.get("报告记录ID", 0) or 0),
            "关联报告编号": receipt.get("报告编号", ""),
            "关联报告版本": receipt.get("报告版本", ""),
            "关联备份回执": receipt.get("回执号", ""),
            "关联归档凭据": receipt.get("归档凭据", ""),
            "章节清单": list(receipt.get("章节清单", [])),
            "恢复时间": now_text(),
        }
        rows.append(draft)
        return draft


def _resume(request_row: dict[str, Any]) -> dict[str, Any]:
    """按请求已绑定的版本重新核材料；材料齐备才写成待校核稿。"""
    req = {
        "归档对象": request_row.get("报告编号", ""),
        "报告版本": request_row.get("报告版本", ""),
        "备份回执号": request_row.get("备份回执号", ""),
    }
    receipt, missing = _available_receipt(req)
    request_row["缺料"] = missing
    if receipt is None:
        request_row["状态"] = RESTORE_PENDING
        request_row["更新时间"] = now_text()
        return request_row
    if not _archive_confirmed(
        str(receipt.get("报告编号", "")),
        str(receipt.get("报告版本", "")),
        receipt,
    ):
        request_row["缺料"] = ["归档"]
        request_row["状态"] = RESTORE_PENDING
        request_row["更新时间"] = now_text()
        return request_row

    request_row["报告版本"] = str(receipt.get("报告版本", ""))
    request_row["备份回执号"] = str(receipt.get("回执号", ""))
    request_row["实际恢复自回执"] = str(receipt.get("回执号", ""))
    request_row["实际恢复版本"] = str(receipt.get("报告版本", ""))
    request_row["归档档案ID"] = receipt.get("归档档案ID")
    request_row["缺料"] = []

    draft = _write_draft(request_row, receipt)
    request_row["草稿ID"] = draft.get("id")
    request_row["恢复章节"] = list(receipt.get("章节清单", []))
    # 只有草稿真实落成“待校核”才算恢复完毕。
    draft_status = str(draft.get("status", ""))
    if draft_status == "待校核" and not draft.get("abnormal"):
        request_row["状态"] = RESTORE_DONE
    else:
        request_row["状态"] = "恢复中"
    request_row["更新时间"] = now_text()
    return request_row


def create_restore(payload: dict[str, Any]) -> dict[str, Any]:
    """远端恢复入口：据实际备份生成待校核稿；同请求幂等。"""
    req = _normalize_request(payload)
    _resolve_archive(req)
    receipt, missing_hint = _available_receipt(req)
    if receipt is not None:
        req["报告版本"] = str(receipt.get("报告版本", ""))
        req["备份回执号"] = str(receipt.get("回执号", ""))

    existing = _find_existing_request(req)
    if existing is not None:
        with store.edit(RESTORE_MODULE):
            resumed = _resume(existing)
        return _result(resumed, "恢复请求已受理，返回原恢复结果")

    with store.edit(RESTORE_MODULE):
        rows = store.rows(RESTORE_MODULE)
        request_id = next_id(rows)
        request_row = {
            "id": request_id,
            "恢复号": f"RSTR-{request_id:04d}",
            "请求编号": req["请求编号"] or f"RSTR-{request_id:04d}",
            "归档对象": req["归档对象"],
            "报告编号": req["归档对象"],
            "报告版本": req["报告版本"],
            "备份回执号": req["备份回执号"],
            "状态": RESTORE_PENDING,
            "缺料": missing_hint,
            "备注": req["备注"],
            "创建时间": now_text(),
            "更新时间": now_text(),
            "归档档案ID": req.get("归档档案ID") or "",
        }
        rows.append(request_row)
        resumed = _resume(request_row)
        message = (
            "恢复请求已受理" if resumed.get("状态") == RESTORE_DONE
            else "恢复请求待材料，暂不能生成待校核稿"
        )
        return _result(resumed, message)


def _draft_for_request(request_row: dict[str, Any]) -> dict[str, Any] | None:
    draft_id = request_row.get("草稿ID")
    if not draft_id:
        return None
    return next(
        (
            row for row in store.rows("survey_report")
            if int(row.get("id", 0)) == int(draft_id)
        ),
        None,
    )


def _result(request_row: dict[str, Any], message: str) -> dict[str, Any]:
    return dict(request_row) | {
        "draft": _draft_for_request(request_row),
        "receipt": find_receipt(str(request_row.get("实际恢复自回执", ""))),
        "message": message,
    }


def resume_restore(row: dict[str, Any]) -> dict[str, Any]:
    """补办材料后从原恢复继续；只认原请求绑定的版本。"""
    with store.edit(RESTORE_MODULE):
        resumed = _resume(row)
        message = (
            "原恢复请求已按绑定的备份回执生成待校核稿"
            if resumed.get("状态") == RESTORE_DONE
            else "原恢复请求仍待材料，未生成待校核稿"
        )
        return _result(resumed, message)


def restore_detail(restore_no: str) -> dict[str, Any] | None:
    row = find_restore(restore_no)
    if row is None:
        return None
    return {
        "restore_request": row,
        "draft": _draft_for_request(row),
        "receipt": find_receipt(str(row.get("实际恢复自回执", ""))),
    }
