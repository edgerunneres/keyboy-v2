# KeyBoy V2-1.1 — 可信课程复习系统

> 这是从 `keyboy-v2` 复制出来的独立改造版本。原 `keyboy-v2` 保持不动；本目录用于验证 v2-1.1 的可信资料问答、结构化解析和引用核验底座。

KeyBoy V2-1.1 是一个 LLM 驱动的高校考试复习系统。它保留 V2 的课程画像、知识图谱、学习计划、练习题、错题、资源推荐和考前包，并新增 P0/P1/P2/P3 基础：结构化资料解析、全文检索、向量召回、混合重排、独立证据搜索、引用核验、检索运行记录、概念图谱和更清晰的可信资料问答 UI。

## 快速运行

### 1. 安装依赖

```bash
python3.12 -m pip install -r requirements.txt
```

需要 Python 3.10+，推荐 Python 3.12。macOS 系统自带 `python3` 可能是 3.9，不能直接运行本项目。

### 2. 配置大模型 API（可选）

系统支持 OpenAI-compatible API。默认使用阿里云百炼（通义千问）：

```powershell
$env:DASHSCOPE_API_KEY="你的百炼 API Key"
```

或手动指定 OpenAI-compatible 端点：

```powershell
$env:KEYBOY_LLM_API_KEY="你的 API Key"
$env:KEYBOY_LLM_BASE_URL="https://api.openai.com/v1"
$env:KEYBOY_LLM_MODEL="gpt-4o"
```

> 不设置 API Key 时，系统使用 deterministic fallback 保证可演示。

推荐通过环境变量配置 API Key。页面里的系统配置只在当前后端进程内生效，不会把 API Key 写入本地配置文件。

Embedding 模型名是可选高级配置，只影响相似片段召回和证据搜索排序。留空时系统使用本地 `local-hash-v1` 向量；填写 OpenAI-compatible embedding model 后，会复用同一个 Base URL 和 API Key 调 `/embeddings`。不确定就留空。

### 3. 启动服务

```bash
python3.12 run.py --port 8789
```

浏览器打开 `http://127.0.0.1:8789`

## 核心功能

| 功能 | 说明 |
|---|---|
| 📚 课程管理 | 创建课程、上传 PDF/DOCX/PPTX/TXT 资料 |
| 🔎 可信资料问答 | 返回 `retrieval_run_id`、核验引用、无法支撑的 claim |
| 🧾 证据搜索 | 直接按关键词定位课程片段、页码、权重、检索分、向量分和引用核验状态 |
| 📄 结构化解析 | 资料解析保留 page/slide/section/char span 元数据 |
| 🎯 课程画像 | LLM 分析资料自动推断考试类型、核心考点、老师偏好 |
| 🗺️ 知识图谱 | 自动提取知识点，标注重要性与考试题型 |
| 🧠 概念图谱 | `/api/courses/{id}/concept-graph` 返回概念节点、关系、证据覆盖、薄弱概念和下一步动作 |
| 📅 学习计划 | 根据剩余时间和目标分数生成个性化复习计划 |
| ✏️ 智能练题 | LLM 生成多类型练习题，自动评分与反馈 |
| 📝 模拟考试 | 一键生成完整模拟试卷（含答案与评分标准） |
| ❌ 错题本 | 自动收集错题，分析薄弱点 |
| 🔗 资源推荐 | 智能搜索推荐相关学习资源 |
| 📊 学习仪表盘 | 可视化学习进度、正确率趋势 |

## 技术架构

- **后端**：Python 标准库 HTTP Server + SQLite
- **前端**：原生 HTML/CSS/JS，支持 PWA 离线访问
- **AI 引擎**：多 Agent 协作（CourseProfile / KnowledgeMap / StudyPlan / QuestionGen / AnswerEval / ExamPack / ResourceDiscovery / Dashboard）
- **RAG 底座**：结构化解析 + SQLite FTS5 + 关键词 fallback + vector cosine + hybrid rerank + material diversity + 引用核验 + 检索回放
- **概念图谱**：Topic 同步为 ConceptNode / ConceptRelation / ConceptEvidence，跟踪覆盖度、证据核验、薄弱点和可执行复习动作
- **数据一致性**：上传和资源导入使用事务写入 Material/Page/Chunk/FTS，启动迁移会清理旧学习记录孤儿引用
- **文档解析**：支持 PDF、DOCX、PPTX、TXT 格式，并保留页/slide/section 元数据

## 目录结构

```text
backend/        后端核心：API 路由、Agent 系统、数据库、文档解析
web/            前端界面（PWA）
data/           运行时数据（SQLite 数据库 + 上传文件）
run.py          启动入口
test_pipeline.py  端到端测试脚本
requirements.txt  Python 依赖
```

## 测试

启动服务后运行端到端测试：

```bash
KEYBOY_TEST_BASE_URL=http://127.0.0.1:8789/api python3.12 test_pipeline.py
```

测试会检查 `/ask` 是否返回 `retrieval_run_id`、`verified_citations`、`unsupported_claims` 等 v2-1.1 字段，也会验证 `/search` 独立证据检索、hybrid ranker、vector-only 检索、`/concept-graph` 概念节点/关系/覆盖度契约、课程删除 report 清理明细和长文本引用核验。

## 第三轮变更记录

- 新增概念图谱能力：`/api/courses/{id}/concept-graph` 会基于 Topic 同步 ConceptNode / ConceptRelation / ConceptEvidence，并返回 `summary`、`weak_nodes`、节点证据和 `next_actions`。
- `test_pipeline.py` 在生成知识地图后拉取概念图谱，断言节点、关系、覆盖度、证据字段和动作入口，避免只覆盖旧版 `/knowledge-map`。
- 课程删除阶段现在断言 deletion report：确认 `Course`、`Material`、`DocumentPage`、`Chunk`、`ChunkFTS`、`ChunkEmbedding` 以及 `ConceptNode` / `ConceptRelation` / `ConceptEvidence` 已纳入清理明细。

单独运行 RAG 评测：

```bash
KEYBOY_TEST_BASE_URL=http://127.0.0.1:8789/api python3.12 rag_eval.py
```

## 许可证

MIT
