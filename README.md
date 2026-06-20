# KeyBoy V2 — 智能课程复习系统

> **🌟 注意**：这是软件工程课程设计项目的**升级版（第二版）**。如果您在寻找本项目的**第一版**（智能专业搜索引擎），请移步至 [keyboy-ai-search](https://github.com/edgerunneres/keyboy-ai-search)。

KeyBoy V2 是一个 LLM 驱动的智能课程复习辅助系统。上传课程资料后，系统自动生成课程画像、知识图谱、学习计划、练习题、模拟考试包、错题分析和学习资源推荐，帮助高校学生高效备考。

## 快速运行

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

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

### 3. 启动服务

```bash
python run.py
```

浏览器打开 `http://127.0.0.1:8788`

## 核心功能

| 功能 | 说明 |
|---|---|
| 📚 课程管理 | 创建课程、上传 PDF/DOCX/PPTX/TXT 资料 |
| 🎯 课程画像 | LLM 分析资料自动推断考试类型、核心考点、老师偏好 |
| 🗺️ 知识图谱 | 自动提取知识点，标注重要性与考试题型 |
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
- **文档解析**：支持 PDF、DOCX、PPTX、TXT 格式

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
python test_pipeline.py
```

## 许可证

MIT
