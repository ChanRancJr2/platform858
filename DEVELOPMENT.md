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

当前无迁移或持久化数据。回退时停止本地进程即可。不要在有业务身份或真实资料的环境使用本入口。
