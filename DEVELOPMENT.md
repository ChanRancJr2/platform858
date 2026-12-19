# 858 本地工程

当前只提供本地服务状态页。FastAPI 直接提供 React 构建产物。无需数据库、容器、模型或真实凭据。网页和 API 同源，不启动 Vite 开发服务器。只在本机回环地址测试，无登录或业务数据。

## 从项目根目录开始

Windows PowerShell，需 Python 3.12、uv、Node.js 24、npm 和已安装的 Edge。首次获取依赖需要访问包源，之后可使用本地缓存。执行前确认当前终端无 DATABASE_URL，误带连接串时应用会拒绝启动。不要粘贴连接串到日志或会话。

~~~powershell
Set-Location backend
uv sync --locked --no-python-downloads
Set-Location ../web
npm.cmd ci --ignore-scripts --no-fund --no-audit
npm.cmd run build
Set-Location ../backend
.\.venv\Scripts\python.exe -X utf8 -m pytest
Set-Location ../web
npm.cmd test
Set-Location ..
~~~

每一步成功后再继续。无 Edge 但已安装 Chrome 可在测试前设 `$env:BROWSER_CHANNEL='chrome'`。浏览器测试用临时回环端口，结束时关闭进程。修改前端后重新构建并重启 API。

## 启动和停止

~~~powershell
Set-Location backend
$env:APP858_ENV='local'
.\.venv\Scripts\python.exe -X utf8 -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8580 --no-access-log
~~~

打开 [服务状态](http://127.0.0.1:8580/)，点「重新检查」。在原终端按 Ctrl+C 停止。开发环境只接受 local 或 test。禁用默认访问日志以免请求参数进入日志，应用按请求标识、路由模板、状态码和耗时写结构化记录。

| 请求 | 当前预期 | 反例 |
|---|---|---|
| GET /api/v1/health/live | 200，alive | 请求失败时清除旧成功状态 |
| GET /api/v1/health/ready | 503，UNAVAILABLE | 未接入业务依赖，查询参数不能跳过检查。200 配错误响应体也不能显示就绪 |
| GET / | 构建后返回页面 | 未构建则仅提供 API。空白页查浏览器网络面板中的脚本状态和 Content-Type |

[API](backend/app/main.py) · [后端测试](backend/tests/test_health.py) · [页面](web/src/main.tsx) · [浏览器测试](web/tests/status.test.mjs)

当前应用不连接数据库，停止本地进程即可退出。不要在有业务身份或真实资料的环境使用本入口。

## P04.2 离线迁移预检

在 backend 目录完成上面的锁定依赖同步后执行。以下命令独立生成供评审的文本，不能顺序提交给数据库。无需 PostgreSQL 服务或连接串。

~~~powershell
$env:APP858_ENV='test'
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_migrations.py
.\.venv\Scripts\python.exe -X utf8 -m alembic upgrade head --sql
.\.venv\Scripts\python.exe -X utf8 -m alembic downgrade 0001:0000 --sql
.\.venv\Scripts\python.exe -X utf8 -m alembic -x restore=held upgrade 0000:0001 --sql
~~~

- [环境入口](backend/migrations/env.py) 只允许离线生成，拒绝连接配置及未知恢复选项。[测试](backend/tests/test_migrations.py) 解析 PostgreSQL 语句与匿名过程块，校验当前子集的父表、引用目标、列类型、索引及条件。运行时不读取项目外的设计材料。
- 0000 只保留独立的 public.platform858_revision 版本记录。[0001](backend/migrations/versions/0001_identity_tasks.py) 使用[冻结的 19 表定义](backend/migrations/versions/0001_identity_tasks.sql)，供身份、会话与任务领取实验。版本表另计。没有向量列，无需加载扩展。
- 从 0001 回到 0000 只把业务模式改名为 p032_v1_held。保留副本存在时拒绝重建，恢复预览须明确给出范围与 restore=held。禁止退到 base。实际回退前还须停写、排空连接、收回权限并校验版本与备份。改名本身无法使现有访问权失效。
- 依赖解析通过只证明预览符合约定。尚未验证真实角色权限、并发、锁、迁移执行与还原。离线脚本遇错可能已有部分输出，应丢弃该次全部输出。
