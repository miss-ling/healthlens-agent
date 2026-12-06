# HealthLens Agent

HealthLens Agent 是一个面向体检报告解读的多 Agent 协同平台。系统将报告解析、医学知识注入、历史趋势对比、安全审核和报告生成拆分为独立 Agent，通过 LangGraph 共享状态图完成编排；在未配置外部模型时使用确定性的本地规则和知识库，仍然可以完整运行。

## 技术栈

- Python 3.10+、FastAPI、Pydantic
- LangGraph、LangChain Core Tool
- OpenAI 兼容接口、PaddleOCR 可选接入
- PyMuPDF、Pillow
- PostgreSQL、LangGraph PostgreSQL Checkpointer、Repository 模式
- SQLite 作为无 PostgreSQL 环境下的本地开发回退
- MCP、Docker、Docker Compose
- 原生 HTML/CSS/JavaScript 前端

## 核心架构

```text
报告文本 / JSON / CSV / PDF / 图片
               |
        ExtractionAgent
               |
       任务路由（存在指标？）
          /            \
  KnowledgeAgent    ReportWriterAgent
          |
   TrendAnalysisAgent
          |
   ReportWriterAgent
          |
      SafetyAgent
          |
   PersistenceAgent
          |
   PostgreSQL + Web + MCP
```

所有 Agent 通过同一个 `PipelineState` 传递患者信息、指标、警告、Markdown 报告、安全提示和执行轨迹。知识查询与历史读取统一经过 `MedicalToolbox`，同时暴露为 LangChain `StructuredTool` 和 MCP 工具。

每次分析会创建独立 `workflow_id`，LangGraph 节点状态写入 PostgreSQL Checkpointer，
用于运行轨迹和恢复；报告、工作流状态和人工复核记录按患者标识隔离。

### Agent 职责

- `ExtractionAgent`：解析患者信息、指标数值、单位、参考区间，并识别收缩压/舒张压等复合指标。
- `KnowledgeAgent`：按 Action/Observation 方式调用参考区间和知识检索工具，为指标补充解释、影响因素和复查建议。
- `TrendAnalysisAgent`：读取最近一次历史报告，计算数值变化、变化百分比和上升/下降/稳定趋势。
- `ReportWriterAgent`：生成概览、指标表格、重点说明和 Markdown 报告。
- `SafetyAgent`：拦截并改写诊断性、处方性措辞，追加医疗安全提示。
- `PersistenceAgent`：将结构化结果、来源和执行轨迹写入 Repository。

## 功能

- 上传 `.txt`、`.md`、`.json`、`.csv`、`.pdf` 和常见图片格式。
- 结构化 JSON/CSV 自动归一化为统一的体检报告格式。
- PDF 使用 PyMuPDF 逐页提取文字并保留页码标记。
- 图片优先使用已配置的多模态模型，之后可回退到 PaddleOCR。
- 从本地知识库提取 12 类常见指标的解释、影响因素和复查建议。
- 自动识别异常指标、重点提醒和历史趋势。
- 提供面向普通用户的报告上传、易懂健康摘要、指标解读、最近记录和 Markdown 下载页面。
- 返回完整的 Agent 执行轨迹、工具调用次数和处理耗时。
- 患者使用手机号和姓名登录，报告、趋势和最近记录按 `patient_id` 隔离。
- 手机号只保存带服务端密钥的 HMAC 哈希和脱敏号码，不保存明文手机号。
- 会话使用随机 Token，数据库只保存 Token 哈希；浏览器通过 HttpOnly Cookie 保持登录，并支持过期与退出失效。
- 报告正文、文件名和复核原因在写入业务数据库前使用 Fernet 对称加密。
- 示例历史默认关闭，只有显式设置 `allow_demo_history=true` 时才用于演示趋势。
- 重点指标自动进入人工复核队列，并记录审核人、结论、备注和审核时间。
- 工具执行支持调用者范围限制、超时和结构化异常记录。
- 默认限制上传文件为 15 MB，并仅接受受支持的文件类型。

## 在 PyCharm 中运行

1. 使用 PyCharm 打开 `healthlens-agent` 目录。
2. 选择 Python 3.10+ 解释器，推荐 `.venv-healthlens`。
3. 在 Terminal 安装核心依赖：

```bash
pip install -r requirements.txt
```

如果下载依赖时出现证书问题，可执行：

```bash
bash scripts/install_macos.sh
```

4. 直接运行 `main.py`，或使用：

```bash
python main.py
```

5. 浏览器打开 `http://127.0.0.1:8000`。

## 输入格式

文本报告可以直接上传，也可以粘贴到页面。结构化 JSON 推荐格式：

```json
{
  "patient": {
    "name": "示例用户",
    "sex": "男",
    "age": 35,
    "exam_date": "2026-09-20"
  },
  "metrics": [
    {
      "name": "空腹血糖",
      "value": 6.4,
      "unit": "mmol/L",
      "reference_range": "3.9-6.1"
    }
  ]
}
```

CSV 至少应包含 `name`、`value`、`unit`、`reference_range` 列。支持的同义字段包括 `metric/item`、`result` 和 `reference/ref_range`。

## API

- `GET /api/health`：服务、编排引擎和工具状态
- `GET /api/sample`：示例体检报告
- `POST /api/auth/login`：手机号和姓名登录
- `GET /api/auth/me`：获取当前登录患者
- `POST /api/auth/logout`：退出并注销当前会话
- `GET /api/metrics/catalog`：支持的指标目录
- `POST /api/analyze/text`：分析文本
- `POST /api/analyze/upload`：上传并分析文件
- `GET /api/reports`：最近报告
- `GET /api/reports/{report_id}`：报告详情
- `GET /api/reports/{report_id}/markdown`：下载 Markdown
- `GET /api/workflows`：当前用户的最近工作流
- `GET /api/workflows/{workflow_id}`：工作流状态和 Checkpoint 信息
- `GET /api/reviews`：待人工复核报告
- `POST /api/reviews/{report_id}`：提交人工复核结论
- `GET /api/reviews/{report_id}/audit`：查看复核审计记录

报告和工作流接口要求 `Authorization: Bearer <患者会话 Token>`。
人工复核接口要求 `X-Reviewer-ID`，并可通过 `REVIEWER_TOKEN`
启用审核令牌校验。

## MCP Server

安装可选依赖后启动：

```bash
pip install -r requirements-optional.txt
python mcp_server.py
```

当前 MCP 工具：

- `get_reference_range`
- `search_medical_knowledge`
- `list_saved_reports`
- `get_saved_report`
- `get_metric_catalog`
- `analyze_checkup_report`
- `export_report_markdown`

## 测试与稳定性验证

运行自动化测试：

```bash
python -m unittest discover -s tests -v
```

运行 PostgreSQL 集成测试：

```bash
docker compose up -d postgres
TEST_DATABASE_URL=postgresql://healthlens:healthlens@127.0.0.1:5432/healthlens \
python -m pytest tests/test_postgres_storage.py -q
```

未设置 `TEST_DATABASE_URL` 时，PostgreSQL 集成测试会自动跳过。

连续运行 100 次本地确定性分析并检查指标数量、异常数量、Agent 轨迹和耗时：

```bash
python scripts/verify_runs.py --runs 100
```

示例报告当前结果：

- 12 类指标
- 6 项异常指标
- 1 项重点提醒
- 100 次连续执行成功率 100%
- 24 项默认自动化测试，另有 2 项 PostgreSQL 集成测试按环境启用

## 可选配置

复制 `.env.example` 为 `.env`：

```bash
MAX_UPLOAD_MB=15
PATIENT_IDENTITY_SECRET=change-me-in-production
DATA_ENCRYPTION_KEY=change-me-to-a-separate-secret
SESSION_TTL_HOURS=12
SESSION_COOKIE_SECURE=false
REVIEWER_TOKEN=
TOOL_TIMEOUT_SECONDS=5
USE_REAL_LLM=true
OPENAI_API_KEY=your-api-key
OPENAI_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4.1-mini
VISION_MODEL=gpt-4o-mini
USE_PADDLE_OCR=true
```

说明：

- `USE_REAL_LLM=true` 且提供 API Key 后，图片上传会优先调用多模态模型。
- `PATIENT_IDENTITY_SECRET` 用于手机号 HMAC，生产环境必须设置为高强度随机值。
- `DATA_ENCRYPTION_KEY` 用于报告敏感字段加密，必须与身份密钥分开并安全保管。
- `SESSION_TTL_HOURS` 控制患者会话有效时间，默认 12 小时。
- HTTPS 生产环境应设置 `SESSION_COOKIE_SECURE=true`。
- `REVIEWER_TOKEN` 用于限制人工复核接口，审核人身份通过 `X-Reviewer-ID` 传入。
- `TOOL_TIMEOUT_SECONDS` 控制单次工具调用的最长执行时间。
- 手机号和姓名登录用于患者档案区分，不构成高强度实名认证；企业部署应接入统一登录、短信验证或医疗身份系统。
- PaddleOCR、Milvus、Redis 以及 MCP 依赖位于 `requirements-optional.txt`。
- 未配置外部模型时，文本、JSON、CSV 和带文本层的 PDF 仍可完整分析。

## Docker

构建并启动 Web 服务：

```bash
docker compose up --build app
```

Docker Compose 默认同时启动 PostgreSQL 16，并将应用切换为 PostgreSQL 模式。
启用 Redis 和 Milvus：

```bash
docker compose --profile infra --profile milvus up --build
```

## PostgreSQL 迁移

运行时通过 `DATABASE_BACKEND=postgres` 和 `DATABASE_URL` 使用 PostgreSQL。
如果需要迁移旧版 SQLite 数据，可执行：

```bash
DATABASE_URL=postgresql://healthlens:healthlens@127.0.0.1:5432/healthlens \
python scripts/migrate_sqlite_to_postgres.py
```

迁移脚本会保留已经加密的报告字段。SQLite 仅在未配置 PostgreSQL 时作为本地开发回退。

## 项目结构

```text
healthlens-agent/
├── app/
│   ├── agents.py        # Extraction / Knowledge / Trend / Safety / Writer
│   ├── api.py           # FastAPI 接口与上传保护
│   ├── config.py        # 环境配置
│   ├── knowledge.py     # 本地医学知识检索
│   ├── models.py        # Pydantic 数据模型与 Agent 轨迹
│   ├── parser.py        # 文本、JSON、CSV、PDF、OCR 解析
│   ├── pipeline.py      # LangGraph 多 Agent 状态图
│   ├── storage.py       # 报告、工作流、复核与审计持久化
│   └── tools.py         # LangChain Tool 与共享工具注册
├── data/
├── scripts/
│   ├── verify_runs.py   # 100 次连续运行验证
│   └── migrate_sqlite_to_postgres.py # SQLite 数据迁移
├── static/              # Web 前端
├── tests/
├── main.py
└── mcp_server.py
```

## 医疗边界

本项目只用于帮助理解体检报告、整理指标和提供健康教育信息，不构成疾病诊断、治疗建议或处方。真实业务中应使用脱敏数据，实施访问控制、审计日志、数据加密和本地化模型部署，并遵守个人信息保护及医疗数据相关要求。
