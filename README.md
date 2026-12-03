# 岩土工程勘察数据管理系统

岩土工程师、钻探技师和试验员共同管理勘察钻孔数据，记录岩土样品试验结果，核验地层分层后按勘察规范编制报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 项目登记 | `project_register` | 勘察项目 | 项目编号、项目名称、工程地点 |
| 钻孔记录 | `borehole_record` | 钻孔档案 | 钻孔编号、所属项目、钻孔深度 |
| 地层划分 | `stratum_layer` | 地层记录 | 所属钻孔、层序编号、层底深度 |
| 土样采集 | `soil_sample` | 土样档案 | 样品编号、取样钻孔、取样深度 |
| 室内试验 | `lab_test` | 试验记录 | 试验编号、样品编号、试验项目 |
| 原位测试 | `in_situ_test` | 测试记录 | 测试编号、测试钻孔、测试类型 |
| 岩样鉴定 | `rock_sample` | 岩样档案 | 岩样编号、取样钻孔、岩石名称 |
| 水文观测 | `groundwater_obs` | 水文记录 | 钻孔编号、初见水位、稳定水位 |
| 钻探日志 | `drilling_log` | 钻探记录 | 钻孔编号、钻进回次、进尺深度 |
| 测绘布点 | `survey_point` | 测点档案 | 测点编号、所属项目、坐标X |
| 剖面图编绘 | `profile_section` | 剖面资料 | 剖面编号、所属项目、剖面起点 |
| 承载力分析 | `bearing_capacity` | 分析结果 | 分析对象、持力层深度、承载力特征值 |
| 物探测试 | `seismic_survey` | 物探数据 | 测线编号、测试方法、测线长度 |
| 参数统计 | `parameter_stat` | 统计成果 | 统计范围、参数名称、样本数量 |
| 勘察报告 | `survey_report` | 报告编制 | 报告编号、所属项目、报告章节 |
| 质量审查 | `quality_check` | 审查记录 | 审查对象、审查类型、审查标准 |
| 仪器标定 | `equipment_calib` | 标定记录 | 仪器名称、仪器编号、标定日期 |
| 数据归档 | `data_archive` | 归档档案 | 归档对象、归档类型、数据量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 归档备份与远端恢复

归档侧只认真实凭据，不再用“动作成功”直接改状态：

- `确认归档`：把当次归档对象锁定到报告的一个具体版本（报告记录 ID、版本号、
  章节清单），并写入归档凭据；报告未发布时分别报告缺“签审”，报告未接件时
  报告缺“接件”。
- `执行备份`：必须已有确认归档和真实归档凭据，校对版本后才能生成备份回执。
  回执记录归档时的章节原文快照，同号更正版不能替换；同一归档重复申请只返回
  同一次受理。
- 远端恢复：只按请求绑定的版本 / 回执取材料，材料不齐时处于“待材料”；
  材料齐备后把章节写成报告草稿（`待校核`），并保留与原发布版、回执的关联。
  相同请求（请求编号 / 恢复号 / 回执）重投是幂等的，不会复制草稿。

相关接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/archives/{id}` | 归档详情：归档版本、凭据、回执、恢复请求、缺料清单 |
| POST | `/api/archives/{id}/backup` | 执行备份并返回回执 |
| GET | `/api/receipts/{回执号}` | 备份回执详情：版本、章节、原件快照、关联恢复 |
| GET | `/api/reports/{id}/detail?restore_no=...` | 报告详情：实际发布版本、回执、按恢复请求查草稿 |
| GET | `/api/survey_report/{id}` | 报告查询入口，附带 `实际发布版本` 等核对字段 |
| POST | `/api/restores` | 远端恢复入口（`values` 支持 `归档对象/报告版本/备份回执号/请求编号`） |
| GET | `/api/restores/{恢复号}` | 恢复请求详情 |
| POST | `/api/restores/{恢复号}/resume` | 材料补办后从原恢复继续 |

`backup_receipt` 与 `restore_request` 是内部台账，只在上述接口和
`/api/{module}` 的只读查询中出现，不计入运营概览的业务模块数。
