# 实验室预约与智能助手系统（Lab Agent）

一个基于 Vue 3 + FastAPI 的实验室与设备预约管理系统，内置基于知识库检索的 AI 问答助手。

## 功能

- 用户注册、登录（JWT 鉴权），支持普通用户与管理员角色
- 实验室管理：新增、编辑、删除、查询
- 设备管理：设备与实验室绑定，预约设备时自动占用所属实验室
- 预约管理：提交预约、管理员审核、取消预约、过期自动处理
- 文件上传：支持图片与文档上传
- AI 助手：基于知识库文档的检索问答（RAG），支持流式输出与工具调用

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
│   ├── data/kb/        # 知识库文档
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
