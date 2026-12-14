# 电商运营自助 BI 与经营分析平台

面向电商运营、区域负责人和数据治理管理员的 ChatBI 演示平台。用户以自然语言提问，系统结合权限约束、混合检索与只读 SQL 审计完成分析，并返回图表、数据表和经营洞察。项目覆盖从增量数据接入到知识版本发布的完整闭环，重点展示可审计的 AI 数据应用工程实践。

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/Frontend-React%20%2B%20Vite-61DAFB?logo=react&logoColor=111)](https://react.dev/)
[![MySQL](https://img.shields.io/badge/Warehouse-MySQL-4479A1?logo=mysql&logoColor=white)](https://www.mysql.com/)
[![Milvus](https://img.shields.io/badge/Vector%20Search-Milvus-00A1EA)](https://milvus.io/)
[![Elasticsearch](https://img.shields.io/badge/Lexical%20Search-Elasticsearch-005571?logo=elasticsearch&logoColor=white)](https://www.elastic.co/elasticsearch)
[![CI](https://github.com/xtxt586586/retail-chatbi/actions/workflows/ci.yml/badge.svg)](https://github.com/xtxt586586/retail-chatbi/actions/workflows/ci.yml)

> CI 状态由 GitHub Actions 自动更新。

## 界面演示与截图

以下截图来自本地演示工作台，数据为项目模拟经营数据。

<table>
  <tr>
    <td width="50%"><a href="docs/images/login.png"><img src="docs/images/login.png" alt="平台登录页，展示核心经营口径与安全特性" width="100%"></a></td>
    <td width="50%"><a href="docs/images/dashboard.png"><img src="docs/images/dashboard.png" alt="经营概览大盘，展示核心 KPI 与经营趋势" width="100%"></a></td>
  </tr>
  <tr>
    <td align="center"><strong>登录工作台</strong></td>
    <td align="center"><strong>经营概览大盘</strong></td>
  </tr>
  <tr>
    <td width="50%"><a href="docs/images/copilot-audit.png"><img src="docs/images/copilot-audit.png" alt="Copilot 问数结果、执行轨迹与 SQL 安全审计" width="100%"></a></td>
    <td width="50%"><a href="docs/images/catalog-retrieval.png"><img src="docs/images/catalog-retrieval.png" alt="数仓资产与 Milvus、Elasticsearch、RRF 混合检索结果" width="100%"></a></td>
  </tr>
  <tr>
    <td align="center"><strong>Copilot 执行轨迹与 SQL 审计</strong></td>
    <td align="center"><strong>数仓资产与混合检索调试器</strong></td>
  </tr>
</table>

## 系统架构

```mermaid
flowchart LR
    U[运营人员 / HQ 管理员] --> WEB[React + Vite 工作台]
    WEB -->|同源 SSE / REST| API[FastAPI API 与鉴权]

    subgraph COPILOT[Copilot 问数闭环]
        API --> GRAPH["LangGraph<br/>改写 / 意图 / 检索 / SQL / 洞察"]
        GRAPH --> MIX[混合检索]
        MIX --> MV[("Milvus<br/>BGE-M3 向量 / Few-shot")]
        MIX --> ES[("Elasticsearch<br/>IK 枚举召回")]
        GRAPH --> CACHE[("Redis<br/>会话 / SQL 模板缓存")]
        GRAPH --> POLICY["sqlglot AST 审计<br/>行权限下推 / EXPLAIN 熔断"]
        POLICY -->|只读查询| READER[(retail_reader)]
        READER --> DW[(MySQL retail_dw)]
        GRAPH --> API
    end

    subgraph INGEST[Phase A · 数据增量接入]
        ADMIN[HQ 管理员 CSV / 模拟数据] --> INGESTAPI[接入校验与写入服务]
        INGESTAPI --> WRITER[(retail_writer)]
        WRITER --> DW
        INGESTAPI --> META[("MySQL retail_meta<br/>批次 / Outbox / 水位线")]
        META --> OUTBOX[异步 Outbox 消费者]
        OUTBOX -->|增量 Upsert| ES
    end

    subgraph RELEASE[Phase B · 知识治理与版本发布]
        ADMIN --> DRAFT[指标说明 / Few-shot 草稿]
        DRAFT --> VALIDATE["sqlglot 静态审计<br/>retail_reader EXPLAIN 与试跑"]
        VALIDATE --> BUILD[构建新 Milvus 版本]
        BUILD --> MV
        BUILD --> SWITCH[校验后原子切换 index_state]
        SWITCH -->|previous_version| ROLLBACK[管理员回滚]
        ROLLBACK --> SWITCH
        SWITCH --> META
    end

    DW --> DASH[权限范围内大盘 / 图表]
    API --> WEB
```

组件职责简述：FastAPI 根据登录会话确定主体和大区范围，LangGraph 编排问数流程并通过 SSE 返回结果与审计信息。MySQL 业务数据通过 `retail_reader` 查询、通过独立的 `retail_writer` 接入。Milvus 负责字段、指标和 Few-shot 的向量召回，Elasticsearch IK 负责真实枚举值召回，RRF 融合候选结果。知识发布构建并验证新索引后更新激活版本，保留上一版本供管理员回滚。

## 核心能力与工程亮点

### 多粒度电商数仓与统一业务口径

数仓包含 8 张业务表，按订单、订单明细、退款和广告日消耗事实，以及区域、店铺、SKU、投放活动维度组织。所有业务表均预留 `tenant_id`，当前演示以单租户和服务端账号权限验证数据隔离。

| 表 | 类型与粒度 | 主要用途 |
| --- | --- | --- |
| `fact_order` | 事实表，每订单 | 支付日期、状态和订单级权限归属 |
| `fact_order_item` | 事实表，每订单商品行 | SKU、数量、实付金额及活动归因 |
| `fact_refund` | 事实表，每次退款记录 | 退款类型、状态、成功日期与金额 |
| `fact_ad_daily` | 事实表，每活动每日 | 花费、曝光和点击 |
| `dim_region` | 维表，每租户区域 | 区域层级和权限范围 |
| `dim_store` | 维表，每区域店铺 | 店铺、渠道及所属区域 |
| `dim_sku` | 维表，每租户 SKU | 商品、类目和品牌，成本字段按敏感列保护 |
| `dim_campaign` | 维表，每店铺投放活动 | 投放平台、活动与店铺归属 |

平台内置 4 个复合经营口径。支付与退款事实分别聚合，避免跨表 JOIN 放大金额。`observed_data_before` 表示已观察到的数据水位，驱动近期趋势和可查询日期；`complete_data_before` 表示已确认完整的数据水位，用于成熟期指标和需要完整数据的口径。

| 指标 | 口径摘要 |
| --- | --- |
| 净 GMV | 按支付日计实付金额，按退款成功日扣减成功退款，允许退款跨月 |
| 30 天成熟期退货订单率 | 仅纳入支付日期已满 30 天的订单，订单在成熟期内有成功退货才计一次，纯退款不计，订单去重 |
| 投放 ROAS | 归因至投放活动的实付成交额除以广告花费，零花费返回空值 |
| 净 GMV 环比 | 当前自然月净 GMV 相比上一自然月的变化率，上一月为零时返回空值 |

### 安全 SQL 与服务端数据权限

- 使用 `sqlglot` 对生成 SQL 做 AST 级只读语法、表列和函数白名单审计。
- 对查询涉及的物理表及子查询作用域下推租户与大区过滤，数据范围由服务端主体确定。
- 拒绝敏感列访问，并通过 MySQL `retail_reader` 只读连接执行查询与 Few-shot SQL 校验。
- 执行前使用 `EXPLAIN` 评估扫描规模，超过预算时熔断；自修复次数受限且修复后重新审计。
- 数据写入使用独立 `retail_writer`，分析查询入口不具备业务数据写权限。

### 混合检索、缓存与可解释性

- **Milvus + BGE-M3**：召回表字段、指标定义与已审核 Question-SQL Few-shot 样例，支持按实体类型、表、业务域和租户过滤。
- **Elasticsearch IK**：专门召回类目、品牌、区域、渠道、店铺和状态等真实枚举，支持新增实体增量同步。
- **RRF 融合**：合并向量检索和字面枚举召回，降低错误字段与实体进入 SQL 上下文的概率。
- **Redis 缓存**：复用通过安全审计的参数化 SQL，缓存键受知识版本等上下文约束。模型 SQL 缓存命中仍会重新执行审计和 `EXPLAIN`，并透传精简检索摘要供前端审计展示。
- **LangGraph 多轮状态**：持久化会话上下文，支持指代改写、相对时间归一化、澄清承接和分阶段执行轨迹。

### Phase A · 数据接入与 Outbox 同步

总部管理员可上传白名单 CSV 或一键生成模拟增量批次。服务端校验字段、金额、日期、枚举、外键与幂等键后，在 MySQL 事务中写入业务表、批次记录和 Outbox 事件。独立写入账号 `retail_writer` 与只读账号 `retail_reader` 权限隔离。业务数据提交后即可查数，异步 Outbox 消费者增量同步 Elasticsearch，批次状态显示 `committed`、`syncing`、`ready` 或 `sync_failed`，失败批次支持重试。

### Phase B · 在线知识治理与索引热切换

总部管理员可维护指标说明和 Few-shot SQL 草稿。发布前的样例 SQL 同时通过 `sqlglot` 静态审计以及 `retail_reader` 的 `EXPLAIN` 和限行试跑。系统构建新版本 Milvus Collection 并验证索引后，通过 MySQL `index_state` 条件更新原子切换激活版本，保留 `previous_version` 供兼容版本回滚。激活版本进入缓存隔离上下文，发布后旧知识版本缓存不会被误用。

### BI 展示与自动化评测

查询结果可生成 ECharts 图表、表格、CSV/PNG 导出和确定性经营洞察。工作台提供 SQL 审计轨迹、检索命中、EXPLAIN 预估与节点耗时。`eval/` 保存黄金问题集、独立参考计算和报告脚本，支持 Execution Accuracy、标量数值准确率、枚举召回、安全拦截、耗时、Token、缓存和检索消融统计。CI 默认执行隔离 Mock 回归，Live 报告单独呈现。

## Live 评测结果

以下数据来自仓库内 `eval/reports/` 的真实 JSON/Markdown 报告，生成日期为 **2026-12-13**。Live 条件为 DeepSeek `deepseek-flash`（改写与 SQL）和本机 Ollama `bge-m3`（Embedding，1024 维）。评测数值是该固定评测环境中的观测结果，不代表跨硬件或跨供应商 SLA。优化前后报告的评测集与运行条件一致，索引构建版本不同。

### 全量 Live 基线与缓存对比

冷/热缓存两次运行各执行 92 个轮次，其中 68 个纳入 EX，另有 28 个标量值准确率样本。热缓存时模型 SQL 缓存可跳过实际检索，因此报告中的热缓存枚举召回聚合值（优化前 16.7%、优化后 0%）不能解释为 ES 召回退化，实际缓存命中轮次没有执行检索。*

| 指标 | 优化前冷缓存 | 优化后冷缓存 | 优化前热缓存 | 优化后热缓存 |
| --- | ---: | ---: | ---: | ---: |
| EX | 66/68（97.1%） | 68/68（100%） | 65/68（95.6%） | 68/68（100%） |
| 定制题 EX | 10/12（83.3%） | 12/12（100%） | 9/12（75.0%） | 12/12（100%） |
| 枚举召回率 | 100% | 100% | 16.7% | 0%* |
| 安全拦截率 | 100% | 100% | 100% | 100% |
| 平均延迟 | 727.10 ms | 456.41 ms | 425.02 ms | 118.13 ms |
| P95 延迟 | 1,615.28 ms | 1,357.52 ms | 962.27 ms | 583.08 ms |
| Token 总量 | 31,046 | 25,616 | 14,378 | 3,484 |

优化后全量报告的标量数值准确率为 28/28（100%）。冷缓存命中统计为模板命中 14 轮、模型缓存未命中 12 轮；热缓存包含 12 次模型 SQL 缓存命中。Token 总量包含模型与 Embedding 调用，模型索引构建单独报告。

### 定制题无模板检索消融

该套件为 12 道需要模型 SQL 生成的自定义问题，运行时禁用模板与 SQL 缓存。表中 EX 是 12 题执行准确率，禁用项按列名表示。定制题没有安全攻击样本，因此安全拦截率记为不适用。

| 变体 | 优化前 EX | 优化后 EX | 优化前枚举召回 | 优化后枚举召回 | 优化前平均 / P95 | 优化后平均 / P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline | 8/12（66.7%） | 12/12（100%） | 100% | 100% | 1,440.68 / 2,020.46 ms | 1,143.69 / 1,524.29 ms |
| 禁用改写 `rewrite` | 11/12（91.7%） | 12/12（100%） | 100% | 100% | 1,068.39 / 1,571.06 ms | 1,195.99 / 1,641.13 ms |
| 禁用枚举检索 `es` | 1/12（8.3%） | 11/12（91.7%） | 0% | 0% | 1,185.38 / 1,755.98 ms | 1,253.64 / 1,626.70 ms |
| 禁用融合 `rrf` | 2/12（16.7%） | 11/12（91.7%） | 100% | 100% | 1,770.84 / 2,403.66 ms | 1,196.67 / 1,497.06 ms |
| 禁用 Few-shot `few_shot` | 6/12（50.0%） | 10/12（83.3%） | 100% | 100% | 1,637.64 / 2,605.14 ms | 1,945.75 / 8,640.70 ms |

优化前后按各自 baseline 计算的 EX 跌幅如下。优化后禁用改写未造成准确率下降；禁用 ES、RRF、Few-shot 分别下降 1/12、1/12、2/12。禁用 Few-shot 后有 2 次 SQL 自修复，生成节点 P95 为 4,446 ms，整体 P95 为 8,640.70 ms。

| 消融项 | 优化前相对 Baseline 跌幅 | 优化后相对 Baseline 跌幅 |
| --- | ---: | ---: |
| 禁用改写 | +3 题（表现提升） | 0 题 |
| 禁用 ES | -7 题 | -1 题 |
| 禁用 RRF | -6 题 | -1 题 |
| 禁用 Few-shot | -2 题 | -2 题 |

### Mock 回归口径

Mock 评测采用 CI 固定种子快照，结果不与 Live 的 68 个 EX 样本混算。报告 `mock-all.md` 显示 56/56 EX、21/21 标量准确、100% 枚举召回和 100% 安全拦截率。Mock 自定义题用于检查检索预期和不可回答场景，不计入该报告的 EX 分母。CI 主要保障确定性行为，Live 表格用于观察真实供应商调用、延迟和消融效果。

## 快速启动

需要安装 Docker Desktop（Linux 容器模式）和 Compose v2。在仓库根目录运行，默认使用 Mock 模型、合成数据和轻量 Milvus Lite，不需要 API Key：

```powershell
Copy-Item .env.example .env
docker compose up -d --build --wait
```

打开 [http://localhost:8080](http://localhost:8080)。本地演示账号如下，首次部署密码可在 `.env` 中调整。

| 账号 | 初始本地演示密码 | 数据范围 |
| --- | --- | --- |
| `hq` | `demo-hq-local` | 华东、华南 |
| `east` | `demo-east-local` | 华东 |
| `south` | `demo-south-local` | 华南 |

默认 Compose 使用 Milvus Lite，适用于本机开发。若要启动 Milvus Standalone、etcd 和 MinIO，可使用 `full` 配置，建议给 Docker 分配至少 12 GiB 内存：

```powershell
docker compose -f docker-compose.yml -f compose.full.yml --profile full up -d --build --wait
```

## DeepSeek + Ollama BGE-M3 Live 配置

先在宿主机启动 Ollama 并加载 `bge-m3`。Windows PowerShell 示例使用 **18434** 端口：

```powershell
$env:OLLAMA_HOST = '0.0.0.0:18434'
ollama serve
```

在另一终端执行 `ollama pull bge-m3`。编辑本机 `.env`，为 `REWRITE_KEY` 和 `SQL_KEY` 填入 DeepSeek API Key。Embedding 请求从 Docker 容器访问宿主机的 `host.docker.internal`：

```dotenv
MODEL_MODE=live
REWRITE_BASE_URL=https://api.deepseek.com
REWRITE_MODEL=deepseek-flash
REWRITE_KEY=<你的 DeepSeek Key>
SQL_BASE_URL=https://api.deepseek.com
SQL_MODEL=deepseek-flash
SQL_KEY=<你的 DeepSeek Key>
EMBEDDING_BASE_URL=http://host.docker.internal:18434/v1
EMBEDDING_MODEL=bge-m3
EMBEDDING_KEY=ollama
EMBEDDING_DIM=1024
EMBEDDING_SEND_DIMENSIONS=false
```

修改 `.env` 后启动或更新交互栈：

```powershell
docker compose up -d --wait api web
```

本地 Ollama 模型固定输出 1024 维向量，`EMBEDDING_SEND_DIMENSIONS=false` 使请求不携带 OpenAI 风格 `dimensions` 参数。Linux 宿主机启动方式为 `OLLAMA_HOST=0.0.0.0:18434 ollama serve`。应按本机网络策略限制该监听端口的可访问范围。不要将 `.env` 或 API Key 提交到仓库。

## 隔离评测与验证

评测栈由 `docker-compose.yml` 和 `compose.eval.yml` 构成独立 Compose 项目，使用独立卷与 **8081** 端口。机器内存有限时与交互栈错峰运行，停止容器时不要使用 `-v`，以保留数据卷。

```powershell
# 暂停交互栈，保留其数据卷
docker compose stop

# 启动隔离评测栈
$env:COMPOSE_FILE = 'docker-compose.yml;compose.eval.yml'
docker compose up -d --build --wait

docker compose run --rm test pytest -q
docker compose run --rm test python -m scripts.smoke
docker compose run --rm test python -m eval.eval --mode mock --suite all

# 恢复交互栈前先停止评测容器，保留数据卷
docker compose stop
Remove-Item Env:COMPOSE_FILE
docker compose up -d --wait
```

也可不设置 `COMPOSE_FILE`，在评测命令中明确传入 `-f docker-compose.yml -f compose.eval.yml`：

```powershell
docker compose -f docker-compose.yml -f compose.eval.yml up -d --build --wait
docker compose -f docker-compose.yml -f compose.eval.yml run --rm test python -m eval.eval --mode live --suite custom --limit 3 --no-templates --ablation es
docker compose -f docker-compose.yml -f compose.eval.yml run --rm test python -m eval.eval --mode live --suite custom --no-templates --ablation es,rrf,few_shot
docker compose -f docker-compose.yml -f compose.eval.yml run --rm test python -m eval.eval --mode live --suite all
```

Mock 回归使用隔离固定种子。Live 评测需有效聊天模型 Key 和可连接的 Embedding 服务。`--limit` 用于抽样调试，`--no-templates` 强制覆盖模型 SQL 路径，`--ablation` 支持 `none`、`all`、单项或逗号分隔项。完整测试还可在隔离栈运行：

```powershell
docker compose -f docker-compose.yml -f compose.eval.yml run --rm test pytest -q
docker compose -f docker-compose.yml -f compose.eval.yml run --rm test python -m eval.eval --mode mock --suite all
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend test:e2e
```

报告写入 `eval/reports/`。该目录默认忽略生成报告，仓库中保留本 README 汇总的报告结果与 `eval/reports/.gitkeep`。

## 项目结构

```text
backend/retail_chatbi/   FastAPI、LangGraph、SQL 安全、检索、BI、接入和知识发布
frontend/src/            React + Vite 工作台和 ECharts 视图
warehouse/migrations/    数仓、接入治理与知识发布迁移
warehouse/seed/          固定种子数据生成器
warehouse/catalog/       表、字段、指标、关系和 Few-shot 知识目录
eval/                    Golden Dataset、独立参考计算、评测脚本与报告
scripts/                 初始化、健康检查和本地辅助脚本
tests/                   后端单元与集成测试
frontend/tests/          Playwright 端到端测试
infra/                   后端、前端与 Elasticsearch 容器构建配置
```

## 安全与演示边界

项目默认凭据、无 TLS 配置和 Mock 数据仅供本地演示。对外部署前需要按目标环境配置真实密钥、TLS、可信 Origin、Cookie 安全属性、网络访问策略和生产级身份认证。仓库不应包含 `.env`、API Key 或用户导入数据。

## 许可证

尚未添加开源许可证。公开仓库前请按项目使用与分发要求补充许可证文件。
