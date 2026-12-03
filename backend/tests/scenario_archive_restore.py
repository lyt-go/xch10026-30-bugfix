"""端到端场景验证：归档 → 备份 → 远端恢复 → 换件备份。"""
import os
import tempfile
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

db = tempfile.mktemp(suffix=".sqlite3")
os.environ["WORKBENCH_DB"] = db

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402


def main():
    client = TestClient(app)
    fail = []

    def check(cond, label, extra=""):
        print(("PASS " if cond else "FAIL ") + label + ((" :: " + str(extra)) if not cond else ""))
        if not cond:
            fail.append(label)

    # 准备：B51 初版（已发布），质量审查通过
    client.post("/api/project_register", json={"values": {
        "项目编号": "PROJ-B51", "项目名称": "项目B51", "工程地点": "现场"}})
    rep = client.post("/api/survey_report", json={"values": {
        "报告编号": "B51", "所属项目": "项目B51", "报告章节": "第一章、第二章、第三章",
        "编写人": "甲", "校核人": "乙", "审定人": "丙"}})
    rep_id = rep.json()["entry"]["id"]
    qc = client.post("/api/quality_check", json={"values": {
        "审查对象": "B51", "审查类型": "归档审查", "审查标准": "规范"}})
    qc_id = qc.json()["entry"]["id"]
    client.post(f"/api/quality_check/{qc_id}/actions", json={"action": "签署意见"})

    for action in ("提交校核", "审定通过", "批准发布"):
        r = client.post(f"/api/survey_report/{rep_id}/actions", json={"action": action})
        print("  publish", action, r.json().get("ok"), r.json().get("message"))
    assert client.get(f"/api/survey_report/{rep_id}").json()["status"] == "已发布"

    # 归档记录（待归档）
    arc = client.post("/api/data_archive", json={"values": {
        "归档对象": "B51", "归档类型": "电子", "数据量": "10MB"}})
    arc_id = arc.json()["entry"]["id"]

    # 1) 待归档直接执行备份：必须失败，状态不变
    r = client.post(f"/api/data_archive/{arc_id}/actions", json={"action": "执行备份"})
    check(not r.json()["ok"], "backup before archive rejected", r.json())
    row = client.get(f"/api/data_archive/{arc_id}").json()
    check(row["status"] == "待归档", "status stays 待归档", row)

    # 2) 归档详情：待归档列出缺签审/接件
    detail = client.get(f"/api/archives/{arc_id}").json()
    check(detail["missing_confirmations"] == [], "published report can be confirmed", detail)
    check(detail["published_version"] == "初版", "published version is 初版", detail)

    # 3) 确认归档 -> 已归档，锁定初版与凭据
    r = client.post(f"/api/data_archive/{arc_id}/actions", json={"action": "确认归档"})
    check(r.json()["ok"], "confirm archive ok", r.json())
    detail = client.get(f"/api/archives/{arc_id}").json()
    check(detail["archive"]["报告版本"] == "初版", "archived version 初版", detail)
    check(detail["archive"]["归档凭据"], "credential stored", detail)

    # 4) 执行备份 -> 生成回执
    r = client.post(f"/api/data_archive/{arc_id}/actions", json={"action": "执行备份"})
    receipt_no = r.json()["entry"].get("备份回执号")
    check(r.json()["ok"] and receipt_no, "backup ok with receipt", r.json())
    row = client.get(f"/api/data_archive/{arc_id}").json()
    check(row["status"] == "已备份", "status 已备份", row)

    # 5) 回执可查，且指向初版真实归档
    rd = client.get(f"/api/receipts/{receipt_no}").json()
    check(rd["report_version"] == "初版", "receipt version 初版", rd)
    check(rd["receipt"]["报告记录ID"] == rep_id, "receipt points to original report", rd)
    check(rd["chapters"] == ["第一章", "第二章", "第三章"], "receipt chapters", rd)

    # 6) 重启幂等：重复执行备份只一次受理
    r2 = client.post(f"/api/data_archive/{arc_id}/actions", json={"action": "执行备份"})
    check(r2.json()["entry"].get("备份回执号") == receipt_no, "idempotent backup", r2.json())
    check(len(client.get("/api/receipts").json()["items"]) == 1, "one receipt only")

    # 7) 远端恢复：初版
    before = len(client.get(f"/api/survey_report?size=200").json()["items"])
    r = client.post("/api/restores", json={"values": {
        "归档对象": "B51", "报告版本": "初版", "备份回执号": receipt_no,
        "请求编号": "REQ-1"}})
    check(r.json()["ok"], "restore ok", r.json())
    entry = r.json()["entry"]
    draft_id = entry["草稿ID"]
    check(entry["状态"] == "已恢复", "restore state 已恢复", entry)
    check(entry["draft"]["报告章节"] == "第一章、第二章、第三章", "draft chapters initial", entry)
    check(entry["draft"]["关联发布报告ID"] == rep_id, "draft links original report", entry)
    after = len(client.get(f"/api/survey_report?size=200").json()["items"])
    check(after == before + 1, "exactly one draft created", (before, after))

    # 8) 重发同一请求：不复制草稿
    r = client.post("/api/restores", json={"values": {
        "归档对象": "B51", "报告版本": "初版", "备份回执号": receipt_no,
        "请求编号": "REQ-1"}})
    check(r.json()["entry"]["草稿ID"] == draft_id, "resend returns same draft", r.json())
    after2 = len(client.get(f"/api/survey_report?size=200").json()["items"])
    check(after2 == after, "no duplicate draft", (after, after2))

    # 9) 报告详情按原恢复请求查草稿
    rd = client.get(f"/api/reports/{draft_id}/detail?restore_no=REQ-1").json()
    check(len(rd["restore_drafts"]) == 1, "report detail finds draft by restore", rd)
    check(rd["source_report"]["id"] == rep_id, "draft source is published report", rd)

    # 10) 同号新版完成签审并发布（B51-2）
    rep2 = client.post("/api/survey_report", json={"values": {
        "报告编号": "B51", "所属项目": "项目B51", "报告章节": "第四章、第五章",
        "编写人": "甲", "校核人": "乙", "审定人": "丙"}})
    rep2_id = rep2.json()["entry"]["id"]
    check(client.get(f"/api/survey_report/{rep2_id}").json().get("版本号") == "修订1版", "new version label")
    for action in ("提交校核", "审定通过", "批准发布"):
        r = client.post(f"/api/survey_report/{rep2_id}/actions", json={"action": action})
    print("  publish v2", r.json())

    # 11) 新版归档 + 换件备份
    arc2 = client.post("/api/data_archive", json={"values": {
        "归档对象": "B51", "归档类型": "电子", "数据量": "12MB"}})
    arc2_id = arc2.json()["entry"]["id"]
    client.post(f"/api/data_archive/{arc2_id}/actions", json={"action": "确认归档"})
    detail2 = client.get(f"/api/archives/{arc2_id}").json()
    check(detail2["archive"]["报告版本"] == "修订1版", "second archive locks new version", detail2)
    r = client.post(f"/api/data_archive/{arc2_id}/actions", json={"action": "执行备份"})
    receipt2 = r.json()["entry"]["备份回执号"]
    check(receipt2 and receipt2 != receipt_no, "new receipt for new version", r.json())

    # 12) 原备份回执仍指向初版（不被替换）
    rd1 = client.get(f"/api/receipts/{receipt_no}").json()
    check(rd1["report_version"] == "初版" and rd1["receipt"]["报告记录ID"] == rep_id,
          "old receipt preserved", rd1)
    rd2 = client.get(f"/api/receipts/{receipt2}").json()
    check(rd2["report_version"] == "修订1版" and rd2["receipt"]["报告记录ID"] == rep2_id,
          "new receipt points to new version", rd2)

    # 13) 初版若在备份后补改章节，回执仍能复查原件
    check(rd1["archived_snapshot"]["报告章节"] == "第一章、第二章、第三章", "receipt snapshot immutable", rd1)

    # 14) 新备份完成后重投远端原恢复：仍返回初版草稿
    r = client.post("/api/restores", json={"values": {
        "归档对象": "B51", "报告版本": "初版", "备份回执号": receipt_no,
        "请求编号": "REQ-1"}})
    e = r.json()["entry"]
    check(e["草稿ID"] == draft_id, "original restore still returns initial draft", e)
    check(e["draft"]["报告章节"] == "第一章、第二章、第三章", "initial chapters retained", e)
    check(e["实际恢复自回执"] == receipt_no, "original restore bound to initial receipt", e)

    # 15) 凭新回执发起另一笔恢复
    r = client.post("/api/restores", json={"values": {
        "归档对象": "B51", "报告版本": "修订1版", "备份回执号": receipt2,
        "请求编号": "REQ-2"}})
    e2 = r.json()["entry"]
    check(e2["草稿ID"] != draft_id, "second restore is separate draft", e2)
    check(e2["draft"]["报告章节"] == "第四章、第五章", "second draft chapters new version", e2)
    check(e2["实际恢复自回执"] == receipt2, "second restore bound to new receipt", e2)
    check(e2["draft"]["关联发布报告ID"] == rep2_id, "second draft links v2 report", e2)

    # 16) 预先发起未备份版本的恢复 -> 待材料，随后补办后继续
    client.post("/api/project_register", json={"values": {
        "项目编号": "PROJ-B52", "项目名称": "项目B52", "工程地点": "现场"}})
    rep3 = client.post("/api/survey_report", json={"values": {
        "报告编号": "B52", "所属项目": "项目B52", "报告章节": "第六章",
        "编写人": "甲", "校核人": "乙", "审定人": "丙"}})
    rep3_id = rep3.json()["entry"]["id"]
    qc3 = client.post("/api/quality_check", json={"values": {
        "审查对象": "B52", "审查类型": "归档审查", "审查标准": "规范"}})
    client.post(f"/api/quality_check/{qc3.json()['entry']['id']}/actions",
                json={"action": "签署意见"})
    for action in ("提交校核", "审定通过", "批准发布"):
        client.post(f"/api/survey_report/{rep3_id}/actions", json={"action": action})
    r = client.post("/api/restores", json={"values": {
        "归档对象": "B52", "报告版本": "初版", "请求编号": "REQ-3"}})
    e3 = r.json()["entry"]
    check(e3["状态"] == "待材料", "restore before backup pending", e3)
    check(e3["draft"] is None, "no draft before backup", e3)
    check("备份" in (e3["缺料"] or []), "missing backup flagged", e3)

    arc3 = client.post("/api/data_archive", json={"values": {
        "归档对象": "B52", "归档类型": "电子", "数据量": "5MB"}})
    arc3_id = arc3.json()["entry"]["id"]
    client.post(f"/api/data_archive/{arc3_id}/actions", json={"action": "确认归档"})
    r = client.post(f"/api/data_archive/{arc3_id}/actions", json={"action": "执行备份"})
    receipt3 = r.json()["entry"].get("备份回执号")
    check(receipt3, "B52 backup ok", r.json())
    r = client.post("/api/restores/REQ-3/resume")
    e3b = r.json()["entry"]
    check(e3b["状态"] == "已恢复", "resume original request after backup", e3b)
    check(e3b["实际恢复自回执"] == receipt3, "resume uses own version receipt", e3b)

    # 17) 待归档却无签审的报告：列出缺签审
    client.post("/api/project_register", json={"values": {
        "项目编号": "PROJ-B53", "项目名称": "项目B53", "工程地点": "现场"}})
    rep4 = client.post("/api/survey_report", json={"values": {
        "报告编号": "B53", "所属项目": "项目B53", "报告章节": "第七章"}})
    rep4_id = rep4.json()["entry"]["id"]
    arc4 = client.post("/api/data_archive", json={"values": {
        "归档对象": "B53", "归档类型": "电子", "数据量": "1MB"}})
    arc4_id = arc4.json()["entry"]["id"]
    client.post(f"/api/quality_check", json={"values": {
        "审查对象": "B53", "审查类型": "归档审查", "审查标准": "规范"}})
    detail4 = client.get(f"/api/archives/{arc4_id}").json()
    check(detail4["missing_confirmations"] == ["签审"], "missing signoff listed", detail4)
    r = client.post(f"/api/data_archive/{arc4_id}/actions", json={"action": "确认归档"})
    check(not r.json()["ok"], "cannot confirm unpublished", r.json())
    check(client.get(f"/api/data_archive/{arc4_id}").json()["status"] == "待归档",
          "unconfirmed stays 待归档")

    print("\nFAILURES:", fail)
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
