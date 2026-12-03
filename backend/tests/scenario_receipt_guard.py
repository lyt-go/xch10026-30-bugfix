"""补充场景：重复备份只受理一次、归档证据不可被同号更正版替换、未知版本不串号。"""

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

    def publish(no, chapters):
        rid = client.post("/api/survey_report", json={"values": {
            "报告编号": no, "所属项目": f"项目{no}", "报告章节": chapters,
            "编写人": "甲", "校核人": "乙", "审定人": "丙"}}).json()["entry"]["id"]
        for action in ("提交校核", "审定通过", "批准发布"):
            client.post(f"/api/survey_report/{rid}/actions", json={"action": action})
        return rid

    client.post("/api/project_register", json={"values": {
        "项目编号": "PROJ-B71", "项目名称": "项目B71", "工程地点": "现场"}})
    v1 = publish("B71", "初章一、初章二")
    qc = client.post("/api/quality_check", json={"values": {
        "审查对象": "B71", "审查类型": "归档审查", "审查标准": "规范"}})
    client.post(f"/api/quality_check/{qc.json()['entry']['id']}/actions",
                json={"action": "签署意见"})

    arc = client.post("/api/data_archive", json={"values": {
        "归档对象": "B71", "归档类型": "电子", "数据量": "3MB"}}).json()["entry"]["id"]
    client.post(f"/api/data_archive/{arc}/actions", json={"action": "确认归档"})
    r1 = client.post(f"/api/data_archive/{arc}/actions", json={"action": "执行备份"})
    receipt1 = r1.json()["entry"]["备份回执号"]
    check(r1.json()["ok"], "first backup accepted", r1.json())

    # 重复发送原备份申请：同一次受理，不产生第二条回执
    r2 = client.post(f"/api/data_archive/{arc}/actions", json={"action": "执行备份"})
    check(r2.json()["entry"]["备份回执号"] == receipt1, "repeat backup same receipt", r2.json())
    receipts = client.get("/api/backup_receipt?size=200").json()
    check(receipts["total"] == 1, "only one receipt row", receipts)

    # 同号更正版发布后，不能再给已备份的初版换证据
    v2 = publish("B71", "改后一、改后二")
    with store.edit("survey_report"):
        old = next(row for row in store.rows("survey_report") if row["id"] == v1)
        old["报告章节"] = "被同号更正版覆盖"
    detail = client.get(f"/api/receipts/{receipt1}").json()
    check(detail["report_version"] == "初版", "receipt still initial version", detail)
    check(detail["receipt"]["报告记录ID"] == v1, "receipt still original id", detail)
    check(detail["archived_snapshot"]["报告章节"] == "初章一、初章二",
          "receipt keeps original chapters", detail)

    # 已备份的归档再次执行备份仍指向原回执，不会改指新版
    r3 = client.post(f"/api/data_archive/{arc}/actions", json={"action": "执行备份"})
    check(r3.json()["entry"]["备份回执号"] == receipt1, "archived entry stays on original receipt", r3.json())

    # 未归档/未备份的版本预先发起恢复 -> 待材料；材料到位后从原恢复继续
    client.post("/api/project_register", json={"values": {
        "项目编号": "PROJ-B72", "项目名称": "项目B72", "工程地点": "现场"}})
    v3 = publish("B72", "新章")
    r = client.post("/api/restores", json={"values": {
        "归档对象": "B72", "报告版本": "初版", "请求编号": "REQ-B72"}})
    e = r.json()["entry"]
    check(e["状态"] == "待材料" and e["draft"] is None, "premature restore pending", e)

    arc2 = client.post("/api/data_archive", json={"values": {
        "归档对象": "B72", "归档类型": "电子", "数据量": "2MB"}}).json()["entry"]["id"]
    qc2 = client.post("/api/quality_check", json={"values": {
        "审查对象": "B72", "审查类型": "归档审查", "审查标准": "规范"}})
    client.post(f"/api/quality_check/{qc2.json()['entry']['id']}/actions",
                json={"action": "签署意见"})
    client.post(f"/api/data_archive/{arc2}/actions", json={"action": "确认归档"})
    r = client.post(f"/api/data_archive/{arc2}/actions", json={"action": "执行备份"})
    receipt2 = r.json()["entry"]["备份回执号"]
    resumed = client.post("/api/restores/REQ-B72/resume").json()["entry"]
    check(resumed["状态"] == "已恢复", "resume after materials", resumed)
    check(resumed["实际恢复自回执"] == receipt2, "resume bound to own receipt", resumed)
    check(resumed["draft"]["关联发布报告ID"] == v3, "resume draft links own source", resumed)

    # 明确指定不存在的版本：不得改用同号已备份版本
    r = client.post("/api/restores", json={"values": {
        "归档对象": "B72", "报告版本": "修订9版", "请求编号": "REQ-BAD"}})
    e = r.json()["entry"]
    check(e["状态"] == "待材料" and e["draft"] is None, "unknown version not substituted", e)

    # 同一请求编号重投，即使换了别的回执，也返回原请求的结果
    r = client.post("/api/restores", json={"values": {
        "请求编号": "REQ-B72", "备份回执号": receipt1}})
    e = r.json()["entry"]
    check(e["恢复号"] == resumed["恢复号"], "same request number returns same request", e)
    check(e["实际恢复自回执"] == receipt2, "same request keeps its own receipt", e)

    print("\nFAILURES:", fail)
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
