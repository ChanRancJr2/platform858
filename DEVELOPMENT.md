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

## P06.4 本机中文嵌入与精确检索

在 Windows x64、Python 3.12、已准备好前述离线缓存的机器上，从项目根运行下列命令。该选项强制离线，包括 -WithVector 的检查。默认和 -WithVector 均无需机器学习运行库。

~~~powershell
.\scripts\check.ps1 -WithBge -Offline
~~~

模型和 19 个额外 wheel 属于本机先决条件。工程仓库不附带权重、下载器或环境。提前在受控环境准备下列两个只读目录。默认位于 .local/p064 下，也可设置 APP858_BGE_HOME 指向同时含这两个目录的绝对路径。首次同步与推理分离。

- model 仅放 [清单](backend/app/bge_manifest.json)中的 6 个文件。按 [BAAI 固定修订](https://huggingface.co/BAAI/bge-small-zh-v1.5/tree/7999e1d3359715c523056ef9478215996d62a620)获取原始文件，逐项比对 SHA256。不要复制符号链接、整个 Hub 缓存或其他格式权重。
- wheels 按[增量锁](backend/requirements-embedding-win.txt)取 [PyTorch 官方 CPU](https://download.pytorch.org/whl/cpu/torch/) 的 torch-2.10.0+cpu-cp312-cp312-win_amd64.whl。其余包用 PyPI 对应发行版 JSON 中 urls 的 digests.sha256 精确匹配锁中摘要，只取 files.pythonhosted.org 的匹配 wheel。基础依赖复用 backend/uv.lock。独立测试进程核对整个 wheel 集合，在 .local/p064/.venv 安装并执行 uv pip check。库版本与模型文件校验失败即停，不回源。
- [适配器](backend/app/bge.py)使用固定 BertModel，直接读 safetensors，严格核对层参数和位置缓冲区。CPU 四线程。查询加“为这个句子生成表示以用于检索相关文章：”，文段不加。每批最多 8 段，原始输入至多 8192 字符，加指令和特殊标记后最多 512 token。取末层 CLS 并 L2 归一化。仅供受信任的本机离线进程。
- [构建](backend/app/embedding_index.py)需要上游预先核准的完整有序清单、用途和授权修订。正文 Document.vector 必须为空元组。读取、编码、发布、编译查询各核现权，索引独立绑定单精度特征。事务持锁期间只做有界本地调用。未提供外部上传或在线推理。坏版停止使用，依据仍获准的原文重建新发行版，重新封存任务范围。禁止原地覆盖或沿用失效授权。
- [联调](backend/tests/embedding_lab.py)同时记录原两路、RRF、同分实验、核准引用与拒绝。W11 原始固定排名断言仍在默认回归。额外实测单列 K03、K04 原始排名差异，另检验条件落在前五之外的情形。仅 [compare_ties](backend/app/vector_search.py) 使用数字与符号的同分实验，不替换默认排序。未证明能自动判断无答案、解析数学题或替代人工审批。生成仍用固定模板。

## P06.5 中文分词、BM25 公式和前五内部重排对照

从项目根运行 .\scripts\check.ps1 -WithLexical -Offline。包含前述 -WithBge 所有检查。仅此开关额外运行 [LEX-SIM 1.0](backend/tests/lexical_lab.py)，默认检索不启用实验版。基础安装不需 jieba 或 rank-bm25。

本机先在 .local/p065 下准备以下原始文件，或把 APP858_LEX_HOME 设为包含二者的目录绝对路径。离线测试不代为下载。APP858_BGE_HOME 仍指向上节模型与 wheel 根目录。

- [jieba 0.42.1](https://pypi.org/project/jieba/0.42.1/) 的 jieba-0.42.1.tar.gz，PKG-INFO 标明 MIT。
- [rank-bm25 0.2.2](https://pypi.org/project/rank-bm25/0.2.2/) 的 rank_bm25-0.2.2-py3-none-any.whl，自带 Apache 2.0 许可。复用现有 NumPy。

[加载器](backend/app/lexical_runtime.py)按硬编码 SHA256 核原始字节，在单独测试进程的全新临时目录只写白名单文件，逐模块核加载路径。直接从词典初始化，无共享缓存、安装脚本、Paddle、HMM 分词或额外下载。解释器可能提示 jieba 正则转义及 pkg_resources 弃用警告。升级 Python 或 setuptools 后需重新验证。

[词项](backend/app/lexical.py)与[实验索引](backend/app/lexical_index.py)使用独立发行版。指纹绑定模型、分词策略、词表、映射与两个发行包摘要。发布时核准有序成员和正文。比较前再次检查授权、发行版及全体获准特征，并逐段检查新旧向量相等。沿用 0007，实验版不能交给普通检索。出现版本错配、缺行、漂移或撤权时停止，恢复前显式重核完整旧版或重建新发行版。保留旧范围失效状态。

LEX-W11 记录五组实际检索的融合顺序，另外十一组为控制。LEX-ROW 按[固定顺序和期望](backend/tests/lexical_expected.json)输出目标排名及首位。LEX-METRIC 为原字词、向量、同义映射词法三路的目标名次和整次配对耗时毫秒，0 表示未入前五。缺条件及无目标项单列。LEX-TRACE 对少量合成题输出词项和目标分值。题集、策略或预期变动时保留原版，逐项复核差异，避免自动刷新期望。

最后两组在原有前五内重排，保留原 RRF 分值，不能按分数再排序。explicit.v1 优先同时具有题面原子及单一主题的候选，遇预设否定词或多主题跳过这一步。实验无法核实真实语义、适用条件、引用权或无答案。仅核准目标与完整依据可交付模板，效果结论需独立复核。

## P06.6 本地短进程、逐条证据核验与故障恢复

仅 Windows x64，合成文字。原有 -WithVector 增加 [GEN-SIM](backend/tests/generation_lab.py) 子进程故障实验。-WithLexical 保留前述检索对照。通常先运行这两类检查。真实 CPU 模型实验使用下列独立开关，包含前面所有检查，资源不足直接报告失败。

~~~powershell
python3.12 -X utf8 scripts/prepare-qwen.py
.\scripts\check.ps1 -WithQwen -Offline
~~~

[准备脚本](scripts/prepare-qwen.py)只读本机先决文件，不联网。在项目 .local/p066 下提前放置 [Qwen 官方 Q8_0 文件](https://huggingface.co/Qwen/Qwen3-1.7B-GGUF/tree/90862c4b9d2787eaed51d12237eafdfe7c5f6077)和 [llama.cpp b13368](https://github.com/ggml-org/llama.cpp/releases/tag/b13368) 的 Windows CPU x64 压缩包。[清单](backend/app/qwen_manifest.json)固定两者、白名单及摘要。脚本核对原件，在新的 bin 目录生成最小运行集，已有目录只验证。llama-server-impl.dll 是 CLI 必需库，不启服务器。只在可信、不可被其他调用者改写的目录运行。测试时可用 APP858_QWEN_HOME 指定预先验好的目录。

- [短进程](backend/app/local_process.py)运行前核对内存，低于 4 GiB 停止。启动时校验摘要，后续核文件状态。固定 CPU、4 线程、上下文 2048、上限 192 token、种子 858、温度 0、关闭思考和联网。调用临时目录只放本次合成输入、结构约束及答复，正常或异常回收后删除。不得投递隐私材料。进程异常崩溃后的磁盘残留需另行核查。
- [生成协议](backend/app/generation.py)最多 5 段，提示最多 1200 UTF-8 字节。规定两个数组长度，内容和引用由模型提供。逐条严格核原文、顺序和引用，再使用核准模板。未提供自由改写或发布服务。首个 JSON 字节观测包含加载成本，不能作为纯解码首 token 延时。
- [网关](backend/app/generation_gateway.py)按实际序列化提示字节预留预算。适配器、参数、模板及证据进入动作摘要，模拟和真实不可复用同一动作。先提交 started，再持许可锁到子进程启动。推理结束后按原调用记录结果，交接与接收另验现权。CLI 没有可信终报时保留上界。超时、半截输出、编码异常或入出不明时查原号，禁止自动重发。明确失败或拒绝进入原有失败流程。
- [真实对照](backend/tests/qwen_lab.py)在 W11 的四个可回答检索场景调用 CPU 模型。K05 缺条件，禁止调用。其余控制与 CPU 生成分列。完整链路在独立进程完成 BGE 编码并释放，随后用 Qwen 做受限摘录。仅在本机候选交接后回读。实验未改变默认生成或数据库结构，回退时停用新开关，原有未明动作按原号查证。
