# 农田托管调度台

农技员编排托管田块、分配农机与作业时序，各方签收农事后按统一作业计划执行。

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
| 田块登记 | `field` | 田块 | 田块编号、面积亩、土壤类型 |
| 农时编排 | `season` | 农时 | 农时名称、起止日期、作物类型 |
| 农机调度 | `machine` | 农机 | 农机编号、农机类型、驾驶员 |
| 作业通知 | `task` | 作业单 | 作业日期、作业类型、田块编号 |
| 耕耘记录 | `tillage` | 耕耘记录 | 作业日期、耕地深度、旋耕次数 |
| 播种记录 | `seed` | 播种记录 | 播种日期、种子品种、播种量斤 |
| 灌溉安排 | `irrigate` | 灌溉安排 | 灌溉日期、灌溉方式、水量方 |
| 施肥记录 | `fertilize` | 施肥记录 | 施肥日期、肥料种类、用量公斤 |
| 植保记录 | `pesticide` | 植保记录 | 施药日期、药剂名称、用量毫升 |
| 收获安排 | `harvest` | 收获安排 | 收获日期、预计产量、收割方式 |
| 烘干批次 | `drying` | 烘干批次 | 批次编号、进粮日期、水分率 |
| 仓储记录 | `storage` | 仓储记录 | 入库日期、仓号柜号、入库重量 |
| 品质检测 | `quality` | 品质检测 | 检测日期、样本编号、检测项目 |
| 变更签收 | `change` | 变更单 | 变更事项、影响田块、生效日期 |
| 田管进度 | `progress` | 田管进度 | 田块编号、当前阶段、完成率 |
| 农事笔记 | `note` | 农事笔记 | 记录日期、田块编号、观察内容 |
| 农技交接 | `handover` | 交接单 | 交出人员、接班农技、遗留事项 |
| 季末计划 | `seasonplan` | 季末计划 | 季度名称、耕种方案、植保方案 |
| 产量记录 | `cropyield` | 产量记录 | 田块编号、实收产量、亩产公斤 |
| 测土配方 | `soil` | 测土配方 | 采样日期、氮含量、磷含量 |

## 停灌代办交接

`变更签收` 与 `灌溉安排` 之间新增跨班停灌代办链路，标准剧本预置为 8 号渠（`EVT-STOP-C08-20261211` / `V08`）与一张 9 号渠待签单。前端入口为侧边栏“停灌代办”或变更签收/灌溉安排页右上角“停灌代办控制台”，路由 `/stop-proxy`。

领域不变量由 `backend/app/services/stop_proxy.py` 统一保证：

- 主管授权后签发“停灌代办生效联”，权限记录只包含指定渠号和本次停灌事件；
- 各岗可按人员查询本人 `permissions`、待办和只读 `receipts`；
- 原联与代办联都可提交现场关闸，但同一 `事件 + 阀门` 只保留第一笔权威关闸；
- 第二边的同阀提交生成 `duplicate_waiting` 待办，关联同一关闸事件，不写第二笔有效停灌；
- 只有权威关闸的实际经办人或其凭证可完成签收；签收后生成 `readonly=true` 的旧回执，重复签收幂等返回同一回执；
- 8 号渠凭据访问 9 号渠时返回 `SCOPE_DENIED`，9 号渠原待签任务保持不变；
- `/api/stop-proxy/recover` 可按变更单/事件恢复交接窗口中的未完成办理。

主要接口（同时挂在 `/api/business/stop-proxy/...` 别名下）：

```text
POST /api/stop-proxy/bootstrap          载入或重置标准剧本（scenario=handover|early_closed）
GET  /api/stop-proxy/snapshot           权限、联、操作、关闸事件、回执和对账快照
GET  /api/stop-proxy/my-context?person= 本人权限、只读回执和待办
POST /api/stop-proxy/grants             主管授予临时代办权限并签发生效联
POST /api/stop-proxy/prepare            提交关闸准备（尚未关闸）
POST /api/stop-proxy/gate-submissions   凭联提交实际关闸、阀门和关闸用水量
POST /api/stop-proxy/sign-offs          主经办人完成变更签收并生成只读回执
GET  /api/stop-proxy/todos             两边待办
GET  /api/stop-proxy/reconcile          核对谁可继续、谁应等待现场回复
GET/POST /api/stop-proxy/recover        从原单恢复未完成办理
GET  /api/stop-proxy/receipts           按人员/事件/渠号查询旧回执
```

通用资源动作也已接通：`POST /api/change/{id}/actions` 可提交 `授予临时代办`、`提交关闸准备`、`实际提交关闸`、`签收变更`，`POST /api/irrigate/{id}/actions` 可提交 `核验现场关闸`；业务上下文字段放在 `context` 或请求顶层均可。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
