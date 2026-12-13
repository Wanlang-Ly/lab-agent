# 实验室预约与智能助手系统（Lab Agent）

一个基于 Vue 3 + FastAPI 的实验室与设备预约管理系统，内置基于知识库检索的 AI 问答助手。

## 功能

- 用户注册、登录（JWT 鉴权），支持普通用户与管理员角色
- 实验室管理：新增、编辑、删除、查询
- 设备管理：设备与实验室关联，预约设备时选择所属实验室，后端会校验设备必须属于所选实验室；同一设备、同一实验室的时段冲突会在写入前拦截，创建预约时对实验室行加锁，避免并发双写
- 预约管理：提交预约、管理员审核、待审核预约可取消、过期自动取消
- 文件上传：支持图片与文档上传
- AI 助手：基于知识库文档的检索问答（RAG），支持流式输出、工具调用与引用溯源
- 多 Agent：政策问答走只读子 Agent，预约写库走写操作子 Agent，写操作需要用户确认

## 技术栈

- **前端**：Vue 3、Vite、Vue Router、Element Plus、Axios
- **后端**：FastAPI、SQLAlchemy、MySQL、PyMySQL、Pydantic
- **AI**：LangGraph、LangChain、ChromaDB、sentence-transformers、OpenAI 兼容接口
- **鉴权**：JWT、bcrypt

## 项目结构

```
lab-agent/
├── backend/
│   ├── app/
│   │   ├── api/        # 接口路由
│   │   ├── common/     # 通用响应与异常处理
│   │   ├── dependences/# 依赖注入（登录校验等）
│   │   ├── models/     # 数据库模型
│   │   ├── schemas/    # 请求/响应数据结构
│   │   ├── services/   # 业务逻辑与 AI 服务
│   │   └── utils/      # JWT、密码等工具
│   ├── data/kb/        # 知识库文档（10 篇实验室政策）
│   ├── eval/           # 检索 / 问答 / RAGAS 评测脚本、评测集与回归测试
│   ├── requirements.txt
│   └── .env.example    # 配置模板（复制为 .env 后填写）
└── frontend/
    ├── src/
    │   ├── api/        # 接口封装
    │   ├── components/ # 公共组件
    │   ├── layouts/    # 页面布局
    │   ├── views/      # 页面
    │   └── router/     # 路由
    ├── package.json
    └── .env.example    # 配置模板（复制为 .env.development）
```

## AI 能力与评测

- **知识库**：`backend/data/kb/` 下 10 篇实验室政策文档，按标题/段落切块后写入 Chroma。
- **检索**：BGE 向量检索 + 余弦相似度阈值 + 低分结果字面重合度兜底，降低无关召回。
- **多 Agent**：只读子 Agent 的工具清单里没有写工具；写操作子 Agent 只有在用户确认后才获得写权限。
- **引用溯源**：回答里的 `[资料N]` 对应前端「参考资料」卡片；模型漏写时后端自动补来源。
- **知识库定位**：`backend/data/kb/` 是演示用实验室政策库，不是某所学校的官方制度；收费、违规、化学品等条款是制度说明，不代表预约系统已经实现对应功能。
- **评测**：见 [backend/eval/README.md](backend/eval/README.md)，包含 30 条评测集、检索命中率、问答准确率、RAGAS，以及工具边界、设备归属、并发锁的回归测试。

快速跑检索评测（不需要大模型）：

```bash
# 在项目根目录，使用你启动后端的 Python 环境
python backend/eval/eval_retrieval.py --split accept --threshold 0.5
```

快速跑回归测试（不需要大模型）：

```bash
python backend/eval/test_tool_boundary.py
python backend/eval/test_reservation_ownership.py
python backend/eval/test_reservation_lock.py
```

### 评测结果（示例）

以下结果基于 DeepSeek + 当前 10 篇政策库 / 38 个切片，可用 `backend/eval/` 复现：

| 指标 | 结果 |
| :--- | :--- |
| 检索命中率（20 条验收） | 19/20（95%）；旧版打分口径 15/20（75%） |
| 问答准确率（20 条，含 5 条无命中） | 20/20；无命中拒答 5/5 |
| RAGAS（15 条可回答题） | 忠实度 0.967，上下文召回 1.0 |

旧版对比：

```bash
python backend/eval/eval_retrieval.py --split accept --threshold 0.5 --legacy
```

完整的 QA / RAGAS 命令见 [backend/eval/README.md](backend/eval/README.md)。

## 本地运行

### 1. 准备数据库

先在 MySQL 中创建数据库 `lab_agent`（表结构会在后端首次启动时自动创建）。

### 2. 启动后端

```bash
cd backend
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -r requirements.txt

# 复制配置模板并填写真实的数据库、登录密钥与 AI 接口信息
# Windows: copy .env.example .env
# macOS / Linux: cp .env.example .env

uvicorn app.main:app --reload
```

后端地址：<http://127.0.0.1:8000>，接口文档：<http://127.0.0.1:8000/docs>。

> 首次启动时会加载 Embedding 模型并构建知识库向量索引，可能需要几分钟，请耐心等待。

### 3. 启动前端

```bash
cd frontend
npm install

# 复制配置模板
# Windows: copy .env.example .env.development
# macOS / Linux: cp .env.example .env.development

npm run dev
```

前端地址：<http://127.0.0.1:5173>

## 安全说明

- 真实的 `.env` 文件（含数据库密码、JWT 密钥、AI 接口密钥）已被 `.gitignore` 排除，不会提交到仓库。
- 用户上传的文件（`backend/uploads/`）和本地生成的向量索引（`backend/data/chroma/`）同样不会提交。
- 部署到公网前，请务必更换默认密码与密钥，并限制上传目录的访问权限。
