"""追加场景：断线重连、待归档缺接件、只按回执的恢复。"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("WORKBENCH_DB", tempfile.mktemp(suffix=".sqlite3"))

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.store import store  # noqa: E402


def main():
    client = TestClient(app)
    fail = []

    def check(cond, label, extra=""):
        print(("PASS " if cond else "FAIL ") + label + ((" :: " + str(extra)) if not cond else ""))
        if not cond:
            fail.append(label)

    def setup_project(no, chapters):
        client.post("/api/project_register", json={"values": {
            "项目编号": f"PROJ-{no}", "项目名称": f"项目{no}", "工程地点": "现场"}})
        rep = client.post("/api/survey_report", json={"values": {
            "报告编号": no, "所属项目": f"项目{no}", "报告章节": chapters,
            "编写人": "甲", "校核人": "乙", "审定人": "丙"}})
        rid = rep.json()["entry"]["id"]
        qc = client.post("/api/quality_check", json={"values": {
            "审查对象": no, "审查类型": "归档审查", "审查标准": "规范"}})
        client.post(f"/api/quality_check/{qc.json()['entry']['id']}/actions",
                    json={"action": "签署意见"})
        for action in ("提交校核", "审定通过", "批准发布"):
            client.post(f"/api/survey_report/{rid}/actions", json={"action": action})
        return rid

    def archive_and_backup(no, size="1MB"):
        arc = client.post("/api/data_archive", json={"values": {
            "归档对象": no, "归档类型": "电子", "数据量": size}})
        aid = arc.json()["entry"]["id"]
        client.post(f"/api/data_archive/{aid}/actions", json={"action": "确认归档"})
        r = client.post(f"/api/data_archive/{aid}/actions", json={"action": "执行备份"})
        return aid, r.json()["entry"].get("备份回执号")

    # ---- A. 断线场景：草稿已落盘但响应丢失，重连后按恢复号重投 ----
    rid = setup_project("B61", "一、二、三")
    aid, receipt = archive_and_backup("B61")
    # 模拟“档案员还没收到恢复响应时断开”：恢复已写入草稿
    r = client.post("/api/restores", json={"values": {
        "归档对象": "B61", "备份回执号": receipt, "请求编号": "REQ-DROP"}})
    e = r.json()["entry"]
    restore_no = e["恢复号"]
    first_draft = e["草稿ID"]
    check(r.json()["ok"] and first_draft, "dropped response draft persisted", e)

    # 重连：在备份详情里找到原恢复号，再提交同一请求
    rd = client.get(f"/api/receipts/{receipt}").json()
    found = [row for row in rd["restore_requests"] if row["恢复号"] == restore_no]
    check(len(found) == 1, "receipt detail exposes restore number", rd)
    r = client.post("/api/restores", json={"values": {
        "恢复号": restore_no, "请求编号": "REQ-DROP"}})
    e2 = r.json()["entry"]
    check(e2["草稿ID"] == first_draft, "resubmit same request same draft", e2)
    drafts = client.get(f"/api/reports/{rid}/detail?restore_no=REQ-DROP").json()["restore_drafts"]
    check(len(drafts) == 1, "report detail still one draft", drafts)

    # ---- B. 待归档：缺接件（报告不存在） ----
    arc = client.post("/api/data_archive", json={"values": {
        "归档对象": "B62", "归档类型": "电子", "数据量": "1MB"}})
    aid2 = arc.json()["entry"]["id"]
    detail = client.get(f"/api/archives/{aid2}").json()
    check(detail["missing_confirmations"] == ["接件"], "missing receipt listed", detail)
    r = client.post(f"/api/data_archive/{aid2}/actions", json={"action": "确认归档"})
    check(not r.json()["ok"], "confirm blocked without report", r.json())
    # 未完成确认归档不能获得已备份结论
    r = client.post(f"/api/data_archive/{aid2}/actions", json={"action": "执行备份"})
    check(not r.json()["ok"], "backup blocked without archive", r.json())
    check(client.get(f"/api/data_archive/{aid2}").json()["status"] == "待归档",
          "no 已备份 conclusion", client.get(f"/api/data_archive/{aid2}").json())

    # ---- C. 只凭回执恢复；回执与版本不符要拒绝 ----
    rid3 = setup_project("B63", "甲、乙")
    aid3, receipt3 = archive_and_backup("B63")
    r = client.post("/api/restores", json={"values": {
        "备份回执号": receipt3, "请求编号": "REQ-R"}})
    e3 = r.json()["entry"]
    check(r.json()["ok"], "restore by receipt alone", r.json())
    check(e3["draft"]["报告章节"] == "甲、乙", "restore chapters from receipt", e3)
    check(e3["draft"]["关联发布报告ID"] == rid3, "restore draft keeps relation", e3)
    # 重复提交同一回执 -> 复用草稿
    r = client.post("/api/restores", json={"values": {"备份回执号": receipt3}})
    check(r.json()["entry"]["草稿ID"] == e3["草稿ID"], "receipt repeat idempotent", r.json())

    # 用不存在的回执 -> 待材料，不生成草稿
    r = client.post("/api/restores", json={"values": {
        "归档对象": "B63", "备份回执号": "RCPT-9999", "请求编号": "REQ-NONE"}})
    check(not r.json()["ok"] and r.json()["entry"]["draft"] is None,
          "unknown receipt pending", r.json())

    # ---- D. 归档详情可查已备份后的回执与归档过的版本 ----
    detail3 = client.get(f"/api/archives/{aid3}").json()
    check(detail3["archived_version"] == "初版", "archive shows archived version", detail3)
    check(any(r["回执号"] == receipt3 for r in detail3["backup_receipts"]),
          "archive shows its receipt", detail3)

    # ---- E. 借阅不改变已备份事实 ----
    client.post(f"/api/data_archive/{aid3}/actions", json={"action": "借阅登记"})
    row = client.get(f"/api/data_archive/{aid3}").json()
    check(row["status"] == "已借阅" and row["备份回执号"] == receipt3, "borrow keeps receipt", row)

    # ---- F. 备份回执复查原件：原文快照不受后续改动影响 ----
    with store.edit("survey_report"):
        source = next(row for row in store.rows("survey_report") if row["id"] == rid3)
        source["报告章节"] = "已被改写"
    rd3 = client.get(f"/api/receipts/{receipt3}").json()
    check(rd3["archived_snapshot"]["报告章节"] == "甲、乙", "receipt rechecks original", rd3)
    check(rd3["chapters"] == ["甲", "乙"], "receipt chapters immutable", rd3)

    print("\nFAILURES:", fail)
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
