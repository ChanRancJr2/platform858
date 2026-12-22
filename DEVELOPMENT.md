# 858 本地工程

默认启动只提供本地服务状态页。文末另有合成桌面演练和离线容器交付入口。FastAPI 直接提供 React 构建产物。无需数据库、容器、模型或真实凭据。网页和 API 同源，不启动 Vite 开发服务器。只在本机回环地址测试，无登录或业务数据。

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

## P04.3 隔离数据库演练

仅限明确获准的本机隔离实验。常规 pytest 不自动发现 [postgres_lab.py](backend/tests/postgres_lab.py)。在 Windows Docker Desktop 的 desktop-linux 上使用已有的 postgres:17.11-alpine，要求本机 Python 3.12 虚拟环境已按锁文件同步。请使用单独的 PowerShell 终端，在 backend 目录运行。

~~~powershell
$env:APP858_ENV='test'
$env:APP858_LAB='disposable'
.\.venv\Scripts\python.exe -X utf8 -m pytest -s -x --tb=short tests/postgres_lab.py
~~~

- 不接受外部数据库配置。使用随机数据库名和临时口令，端口只绑定 127.0.0.1，数据在 tmpfs 中，不挂载主机文件。正常退出及断言失败均通过 finally 按本次创建的完整容器 ID 销毁并复查。宿主异常中断时需另核本次容器是否残留。
- 使用真实事务验证迁移中断、隔离改名、恢复和前版错误。常规 Alembic 入口仍只渲染 SQL。恢复保留同一表和行，不能推断已完成备份灾备演练。
- [领取和写回](backend/app/claims.py)只用于已受理、单步、无外部副作用的 verify_input 合成任务。受理证据和当前恢复批次由可信调用方给定，不接受浏览器传入。调用方在 READ COMMITTED 短事务中先核身份范围再锁委托、任务和步骤，提交成功后才可开始工作。撤委托必须先锁同一委托父行。实验不派发模型或外部任务。
- 竞争对照使用 pg_blocking_pids 验证真实阻塞，再让先到者分别提交与回滚。另测写回权唯一、迟到与重复完成、普通登出、撤权后重授、错机构和只读角色。模拟接管直接设置资格，不包含恢复调度器。

### 只读任务查询的对照

只有显式注入测试环境的 TaskAccess 时才挂载 GET /api/v1/tasks/{task_id}。调用入口见 [snapshots.py](backend/app/snapshots.py)。从合成会话查摘要、当前账号和时限，再核受理凭证、当前权限与任务；浏览器传来的身份不参与授权。测试通过 ASGI 驱动真实数据库查询，不提供登录接口或默认测试账号。普通启动仍不连数据库。

实验检查会话无效返回 401、任务不可见返回 404、依赖无法验证返回 503。阻塞试验分别让另一事务提交或回滚，并在等待期间撤岗。旧会话、旧授权、旧写入资格需要分开验证。只读角色拒写试验只覆盖实验账号，未验正式环境最小权限部署。

## P04 全量检查与会话实验

在 Windows PowerShell 从仓库根执行。普通流水线仅运行本地构建、状态页和常规后端测试。脚本通过 npm ci 重建 web/node_modules，请保留依赖变更在清单和锁文件里。先检查执行权限与来源，使用没有业务连接配置的新终端。

~~~powershell
.\scripts\check.ps1
~~~

在明确允许一次性实验后，加 -WithLabs。另加 -Offline 表示仅使用本地依赖缓存。需本机 Docker Desktop 的 desktop-linux、已有 postgres:17.11-alpine 和 redis:7.4-alpine 镜像以及受支持的 Edge。脚本不拉镜像。任一步失败都令流水线失败。

~~~powershell
.\scripts\check.ps1 -WithLabs -Offline
~~~

- [浏览器联调](web/tests/session-lab.mjs)在真实回环端口加载 [React 会话页](web/src/SessionLab.tsx)，通过 FastAPI 访问临时 PostgreSQL。先构建网页再运行数据库实验。普通应用不提供 /session-lab 或认证入口。
- [会话生命周期](backend/app/sessions.py) 仅供合成账号使用。每次实验从随机高熵访问密钥的摘要建立单一身份，未接真实人员或密码。浏览器仅在登录时提交密钥。写请求核对固定来源、Host、绑定 Cookie 的 CSRF 令牌。服务端生成新会话，仅登记摘要。空闲 15 分钟、绝对期限 8 小时均为实验参数。
- [实验角色](backend/tests/lab_roles.sql)分开认证、只读任务和 Worker 数据库连接。管理连接只在实验中使用，配置角色、初始化或注入故障。旧版并发用例仍使用临时库管理连接。验证行锁需要的列权限时，用触发器拒绝实际更新不可变主键。实验角色只隔离能力，不具备独立租户级行隔离。正式授权还须由业务层复核。
- [Redis 对照](backend/tests/redis_lab.py)每例独占临时容器。只访问映射到回环的随机端口，使用临时口令、内存数据目录和受控镜像。没有启动时连接既有 Redis 的路径。对照 Redis 的过期、退出、权限版本、服务中断。正常应用不依赖 Redis。
- 执行完毕后不保留数据库、登录入口或会话。只读排查可用 docker ps -a --filter name=lab858_。异常关机后应先核准归属，切勿按前缀批量清理。这些测试不证明生产 TLS、账号管理、多副本密钥轮换或备份恢复能力。

## P05 材料版本与用途许可

- 在 backend 目录按上文设置 APP858_ENV 后，可用 Alembic 预览 0002。head 包含 27 张业务表，0001 的 19 表验证独立保留。普通启动不连接实验服务。
- [0002 迁移](backend/migrations/versions/0002_material_permits.py)只新增 8 张表，回退将它们一起转入 p05_held。先停写、核权、确认恢复依据。遇到留存表拒绝重建，显式恢复将原对象移回。只允许单步指定恢复范围。
- [登记](backend/app/registration.py)处理已登记来源的 PDF 新版和有序定位，重放用相同版本号与完整字段比对。失败回滚至保存点。只接收已核验的元数据与引用，不读取实际文件或计算内容摘要。
- [许可](backend/app/materials.py)是内部整版用途校验。调用方负责验证经办人权限、委托与受众。候选只取指定解析版前 100 个段号，实际取用前须在同一个短事务中再检查。Redis 适配器仅在实验中使用。未提供公开接口、正式获准集合、模型调用或整批发布切换。

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -m alembic upgrade 0001:0002 --sql
.\.venv\Scripts\python.exe -X utf8 -m alembic downgrade 0002:0001 --sql
.\.venv\Scripts\python.exe -X utf8 -m alembic -x restore=held upgrade 0001:0002 --sql
~~~

在项目根目录运行前文全量检查，可包含 [P05 联调](backend/tests/material_lab.py)。单独练习会话冲突可在满足同样的容器条件时运行 .\scripts\redis-practice.ps1。它先提高账号版本，再对一个新会话执行删除。记录两次续期结果、剩余时间和再次校验状态，勿分享凭据。练习与全量流水线分开计数。

## P05.2 本地部署验证

入口仍为项目根目录的 .\scripts\check.ps1 -WithLabs -Offline。完整检查需 Docker Desktop 的 desktop-linux、Compose v2 或更高版本且支持 up --wait，已缓存的 PostgreSQL、Redis 镜像及前文工具链。未指定 -WithLabs 的常规检查不会启动服务容器。

- [部署定义](deploy/compose.verify.yaml)由[隔离启动器](backend/tests/compose_database.py)提供随机项目名、临时凭据和回环端口。强制本地镜像，数据目录仅在内存。数据库健康后渲染和执行迁移。0003 业务模式共 50 表、122 外键，增加实际采用、继承、送审、交付、撤回及外键所需依赖。回退 0003:0002 转入 p05_impact_held，显式恢复使用 -x restore=held upgrade 0002:0003。停写和备份要求不变。
- [回环测试](backend/tests/impact_lab.py)通过已安装的 Uvicorn 和临时只读数据库角色启动 HTTP 服务。GET /api/v1/suspensions/{suspension}/impact 只接受本次运行生成的凭据，按绑定机构查证据标识与交付状态。普通启动不会开放该接口。未配置任何外部渠道调用。
- 就绪探针要求版本 0003 及全部查询表可读。撤销读取权限时业务和就绪均返回 503，存活仍为 200。Web 线程结束后停止 Compose 并核实临时资源清理。意外中断时仅检查本次随机项目名，不按前缀批量删除任何资源。
- 单独回归可在 backend 目录设置 APP858_ENV=test、APP858_LAB=disposable，运行 .\.venv\Scripts\python.exe -X utf8 -m pytest -s --tb=short tests/impact_lab.py。该检查也会自动完成部署和清理。

## P05.3 送审对账、学情快照与故障恢复

执行 .\scripts\check.ps1 -WithLabs -Offline 可重建、验证并清理一次性环境。0004 从 0003 增加五张表，受限的 learning_batch 保存合成输入与输出或拒收原因。回退 0004:0003 将五表转入 p05_reports_held。显式恢复使用 -x restore=held upgrade 0003:0004。禁止在有留存表时直接重建。

- [送审追查](backend/app/impact.py)同时对照实际采用、送审明细和成品版本。submission_gaps 返回未核目标、计数或序号异常、漏项及外来项。即使缺少明细，也按成品找到需追查的交付。接口只提供追查信息，不能直接发起外部撤回。
- [K024 合成输入](backend/tests/k024_k30.csv)的每个位置、时间和题号均为复现实例。只处理受信教学来源导出的课程内单人、单知识点完整批次。按 first.v1 在服务端计算，时间区间左闭右开。教师签认信息与角色绑定来自实验夹具，尚未对接正式教务系统。
- [回环联调](backend/tests/report_lab.py)使用测试配置 GET /api/v1/learning/K024/skills/KP-032?window=30d，可追加 revision=1。放行须重新查会话、岗位和课程成员资格。只返回聚合结果。未发布 pending，空分母返回 null，掌握概率始终为空。默认应用不暴露此测试接口。
- [快照发布](backend/app/reports.py)记录请求摘要。原请求号及同一载荷可重放，不同载荷需新请求号。行数、范围或数据形态异常按批隔离。处理错误后用新号和上次合格修订号重新提交。旧版回放不覆盖现版。
- 独立验证命令在 backend 目录执行，设置 APP858_ENV=test 和 APP858_LAB=disposable 后运行 .\.venv\Scripts\python.exe -X utf8 -m pytest -s --tb=short tests/report_lab.py。使用 Compose 临时数据库、受限查询角色和本机回环 Web。测试内 pg_dump 仅导出本次临时库至内存，pg_restore 只还原到同容器新建的空库。先注入损坏归档并验证没有残留表，再还原完整归档，作废旧会话，复算结果，校验隔离记录。不会留下备份文件或常驻服务。此项验证不涵盖文件存储、跨机容灾或实际业务库恢复。

[报告页](web/src/LearningReport.tsx) 只在注入测试服务时开放 /learning-lab。[Edge 用例](web/tests/learning-lab.mjs) 为两种身份各建独立浏览器上下文，注入合成会话，核对快照号、上下版切换、窄屏布局和失权后的清屏。会话签发另由 P04 浏览器用例验证。单独验证报告页前须先在 web 目录完成 npm.cmd run build。浏览器不会接收数据库密码或原始作答明细。

## P06.1 授权检索与招生候选

- [0005](backend/migrations/versions/0005_search.sql) 新增获准集合、来源决定、去重成员、检索轮和逐路明细。共 60 张业务表、149 条外键。停写并留备份后，单步回退 0005:0004 将五张表移到 p06_search_held，直接重建会被拒绝。核对留存表、任务版本与现权后，使用 -x restore=held upgrade 0004:0005。恢复证据不会自动重开访问。普通启动继续关闭实验接口。
- [检索](backend/app/retrieval.py) 仅处理服务器限定的合成文本与固定向量。BM25 单字和英文数字词项，精确余弦，RRF 取前 5。正分入榜，名次从 1 开始，同分按段号。模板只引用事先核准的条件与目标。五渠道均为文字占位候选，不含成片和发布操作。未安装向量扩展或模型。
- [任务](backend/app/admissions.py) 绑定一个授权简报、输入版本、尝试和许可版本。实验假定版本目录与简报由可信上游冻结，内容按引用从受控内存取得。离开数据库锁后计算，写入前重新核对全部成员与权限。成功一次写入结果和有序依据。确定拒绝时关闭匹配尝试。数据库故障回滚，先查原任务。未接模型或带外部效果的操作，禁止将该重试方式套用到未明调用。
- [候选查询](backend/app/admissions_api.py) 在注入测试数据时提供 GET /api/v1/drafts/{rid}。按当前会话、受托身份、整版许可、历史版本、候选摘要和引用顺序复验。只返回候选及引用坐标，不返回原始语料、词频和向量。正文在实验进程内，重启后不能靠数据库摘要还原原文。
- [W11-SIM 1.0](backend/tests/w11_sim.csv) 全部为 2026-12-19 的合成样例。以结构化夹具执行两轮，保留待人工复核字段。运行时校验清单指纹，发现缺题、错版或两轮观察不一致时阻断。仅有规则及检索测试证据，未测真实语义检索、视听理解或生成质量。

完整复验在工程根运行 .\scripts\check.ps1 -WithLabs -Offline。单独运行下列命令需先按本文安装锁定依赖。只有最后一条启动一次性 PostgreSQL 与回环服务。

~~~powershell
Set-Location backend
$env:APP858_ENV = 'test'
.\.venv\Scripts\python.exe -X utf8 -m pytest -s --tb=short tests/test_retrieval.py tests/test_w11.py
$env:APP858_LAB = 'disposable'
.\.venv\Scripts\python.exe -X utf8 -m pytest -s --tb=short tests/retrieval_lab.py
~~~

## P06.2 PostgreSQL 向量精确检索

保留 0005 的 PostgreSQL 17.11 Alpine 对照环境。0006 需要已缓存的 linux/amd64 镜像 pgvector/pgvector:1.0.0-pg17-bookworm。运行前核对 [Compose 覆盖文件](deploy/compose.vector.yaml)的镜像摘要。脚本禁用拉取，核对实际容器镜像和内存挂载。无此镜像时仍可只运行 -WithLabs 验证原路径。

~~~powershell
.\scripts\check.ps1 -WithVector -Offline
~~~

该命令包括默认、浏览器、原数据库和新增的向量实验。单独验证可在 backend 目录按上节设置两个测试环境变量后运行 .\.venv\Scripts\python.exe -X utf8 -m pytest -s --tb=short tests/vector_lab.py。使用合成材料及二维固定向量，未下载模型。

- [迁移 0006](backend/migrations/versions/0006_vectors.py) 核 public.vector 1.0.0，新增 index_release 与 member_feature。单步回退 0006:0005 将两表移入 p06_vector_held，保留扩展及数据。停写、核对同批依据和现权后用 -x restore=held upgrade 0005:0006 恢复，禁止盲目重建或移除扩展。普通 PostgreSQL 镜像只执行到 0005。
- [特征和检索](backend/app/vector_search.py) 按索引版固定编码器、维度、词频、向量与来源摘要。先在查询中限定同版获准段，再执行精确余弦。只把本轮允许的特征用于 BM25 统计，按相同的 RRF 规则融合。为逐项核对，当前将整组获准特征返回 Python，成本随成员数和维度增长。限定在小集合。
- [招生任务](backend/app/admissions.py) 由可信上游提供固定清单和特征摘要。指定向量版时不自动切回内存。条件与目标才读正文，模板和引用仍在交付前重验。版本数据由受控构建者负责，实验写入与只读查询分开。真实编码器、生产冻结权限、跨机恢复另验。
- [独立联调](backend/tests/vector_lab.py) 涵盖同索引内教学专用干扰、错维和无效值、权限故障恢复、跨版隔离、迁移留存、回环撤权。W11-SIM 1.0 固定 K=5 对照 Python 与数据库计算，五个检索场景重建临时索引，其余十一项双跑结构化控制检查。未用真实模型和媒体。

## P06.3 调用预算、超时查证与回交恢复

项目根执行 .\scripts\check.ps1 -WithVector -Offline。新增 [网关联调](backend/tests/call_lab.py) 复用已缓存的 pgvector 镜像，独占一个临时 Compose 项目和回环端口。单跑时在 backend 设置 APP858_ENV=test、APP858_LAB=disposable，执行 .\.venv\Scripts\python.exe -X utf8 -m pytest -s --tb=short tests/call_lab.py。只用 CALL-SIM 1.0 合成委托和同进程固定输出，不调用商业模型、不开放外部路由。

- [0007](backend/migrations/versions/0007_calls.sql) 增加 11 表。停写、记录未明调用与预算、备份后，0007:0006 将各表留在 p06_calls_held。禁止直接重建。单步 -x restore=held upgrade 0006:0007 后先查原调用、有效批次、当前授权、接收及计量凭据。降级程序不能接管这些任务。
- [调用](backend/app/gateway.py) 固定任务输入和步骤内动作。准备、预留、发出、入口接收、开始、终报、候选与交接、确认各有独立边界。任务交付完成前不返回正文。历史证据为摘要及来源引用，生成内容不保存在日志里。已发出后超时查原号，禁止自动重发。受信编辑对确认失败的单一生成动作审批重试，重新核权和预算后创建新尝试。未提供生产审批接口。
- [计量](backend/app/metering.py) 与[账本](backend/app/call_ledger.py) 按任务、步骤顺序加锁，锁后复算次数、序列化输入字节及模拟输出单位。用量协议为单个主来源的累计、增量或完整终值。缺尾、缺序保留上界，矛盾和超额阻止新申请。合成费用按执行身份和整数分对账，与模型报告分列。
- 恢复演练只在同一临时容器新建空库，pg_dump 和 pg_restore 走内存。恢复后先撤销会话及写资格。仅验证证据与未明阻挡，不自动放开写入。未实现跨机、文件配对、真实供应商回执与真实 Token 计价。

## P06.4–P06.6 历史实验

本地 CPU 模型实现留在 f6164a6 供查证。当前版本不安装、不启动、不回退到本地模型。原有 WithBge、WithLexical（依赖 BGE）和 WithQwen 会明确拒绝。已有缓存不纳入工程，向量索引禁止跨编码器复用。WithVector 仍会使用合成数据验证数据库与子进程故障。

## P06.7　可选的本机补件与费用演练

Windows x64、CPython 3.12，沿用本页离线工具链、镜像和 D101 一次性测试环境。备齐 [Agent 增量清单](backend/requirements-agent-win.txt) 逐项指定版本和 SHA-256 的官方 PyPI wheel 至项目 .local/p067/wheels。可将 APP858_AGENT_HOME 指向包含 wheels 的目录。仅用无数据库、无追踪凭据的干净终端。执行 `./scripts/check.ps1 -WithAgent -Offline`。包含默认、一次性库、向量、网关及生成故障测试，无需本机模型权重。脚本使用独立 .local/agent-check 环境，离线同步基础锁并核验增量包。

[Agent](backend/app/agent_review.py)只接受服务端准备的单来源任务，在原任务与许可锁内复核。中断保留摘要、工具名和检查点，返回调用方后不持数据库连接等待。恢复时重新检查，业务调用仍须原网关独立预留和验权。无自主发布、无模型选工具。[实验](backend/tests/agent_lab.py)只在隔离临时库创建 agent_lab，结束删除该实验模式，业务迁移仍为 0007。[费用演练](backend/app/cloud_rehearsal.py)按隔离库策略表设置月预算、告警和停发百分比，缺配置拒绝。只有合成预占和结算，无 API 密钥和云端传输。回退时移除 -WithAgent 即可。

## P06.8 云端推理契约预验

全部模型推理仅面向云端，数据库、权限、向量距离和业务校验继续本地运行。当前不读取密钥，不发送请求。[固定合成协议](backend/app/cloud_contracts.py)仅生成北京站文本、嵌入、重排请求结构，验证模拟响应。用量缺失保持未知。向量使用独立的模拟编号和 512 维，不能混用旧 BGE 或未来真实索引。-WithAgent 包含临时 pgvector 的合成排序验收。云端传输、全链路授权和真实计费须另验。

## P06.9 独立的百炼通用 API 验证

在仓库根目录运行以下命令，仅核对固定请求路径，无网络、无凭据。需要已按本文同步的 backend 虚拟环境。

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -X utf8 -m app.cloud_probe chat
.\.venv\Scripts\python.exe -X utf8 -m app.cloud_probe embedding
```

在 backend 目录执行 `.\.venv\Scripts\python.exe -X utf8 -m app.cloud_probe chat --check-key` 可在交互终端隐藏输入并仅诊断格式，不发请求或写回执。不得附带 --live。通用密钥可含英文句点分段，保持原值。format_ok 不代表已鉴权。若曾泄漏，先在供应商控制台撤销或轮换，只使用新密钥。若终端出现 key_empty 或 key_paste_failed，可在 --check-key 或 --live 之后加 --dialog，弹出本机 Tk 掩码框。使用 Ctrl+V，看到星号后确认。取消不会发送。只反馈诊断代码。已有记录或 receipt_error 应先核原账，勿删除动作文件重试。

[验证入口](backend/app/cloud_probe.py)独立于业务后端，不被检查脚本自动实调。只有手动加 `--live` 并在交互终端确认才会发起一次合成请求。仅使用华北 2（北京）百炼通用 API，拒绝 Token Plan 专用凭据。先核对赠额剩余量、有效期与免费用完即停。程序无法查询账户赠额或保证供应商侧零费用。禁止粘贴密钥到命令行、日志或聊天。没有网络重试或重定向。每个模型在当前工作区 .local/p069/probes 中独占创建一份动作记录。任何超时、拒绝、未知用量或异常退出后先核原始账单与用量，不能换副本重发。仅保存动作号、模型、状态、HTTP 状态、可核回执号与计量，不记密钥、正文或向量。该操作不修改生产索引或业务调用账本。

## P06.9 北京通用凭据复用与六项目清单

在 Windows 项目根目录运行 `.\scripts\setup-cloud.ps1`。本机开发需有已同步的 backend 虚拟环境与 Tk。窗口提供六个项目、模型清单、密钥与验证三页。[映射](backend/app/cloud_directory.py)只描述规划，不授予模型访问权。六项目由 04 统一负责调用，当前实调范围仅限原有两个合成探测。

[配置窗口](backend/app/cloud_setup.py)支持仅保存、保存并验证待测项、删除本机副本。已保存后两项留空可复用。验证仅由用户在本机明确确认额度后触发。已有回执不重发，未明先核账。历史通过记录不证明轮换后的新凭据拥有相同权限。删除本机凭据不撤销云端 Key，也不删除回执。

[凭据存储](backend/app/cloud_vault.py)用 Windows 当前用户 DPAPI 加密空间 ID 和通用密钥。仅将加密字节写入被 Git 忽略的 .local/p069/beijing.dpapi，回读核对后原子替换。其他以同一用户权限运行的进程仍可能解密。不要同步 .local、记录密钥或提交凭据。开窗不解密，不自动联网。只用于本机开发，其他主机和生产环境需单独配置。

## P06.10 固定合成材料的端到端评测

在工程根执行 `.\scripts\check.ps1 -WithAgent -Offline`，沿用上文的本地 wheel 缓存和一次性数据库要求。默认回归、向量实验与 Agent 实验均不访问模型服务。[平台联调](backend/tests/platform_lab.py)覆盖 512 维向量、精确余弦与 BM25、证据排序、预算、摘录、候选交接和 HTTP 撤权。超时禁止重发，撤权前后均不得绕过交付校验。模拟向量和真实向量的版本标识分开。

从 backend 目录在已同步的开发环境运行 `.\.venv\Scripts\python.exe -X utf8 -m tests.review_report`，生成本机 .local/p06-offline/index.html 与图卡、字幕、文稿和逐题记录。已有输出不覆盖。已有完整实测回执时可加 `--include-receipts` 单独生成 .local/p06-report。此命令只读回执，不发送请求。逐题用时为单次回放，人工质量、工时和实际费用另核。媒体仅处理标注轨，图卡与文稿均为待审模板。可信问答限白名单意图与同版获准事实。

[一次性实测](backend/tests/beijing_once.py)仅限获准的北京开发机。前提为本人确认两个模型赠额充足、免费用完即停、仅三题合成材料，并有单次授权。普通检查脚本不设置 APP858_P0610_ONCE 或收集该文件。授权操作员在独立进程设 APP858_ENV=test、APP858_LAB=disposable、APP858_P0610_ONCE=confirmed-beijing-free-only，使用 backend 虚拟环境运行 `python -X utf8 -m pytest -x --tb=no tests/beijing_once.py`。禁止在其他副本重跑。三次向量批次只取程序内固定字符串，每次三条，独立记录。三次 qwen-flash 摘录通过 0007 账本，要求匹配精确引用及终报。每次至多 256 输出 token。外部请求没有自动重试或重定向。独占目录 .local/p0610 保存操作摘要与固定合成样例的结果，保留原件。此锁只覆盖同一工作区，跨机器或生产需共享调度与持久账本。

回退时关闭本次实验入口，保留回执按原动作对账，不复用已撤权草稿。可在独立副本回到上一个凭据管理提交运行离线检查。没有生产迁移、默认模型切换或新增依赖。

## P06.11 合成板书与语音回环

Windows、Edge 与 Playwright 环境使用已安装的 web 依赖。工程根运行 `node web/tests/media-board.mjs` 生成固定板书和截轴反例。输出目录 .local/p0611-input 采用独占写入。不同的字体和浏览器可能影响 PNG 字节，版本不匹配需要重新审图。运行 `node web/tests/media-preview.mjs --smoke` 用测试音在浏览器内验证封装和解码。默认 pytest 使用合成响应，覆盖并发提交、超时、公式符号、限定语、截轴和音频完整性。

在 backend 虚拟环境运行 `python -m app.media_batch` 查看工作区回执。实测使用已安装 requirements-agent-win.txt 锁定 websockets 的隔离解释器，入口另需 `--confirmed-free-only`，仅限经授权、逐型号确认北京赠额和免费用完即停之后使用。计划七次，依次为一张公式识别、两张画面理解及两对实时朗读和转写。输入限定为固定板书、短句和本批流式音频，图像和 WAV 直接传 Data URI。qwen4-max 负责公式与画面，qwen-audio-3.1-realtime-flash 经 WSS 发起单轮朗读，qwen3-asr-flash 回听。每个动作发前写盘，首个异常停止。保留 .local/p0611 及原动作，按原回执查证。

全批核验通过或既有示意句完成听校后，根目录执行 `node web/tests/media-preview.mjs --export`，重新核对动作、请求摘要和产物，合并两段单声道 WAV，按采样数生成字幕。浏览器将带字幕的板书与音轨封装为 WebM，复查画幅、两段声音、字幕底色切换及音频时长后保存本机待审样片。仅第二句“仅做示意”与“仅作示意”的同音差异支持听校样片。原动作、输入、响应摘要、音频和原文须与独立听校记录逐项一致。严格验收仍拦截该差异，原始回执与计量状态独立保留。导出只读历史数据。时间点表示分段边界，逐字对齐需另验。回退到 28ef560 可停用该入口，保留本机历史。

## P07.1 · 两来源创作与营销联调

默认离线复验在项目根运行 `./scripts/check.ps1 -WithAgent -Offline`。沿用已有开发锁、离线增量包和已有容器镜像，只在临时 Compose、回环端口使用合成数据。新增 [campaign_lab](backend/tests/campaign_lab.py) 走一次性 0008，缺省使用固定分镜和合成摘要。浏览器需本机 Edge 和 Chrome，测试自行启动和关闭服务。仅测试配置装配 /campaign-lab 与 GET /api/v1/campaign/deliveries，匿名请求拒绝。该页只展示服务器指定批次的交付进度，无外部写入。

[新迁移](backend/migrations/versions/0008_campaign.sql) 在 0007 上增加 14 张表。交付观察、确认分开。咨询与报名档、报送、凭据、核实决定、账项分别记录。唯一身份采用机构、签发范围、原号。只在内部已核身份、岗位和分派的受信调用中使用 [审批](backend/app/campaign.py) 和 [核款](backend/app/enrollment.py)。写入命令未向浏览器开放。每次使用独立的 READ COMMITTED 事务，异常回滚。平台未接入真实支付或发稿。授权、原始材料、模板首件和人工决定在测试中由合成夹具提供。

**回退与恢复**　沿用离线 SQL 预览。0008:0007 将新增表移入 p07_campaign_held，禁止直接重建。停写、备份、排空连接、隔离留存表权限，再用 -x restore=held upgrade 0007:0008 的审阅稿恢复。核对原账表与行、会话现权、实际采用及未明交付。原结果未知只查询原号。旧版应用不消费留存表。仅隔离库实测迁移，未演练生产备份。停用本轮应用可切回 4e277fa 的独立副本，保留媒体目录和历史记录。

### 可选媒体验证

仅在具备原合成音频的受控开发机运行。输入为 .local/p0611/tts-0.wav 和 tts-1.wav 两句示范音，严格核摘要。无内置音频和二进制下载，缺失时停止，禁止重发历史请求。Windows 本机安装 Microsoft YaHei、已有 web 依赖、Edge、Chrome，手动指定已审 FFmpeg 程序绝对路径到 APP858_FFMPEG。本次验证使用 imageio-ffmpeg 缓存的 Windows 9.0.2，脚本只接受固定摘要。不要面向不可信上传文件开放本实验。只处理本机生成的固定输入。

在项目根的新 PowerShell 终端执行以下命令。每次换全新的 p07-* 输出名，出错保留目录，不覆盖历史。每步成功后执行下一步。

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -X utf8 -m tests.course_sources $env:APP858_FFMPEG p07-source
.\.venv\Scripts\python.exe -X utf8 -m tests.course_lab $env:APP858_FFMPEG p07-source p07-cut2
.\.venv\Scripts\python.exe -X utf8 -m tests.course_gallery p07-cut2
Set-Location ..
node web/tests/course-gallery.mjs p07-cut2
Set-Location web
npm.cmd run build
Set-Location ..\backend
$env:APP858_ENV='test'
$env:APP858_LAB='disposable'
$env:APP858_COURSE_RUN='p07-cut2'
.\.venv\Scripts\python.exe -X utf8 -m pytest -s --tb=short tests/campaign_lab.py
```

长时输入是静态自习课件和稀疏口播。使用 FFmpeg 输出流信息作固定文件断言，scdet 只提镜头边界。章节、讲师、语音和知识点来自标注。未运行整课 ASR、说话人分离、视觉模型或通用 FFprobe 解析。完成后读取 .local/p07-cut2/index.html、report.json、字幕和关键帧。注意 DY-B-r1 为故意退修的无口播反例。额外画幅和退修版本均不新增作品。示范成片不代表运营正式签发。

04 模型目录支持记录操作者报告的用完即停状态。设置记录只作用于清单，不能证明剩余额度、供应商可用性或当前批次授权。原有实调入口、固定题集和实发限制保持不变。

故障注入仅用新建的合成副本。V-02 的内容摘要不一致时应报 changed source。V-01 已完成则其独立清单 V-01-complete.json 与成片可继续核查。核实原片、授权和原动作后，可在 backend 目录执行 `./.venv/Scripts/python.exe -X utf8 -m tests.course_lab $env:APP858_FFMPEG p07-source p07-restored p07-interrupted`。最后一个位置参数为保留完好 V-01 的本机实验目录。恢复时比对输入、配方和产物摘要，在新目录复用第一份，再处理第二份。限同一开发机受控合成文件，不能把自带摘要的外部目录当作可信清单。完整重编码后的容器字节可能变化，重新登记版本和许可。

## P07.2 营销工作台与隔离演示

本机演练复用已安装的 Python 3.12 锁定环境、web 依赖、Edge 和已有的 pgvector 镜像。须保持本机 Docker 引擎可用，其他项目容器无需启动。清除外部服务配置后在项目根运行。没有合成文件时，省略 CourseRun 即可做元数据演练。指定的目录由上节课程工具生成，限本机受控合成素材。用外部目录替代前必须另做准入和校验。

```powershell
.\scripts\workflow-demo.ps1 -Smoke
.\scripts\workflow-demo.ps1 -CourseRun p07-restored -Minutes 10
```

第一条只启动四个无头窗口做两秒自检。第二条开启四个独立 Edge 上下文，最长 15 分钟，窗口内已隔离登录。只在回环随机端口提供 /workflow-lab，不启用默认应用写入口。演示时限从四个角色就绪开始。按窗口内岗位辨认，交接后点击刷新进度。只用合成内容。退出所有演练窗口或到时后释放浏览器和服务，由既有 Compose 夹具删除该次隔离项目。演练记录只在本次运行中保留。强制中断后按本仓库的隔离项目清理步骤核查本轮资源。

1. 内容编辑选 XHS-A，建立简报，核对讲义、四段图文和行动引导，保存并送审。段落间保留空行，每段对应一张卷积图。运营审批按位置填依据、签认、模拟交付、查原回执。签认及确认交付分别统计。
2. 招生顾问在交付查证后登记 M01 两次接触关联的咨询、确认报名和归因。核款专员登记两笔凭据并分别核实。只有核实才入账。复核相同凭据沿用原结果。顾问端刷新核对 1980.00 元及 1 人。
3. DY-B 初稿缺少等宽条件。先退修，编辑改选补齐前提的成片后保存新版，重审并独立交付。更改 WebVTT 可另存新稿。与已装载成片字幕不一致时须重制或恢复相符字幕。此入口不触发实时转码。BL-B 按顺序核对无时间、错版和匹配的三份模拟证据。
4. 未知操作用原操作号查询。查无结果不能推定未执行。受限或失效时停止操作，先恢复同一账号权限、原数据与版本，核对操作记录和业务对象。页面不会自动重发。确认事务已回滚才允许按同键同参重新操作。演示中未查明结果时关闭本轮演练后从全新合成数据重建，禁止据此重发渠道请求。

```powershell
Set-Location web
npm.cmd run build
Set-Location ..\backend
$env:APP858_ENV='test'
$env:APP858_LAB='disposable'
$env:APP858_COURSE_RUN='p07-restored'
.\.venv\Scripts\python.exe -X utf8 -m pytest -s --tb=short tests/desk_lab.py
```

核对本机 .local/desk-qa 下的图文、视频、错版与核款截图。仅指定已校验的 CourseRun 才生成截图、实际加载成片。全量离线脚本不要求本机媒体，默认走合成元数据。模拟交付和合成凭据均无渠道、支付或推理网络请求。占位凭据由服务端夹具提供，不能把演练结果作为线下核款证明。

**数据库与回退**　0009 追加 desk_document 与 desk_result，复用 operation、audit_record、actual_use、delivery、case_decision 和 ledger_entry。旧 0008 入口仍可用。交付前停止写入并配对备份。仅渲染离线 SQL，经核验后在受控隔离库执行。0009:0008 将两张新表移入 p07_desk_held，停用工作台写入并切回上个工程版本。旧业务表中的演练写入仍在，降级不撤销业务操作。要恢复同一演练，核实库、素材、许可和操作键后用 `-x restore=held upgrade 0008:0009 --sql` 恢复原表。检查健康、原动作、原稿摘要和交付状态。存在保留表时禁止新建同名空表替代。需要完整撤销本轮数据时使用演练前的同版备份或销毁本次临时库。

## P07.3 统一工作台

限时演练的编辑、审批窗口进入 /workbench-lab。点“作品管理”进入原营销页，办理后回统一工作台并刷新。素材任务摘要回原任务查询当前状态，读取不会自动重试。这里的 V-02 是用合成输入另建的失败任务，与已登记营销成片不是同一个输入版本。首屏只聚合已分派的内容和素材任务，招生与核款仍使用各自入口。

在上节测试环境运行 `pytest -s --tb=short tests/desk_lab.py -k "batch or workbench"`。UI-HOME-01 由数据库夹具构造两条相同的任务提醒。浏览器检查待办 2、异常子集 1、提醒 1，审批人独立核对 BL-B。锁住转写任务记录时，内容入口仍可用。反向阻塞作品许可及双重阻塞时，来源缺口显式返回。只有来源均成功且待办为零才能显示空态。新开临时库复验，无需清缓存或改库。

本次无迁移。首页共用 0009，不复制各模块权威事实。异常时停止演练、回到前一版应用和静态资源再启动即可。回退前保留诊断日志，切勿重发未知交付或转写。

## 取材、发布依据与字段采纳

0010 在 0009 工作台上添加教师和资料管理员的独立核准记录、受控命令回执、逐稿候选及逐字段采用。仅限与既有实验相同的本机合成数据环境。指定素材版、用途、受众、许可修订、加工依据和定位。两条核准可任意先后，均以自然人检查。原课中混有未准内容、仅加工件及无单独依据的派生件均不得用于营销。教师可在未启用考试与私教的条件下工作。

完成网页构建后在项目根 PowerShell 中运行。沿用已有隔离条件，数据库、缓存和登录数据均为一次性创建。默认没有二进制视频。可在具备上文合成文件的开发机另设 APP858_COURSE_RUN 使用已核验的受控结果。不要对外暴露这些测试路由。

```powershell
$env:APP858_ENV='test'
$env:APP858_LAB='disposable'
Set-Location backend
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/sourcing_lab.py -s -x --tb=short
```

网页沿用 /workflow-lab。仅附件、独立准用来源和教研签发共性主题三选一。仅附件缺图时只保存简报及人工提纲，补件后再制作。编辑可申请 04 的离线规则候选，在原稿仍是当前版时选字段。候选来自合成卷积题的限定规则，无外部推理。独立读取候选时再次校验会话、工作分派、原稿及许可。冲突提示仅覆盖本题预设规则，最终签认仍由另一自然人完成。已改字幕须重新合成或还原到已核成片再提交审核。

回退前停写并保留配对备份。离线迁移计划使用既有隔离执行器，0010:0009 将四张新增表整体转入 p07_sourcing_held，旧环境不启用新取材流程。禁止将带新签发记录的库切换为无核准约束的旧工作台继续写入。确认原表、回执和同版应用后使用 0009:0010 加 -x restore=held 复位。重核原许可、会话及候选依据后才可恢复操作。自动测试还注入末句失败、最后一步回执冲突和双账号同时签认。

## P07.5 课程制作与内部分段回放

基于上述合成实验的 0010。仅明确注入具备加工委托的工作台时挂载 /studio-lab。两个原课分别核任务、授权修订、原始文件和时长，分开重试。内部清单只保存原轴、预览轴、委托、版本及摘要，不得视为营销发布。每个视频请求重新核当前会话与所依赖的全部课。支持单段字节请求，默认禁止缓存。无法撤回访问者已经下载的字节。

在 web 构建完成后，从 backend 的同一隔离实验环境运行下列命令。缺省只核流程和元数据。如已按前节生成独立的整套本机合成素材，可将 APP858_COURSE_RUN 指向 .local 下完整、可信、已验摘要的 p07- 目录名，仅在本机验媒体。工作台可以查原尝试，明确失败才手动产生一次新尝试。桌面实验中使用预置渠道和转写回执，没有启动真实外编服务。实际片段只接受匹配本机批准清单的文件。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/studio_lab.py -s -x --tb=short
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_preview.py tests/test_pulse_proof.py tests/test_scoped_batch.py tests/test_w11.py
```

模型请求和本地凭据不属于测试依赖。受限小样批处理与应用服务隔离，本仓库不提供原始材料和调用台账。保留本机未知、隔离及已完成动作，切勿触发重发。离线测试限固定合成输入。遇首件裁轴、未核授权、回传清单过时、内容差异或回执不明时分别停用相关操作。查证原结果，重新核准后再继续。回退时冻结写入，停用制作及相关交付，保全 0010、配对媒体及待查记录，恢复上一个匹配的已验证版本。旧应用没有制作门槛，不得接管新批次的签发或交付。

## P07.6 渠道变更、撤权与回执

沿用 0010。实验采用同一授权口径的两个不同渠道作品位。编辑只可把已签、未发的版本转入空闲位置。原稿与签认保留审计记录，新渠道复用简报后重新制稿、审定及交付。改渠道与发送竞争同一作品锁，只有一个动作可以生效。营销工作台的业务预览和原交付回执都不代替模拟渠道结果。

/rights-lab 为独立岗位入口，连接同一工作台会话。资料管理员核文件版和营销用途后停用，审批人按实际采用记录和原送审资料查原交付，再申请模拟撤回及核回执。记录发生、接收、登记时间，时间不明保留待查。没有撤回回执不得结案。查询、撤权和核回执均不主动发送渠道消息。使用上述本机隔离条件运行 `.\.venv\Scripts\python.exe -X utf8 -m pytest tests/rights_lab.py -s -x --tb=short`。测试用相对停用时刻的前后 1 分钟及接收晚 3 分钟复现时序。

回退时先停写和停发，留存账号、许可、旧签认、换渠道记录、原交付及其回执。按同一备份点恢复，重新核版本及停用范围，核清待查操作后才恢复写入。旧版不解释新渠道转移记录，不得用旧版处理已转移作品或重新签发。不得用恢复旧许可的方式解除暂停。

## P07.7 接待、核款和经营复盘

沿用数据库 0010。隔离验证在 backend 目录按上述一次性数据库条件运行 `.\.venv\Scripts\python.exe -X utf8 -m pytest tests/reception_lab.py -s -x --tb=short`。先在 web 运行 `npm.cmd run build`。不需要 AI 凭据、支付账户、个人资料或外部渠道。仅测试工厂启用模拟期次和岗位。

- /reception-lab 按岗位核实接触、交接、报名和分笔收退。私信、微信保留两个接触号。同名误关联只能更正到已核实主体。交接由接手人确认，原人离组须由主管分派。凭据按出具方与原号串行核款，分为单位，核实重复不多入账。异额报告由另一人复核，不能覆盖原账。
- /results-lab 在 MKT-01 组按考生核对实收、退款、净收和缴费报名。独立按原账复算，范围、规则、实际纳入的版本与记录截止共同封存。新的来源证据不改写旧表。只读授权与汇总导出授权分开。旧文件句柄在来源变化后停用，下载时复核并记录审计。导出金额列单位为分。
- MKT-REV-01 只用独立模拟回执和去重咨询。比较首 24 与 72 小时，缺数据或过期不提交选题。额外的完整三日数据仅供验证审批，首轮样例不作补写。选题方向在工作台显示，不改原简报。

运行受阻时用原操作号查询，核查会话、账号分派、许可、交付匹配、凭据原号、争议与快照版本。重新对账前先由业务岗位处理缺项。回退先冻结写入、交接、核款和导出。保全同点账务、交付、争议、报表来源及操作记录，恢复匹配的 0010 与应用版本后，先核账和现权再放行。旧应用不理解新分组和快照，不接管新批次的写入。禁止重放收退或重新发送交付。

## P07.8 评测记录与业务暂停

数据库 0011 按已有离线顺序从 0010 升级。仅在演练模式装载固定合成清单 tests/w11_sim.csv。引用版本、已知例和独立复核例均由服务端核定。按前述隔离条件，在 backend 运行 `.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_migrations.py tests/test_w11.py tests/evaluation_lab.py -s -x --tb=short`。前端先执行 `npm.cmd run build`，入口 /evaluation-lab。演练不读取或发送云端凭据，故障样例只修改本次模拟观察。

维护员发起同轮两版的完整评测。分别保留计划、结果、缺口和人工意见。错引、越权暂停该套件关联的字段候选。旧候选、沿用旧候选字段的改版和已签未交版本重新核查，纯手动编辑不依赖该能力。先定位和登记修复，再全量复验，由获准业务负责人逐题复核并单列效果退步。审批意见不自动更改配置，维护员按当前授权恢复，旧候选依旧无效。缺题、撤权、未完成复验、操作响应不明均不放行。合成练习的复核人和返工数字不代表实际人工投入。

迁移回退先停写、停发和停用相关候选，保全整库、清单、应用和关停证据。仅按已验证的一次性环境流程将 0011:0010 的五表移入 p07_evaluation_held。旧应用不得处理原候选和签发。常规升级拒绝覆盖留存表，确认恢复同版后用 `-x restore=held upgrade 0010:0011 --sql` 生成归还计划，复核 253 条外键、原配对、当前许可与暂停状态，再开放入口。

## P07.9　教学、考试和复练

`/teaching-lab` 只供测试工厂注入的单班单场合成演练。须沿用前文一次性隔离环境，先在 web 目录构建前端，再在 backend 执行以下命令。默认不读本地媒体。可选的 APP858_COURSE_RUN 仅指向前文已核验的合成环境，才会实际解码复习片。全套检查不要求模型密钥。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_migrations.py tests/test_retest.py tests/test_w11.py tests/teaching_lab.py -s -x --tb=short
```

- 学员按班级资格、实名单、数据库时钟与教师控制版访问。受控题型使用合成检索向量、来源授权及数值双算。每次放行只处理下一段。已核准的更正仅覆盖当初放行的部分。退出原班关闭正文，重入后旧链接和已作废任务不恢复。复习片逐次验证许可、文件摘要和访问资格。已到达客户端的内容无法远程收回。
- 资料管理员暂停共享讲义时核对实际引用、题解和营销版本。任课教师复核新依据，私教教师分项更正，收悉回执单独保留。普通留言不会自动交还，回应该提问只完成对应待办。离班提醒不含问题或链接。
- 收卷前由本人提交。若响应中断先查 `GET /api/v1/exam-attempts/{attempt}/receipt`。服务端每场每人一份有效答卷，回执不含答案和分数。查明确实没有记录且仍接受交卷后，才可人工重新提交。其他写操作可按原操作号查证。缺交按通知核实送达。独立考试到指定解除时点或教师明确解除后，才可继续自习。
- 量表建议为离线模拟，独立于签分。任课教师逐项签认，复核教师只对最新申诉涉及的评分点改判。练习由任课教师逐人选择并确认。提示发出未确认曝光时按未知处理。先作答后看提示也影响当前轮次统计。独立正确率为 0 与无分母应分别展示。独立测试组 REPLAY-S 只比较换题统计，禁止并入当前班级的独立正确率。
- 0012 从 0011 增加 18 张表，启用教学时核对 314 个有效外键及组合就绪探针。回退必须停写、停发、关闭入口并先留整库备份。用离线 `downgrade 0012:0011 --sql` 生成保留区计划，核对锁、边界和版本后在隔离库执行。故障注入后先检查整笔事务是否回滚。表移到 p07_teaching_held 时教学入口保持关闭，普通升级必须拒绝覆盖。用 `-x restore=held upgrade 0011:0012 --sql` 生成同版归还计划。不得清掉公用版本、许可、签名或操作证据。复核就绪、原回执、成绩版本、待办、当前资格和停用状态后才恢复。保留区回退只验证迁移可逆性，不能代替整库备份恢复。

### P07 教学岗位的限时演练

沿用 P07.2 的一次性数据库和回环服务。在项目根 PowerShell 中一次选一条运行。三种 Scene 各自创建新班次或新批次，记录不跨运行保留。每个入口都能附加 `-Smoke`，自动在无头 Edge 核验四个岗位就绪，两秒后退出。交互运行的默认时限为 10 分钟，可选 1–15 分钟。省略 Scene 仍为 Marketing。未配置 CourseRun 时可走业务流程，无实际课程视频。仅在已按前文生成并核验整套合成素材时附加 `-CourseRun p07-restored`。

```powershell
.\scripts\workflow-demo.ps1 -Scene Marketing -Minutes 10
.\scripts\workflow-demo.ps1 -Scene Tutoring -Minutes 10
.\scripts\workflow-demo.ps1 -Scene Exam -Minutes 10
```

- Tutoring 打开我的课堂、私教答疑、资料管理、考试与签分。先以甲同学提交等宽题，查看依据和推导。再输入与复算冲突的已有结论，由私教教师接管、留言并明确交还。重新提问验证旧答未续发。另可停用 V3.2 第 128 页，由任课教师核准讲义和题解，再由答疑教师更正原答，甲同学回查通知。要单独演示开考中断，可在查看第一段后由任课教师开考。
- Exam 打开我的课堂、考试与签分、申诉复核、班级资格。核对组卷默认名单和时间，教师确认，甲交卷后核回执。到时解除或由教师填写原因提前解除。分别登记缺交核查、生成量表候选、按点签分、确认发放。让甲提交复练首答并单独核对提示题，再走申诉与复核。离班或重入时以刷新后的当前资格为准。
- 不同岗位通过隔离的浏览器上下文访问 `/teaching-lab`。切换前先确认提交结果。页面隐藏时会清理教学视图，返回后重核，未提交输入可能丢失。遇到网络中断先查原操作及交卷回执，不要换号重交。只做模拟数据演练。结束时按 P07.2 核对清理。若撤回演示入口，关闭窗口并停用启动脚本即可，不改数据库版本和业务记录。

## P08 集成、异常与压力复验

从仅含工程文件的干净工作副本开始。沿用上文锁文件、离线包缓存和一次性合成环境。数据库、Redis、pgvector 必须是本轮隔离实例，不能传外部连接。全量回归在项目根运行 `.\scripts\check.ps1 -WithAgent -Offline`。默认只装载合成媒体元数据。若有本机独立制作并核验的两课文件，在单次子进程内设置 APP858_COURSE_RUN 为对应的 p07- 目录名再跑。实片和元数据是同一套用例的两种条件，不能合计为两套独立功能。

### 定向复验

以下命令使用已按锁同步的 Windows Python 3.12 环境。在独立 PowerShell 进程执行，Web 已离线构建，Chrome 和 Edge 已就绪。后端目录内默认不收集 *_lab.py，须显式传文件名。先核本机引擎、空间和内存，重计算串行，禁止连接其他实例。若报告受阻，保留日志并查原因。

```powershell
Set-Location backend
$env:APP858_ENV = 'test'
$env:APP858_LAB = 'disposable'
& .\.venv\Scripts\python.exe -X utf8 -m pytest --tb=short -s tests/sourcing_lab.py tests/studio_lab.py tests/reception_lab.py tests/teaching_lab.py
& .\.venv\Scripts\python.exe -X utf8 -m pytest --tb=short -s tests/evaluation_lab.py tests/test_w11.py tests/test_metering.py tests/test_retest.py
& .\.venv\Scripts\python.exe -X utf8 -m pytest --tb=short -s tests/quality_lab.py
```

压力专项仅按需运行。每组 300 秒预算，1、4、8 路，每波先验 Windows 可用内存至少 2048 MiB、系统盘余量至少 15 GiB、工作盘至少 20 GiB。在项目根的 .local 下创建空文件 STOP-QUALITY 即可阻止下一波。已进入的请求先结束，标记不会被程序删除。按 P08_SAMPLE 筛选输出，单位毫秒，成功样本用最近秩计算 p50 / p95 / p99，另记最大值、失败类别、次数、耗时、资源及重试。预期的权限拒绝和冲突按业务断言计成功，未预期的异常立即停发，不自动重试。各组测量不含起库和迁移，单次十件工作流不用于推断容量。还须检查服务端日志中未处理的异常，不能只看 pytest 退出码。

按前述两课流程在本机新目录合成。若原课和完整成片目录分别叫 p07-source 和 p07-review，先确认 FFmpeg 为已核的本机文件，按如下方式从 backend 执行。没有对应文件时不能把实片检查标成通过。

```powershell
& .\.venv\Scripts\python.exe -X utf8 -m tests.course_audit $env:APP858_FFMPEG p07-source p07-review
Set-Location ..\web
node tests/course-gallery.mjs p07-review
```

审计覆盖两课源摘要、分离音画全轨解码、标注和 VTT、帧数、镜头与关键帧距离、片段声窗对齐、首屏提前泄露答案和暂停提示遮挡。固定区域判据只适用于相应合成画面。完工清单只用于可信的本机输入，不能用无签名摘要证明来路。复用时先验全部文件和配方，失败后从可信源另起空目录。实片、浏览器截图与测量日志不提交。

### 核权、恢复与回退

- 用 `GET /api/v1/tasks/{task}/events` 收到 task.ready / task.changed 后，通过同一会话的 `GET /api/v1/tasks/{task}/progress` 核当前摘要。流只携带任务、版次和游标。失权立即收起。断流用只读查询兜底，不通过事件补发写请求。冲突时仅在同会话同许可下保留未保存的字段，显式刷新前按需复制，关闭页面后无跨设备恢复保证。
- 作品按完整来源包在单次事务内复用双签，仍按各作品裁剪定位。组装后核时钟。讲义第 5 页的整页、公式和图分别定位，旧教学整页只给位置。旧待接手、待复核事项缺原账号、岗位或组关系依据时须重新发起。已发生的业务与回执按现权核对。
- 复核教师无未决申诉时不能取卷，有争议仅按人按点读取。未交输入只在原会话原卷的页面内存中暂存。收卷响应未知先查原卷回执。退款占用按原款、凭据和时间核定，确认或释放与入账在同一事务，重复按原记录查。
- 未新增数据库修订。库版本及保留区按上文各场景执行。回退前停写、停发、保全原库、媒体、未明事项和凭据。旧程序缺部分复核和时限保护，不得直接恢复受影响的读取和签发。优先回退独立的呈现或性能变更，保留安全修复，再重跑撤权、到期、重复写、错版和完整固定集。

## 可选的本机容器交付

**如何复核版本。** 镜像打包时，[交付程序](backend/delivery/image.py)只在暂存副本中将后端白名单内的 Python、SQL、INI 与 JSON 的 CRLF 转为 LF，遵循仓库换行约定。原工作区不改写。网页构建物、依赖锁、部署配置和安装包仍按实际字节校验。运行时按打包后的逐件摘要核实文件。若两处版本仍不同，先比较源码、迁移、构建物和部署配置，再核基础镜像及锁，不跳过校验。旧备份属于原版本的恢复演练，保留原镜像和原报告，不能把新版本号填进旧报告。

适用 Windows 16 GiB、Docker Desktop 的 desktop-linux 上下文与 Compose v2 以上、Linux amd64。只允许本机引擎、临时项目名和新库。不读取开发者的业务库，不挂宿主目录，不调用外部模型。浏览器使用已安装的 Chrome、Edge，无头运行。需要 Git for Windows 自带的 OpenSSL 或兼容的本机 OpenSSL。短期自签证书只登记在新建的空测试配置，不修改系统或个人浏览器的信任设置。

先按上方步骤准备 Windows 依赖和网页锁。可用缓存时运行 `uv sync --locked --offline --no-python-downloads` 和 `npm.cmd ci --offline --ignore-scripts --no-fund --no-audit`。不能设置外部数据库、Docker、PG 开头的环境变量、PYTHONPATH 或 Python 优化开关。Linux 包、媒体工具、演示资料和镜像均另备。本仓库不含这些介质。

1. 确认当前机器的批准范围和空间。检查 [构建常量](backend/delivery/build.py)中的官方 Python 3.12 slim、pgvector 镜像摘要。只读取本机镜像，无自动拉取。预留 C 盘 15 GiB、D 和 E 盘各 20 GiB，宿主至少 2 GiB 可用内存，另留当次新增量。Docker 存储落点变化时先复评。只安排一个重任务，避免同时运行完整回归。
2. 在项目根执行下列命令。Check 默认离线，核对 21 个既定 Linux wheel 的文件名、尺寸、哈希与锁。首次介质缺失时仅在已获准访问 PyPI 固定二进制包的环境单独执行 `-Action Prepare`，随后回到 Check。已有文件校验失败会停止。Build 用本机锁构建网页，复用已核验镜像或使用限定文件离线构建，不上传。
3. Smoke 用元数据启动独立测试环境，注入迁移、权限、错版、任务及审计故障。当前版本的错配拒绝总会检查。如果本机另存了 [指定旧镜像](backend/delivery/rollback.py)，则追加旧、新两次真实程序切换，仅用于隔离测试。没有旧镜像时结果为 `not_run`，不可计作真实切换。另起独立演示环境复测重置。

~~~powershell
.\scripts\local-delivery.ps1 -Action Check
.\scripts\local-delivery.ps1 -Action Build
.\scripts\local-delivery.ps1 -Action Smoke
~~~

**全流程另需两份固定合成资料和已核验解码器。** 仅代码环境不能代替整库与媒体恢复。目录要求在 [GROUPS](backend/delivery/archives.py)，包括原课 p07-source 和作品 p07-p08-03-full。按各自的完整文件清单、字节数和 SHA-256 核验。解码器按 [固定摘要](backend/tests/course_sources.py)验证，没有这些输入时停止。先将 APP858_FFMPEG 设置为获准解码器的绝对路径，或用 -MediaTool 指定。

~~~powershell
.\scripts\local-delivery.ps1 -Action Rehearse -MediaTool $env:APP858_FFMPEG
~~~

Rehearse 顺序为合成演示 → 两代配对备份和独立试还原 → 注入恢复间隙 → 停旧站 → 新库、新文件根恢复 → 补证与现权 → 人工接待、核原款 → 安全任务、审批回执、签分、媒体与浏览器 → 另起新演示环境确认重置。每代都在停止写入、阻断流式交付和领取后执行。维护阶段业务就绪应为 503。接待先恢复期间，其他内容仍不提供。Web 访问固定回环 HTTPS，数据库和 HTTPS 转发只在本轮监听，容器内网不发布端口。API 和 Worker 同一镜像，Worker 仅做预登记的无副作用输入验证。该方式没有公网入口、生产会话签发、用户上传接口或常驻服务。

每轮输出独立的 `.local/delivery-runs/<本轮编号>/`。steps.jsonl 记录分段结果，正常结束才写 report.json 和摘要。完整轮次另有 pair01、pair02、controls 和 shots，保留在本机，含合成业务和敏感运行材料，均不得提交。检查步骤如下。

- 对比发布清单中的依赖、镜像、代码、网页、迁移、运行 SQL、检查点。出错时保全新事实，先冻结写入。用原始键查回执及关键审计。不能混跑版本。检查点不兼容时停止领取，按同版配对重启或先做前向修复。
- 配对备份保留独立清单、领域数据摘要、媒体和 PostgreSQL 自定义格式整库转储。只有同一轮受信来源可以参与试还原。恢复执行器不接受任意外部归档。每个新库核修订 0012、向量扩展和 314 个外键，逐表比对。曾用密码和客户端会话不恢复。凭据或授权依据不足继续关闭。旧调用只查原号，不能整批重新排队。
- 对账仅验证本次另存的合成控制事实。真实经营需独立的增量或对应权威方证明。断盘、宿主丢失、真实渠道交付和真实模型质量不在此脚本覆盖范围内。重置始终新建独立环境，不改备份。容器使用临时文件系统，脚本退出时关闭本轮项目。非正常关机后先核本轮项目标签、容器和网络，保留原证据，不执行全局清理。
- 演练失败看最后成功阶段和文件行号，终端不转印请求与数据库原文。停写后只对已核版本和完整备份做隔离恢复。错误证书、依赖、余额、授权、审计、格式或证据无法核实时停在对应步骤。网页人工操作仍使用上方的 workflow-demo 入口，手动复现与无头验收分开记录。

### 可选队列故障对照

仅供本机获准的合成工程实验。独立运行，先完成前文 Build。复用本地 Redis 7.4 Alpine 固定摘要、同一 PostgreSQL 镜像和本次 858 应用镜像。首次准备只在另有授权时运行 `-Action QueuePrepare`，仅获取[独立锁](deploy/queue-wheels.json)中的 15 个纯 Python wheel，核来源、文件名、总量和 SHA-256。不修改业务依赖锁，离线命令不补包。

~~~powershell
.\scripts\local-delivery.ps1 -Action QueueCheck
.\scripts\local-delivery.ps1 -Action Queue
~~~

[独立实验](backend/delivery/queue_exercise.py)只在一次性内部网络、临时文件系统和受限身份下运行。没有宿主目录挂载，Windows 不安装 Celery。数据库对照、代理投递分别撤销不同的合成许可，共用[消费逻辑](backend/delivery/receiver.py)。事务共同写入停用、事件和发件箱。队列只传已登记的责任号，消费者回查范围、用途、事件、许可版次和既有回执。先锁责任行，再查回执，只删除该版派生检索缓存，不删原件、历史向量或新授权的缓存。

预期观察为停代理时撤权仍生效，一条未结责任可查。生产者成功投递一次但未登记，再投三次。故意让一次性消费者在业务提交后、确认前退出。使用短时可见性超时，恢复后四条已投消息共消费五次，只有一次清理效果和一份回执。测试专用的三秒超时不适用于长任务。故障时核对已提交的责任与回执，保留未明项，不能用队列空或重建空库证明已结案。该脚本不接入日常 API 或原工作进程。
