# 858 六项目验收记录

[首页及启动方式](../README.md) · [验收条件](acceptance.md) · [11 项小样本评测](evidence/measurements.md) · [后端测试清单](evidence/tests.json)

**验收范围为本机桌面演示。** 四个应用通过同一套数据中心和模型平台完成招生与教学流程。浏览器、模型推理、数据库、编排、训练、转码及查询均实际执行。业务资料、人员、沟通渠道、支付、人工动作和跨日时间均为模拟。验收关注能否完成流程并复算结果，不能用于证明真实收入或学习增益。

## 先看两次独立运行

| 运行记录 | 浏览器操作 | 成功任务 | 本机模型调用 | 关键核对 |
| --- | ---: | ---: | ---: | --- |
| [本机工作台](evidence/desktop-journey.json) | 19 | 13 | 15 | 逐个读取任务状态、16 张截图摘要、作品版本、语音、账款、签分和快照 |
| [隔离副本](evidence/isolated-desktop.json) | 19 | 13 | 15 | 不同端口、数据库、媒体目录和服务项目。同一套浏览器脚本及后端对账 |
| [独立入口](evidence/entrances.json) | 6 | — | — | 新浏览器上下文分别打开，核对使用说明，私教体验二次进入复用同一计划 |
| [桌面与窄屏](evidence/screens.json) | 35 | — | — | 总览加六个入口，宽度 1440、1024、768、390、320 像素 |

双击 [Verify-858.cmd](../Verify-858.cmd) 离线复算。它读取仓库保存的记录，核对[离线回放的 16 张截图指纹](evidence/replay-check.json)，不联网、不启动 Docker，也不会重复下单、生成或训练。要重新执行浏览器操作或检查当前数据库，使用本页后面的命令。每次实跑都会产生独立的时间、任务号与内容摘要。

## 34 项工作与证据

每行链接分别指向实现和对应的实测记录。记录为 JSON、JSONL、截图或后端用例。同一条业务链中的多个步骤共用一次端到端记录。

### 01　[多渠道内容运营](demo/01.md)

| 编号 | 实现及验证方法 | 通过依据 |
| --- | --- | --- |
| 01.1 | [选题](../backend/academy/content.py)合并同阶段、同顾虑的 BGE 近似问法，结合共性错因、未解决顾虑和作品咨询数。可修改目标读者和期望行动。 | [8 个案例形成 7 组](evidence/consultation-groups.json) · [计划](evidence/images/choose-handout.png) |
| 01.2 | [LangGraph 编排](../backend/academy/content.py)执行计划、取材、委派、校对、合成。Supervisor 经 [A2A](../backend/academy/protocols.py) 并行派发，MCP 读取证据。发布由操作员确认。 | [5 组不同请求和回复号](evidence/desktop-journey.json) · [追踪记录](evidence/traces.json) |
| 01.3 | 03 导入并修订讲义，01 指定新版。公众号、知乎、小红书分别编排文稿，使用 [Playwright](../web/render.mjs) 渲染图卡。 | [5 个渠道均引用第 2 版，下载 24 个文件](evidence/handout.json) · [长文及图文记录](evidence/production.md) |
| 01.4 | [视频合成](../backend/academy/render.py)有录播时剪辑，无录播时用讲义图卡和本机 TTS。核对文件大小、摘要、横竖尺寸、时长与音视频字幕轨。 | [录播与配音](evidence/desktop-journey.json) · [双配音](evidence/handout.json) |
| 01.5 | [任务恢复](../backend/academy/evaluations/production_recovery.py)在第一份成品提交后让进程退出。新进程取回同一任务，复用 5 个检查点，只补齐 4 个渠道。 | [跨进程恢复](evidence/production-recovery.json) · [单张改稿](evidence/media.json) · [SSE 续接](evidence/sse.json) |
| 01.6 | [作品归因](../backend/academy/data.py)关联发布版、咨询、报名与后续选题。首周同渠道同主题看每千次浏览的有效咨询，未知来源另列。 | [逐作品对照](evidence/samples/M01.jsonl) · [模拟发布](evidence/images/publish.png) |

### 02　[微信 AI 招生顾问](demo/02.md)

| 编号 | 实现及验证方法 | 通过依据 |
| --- | --- | --- |
| 02.1 | 实际 WAV 经 [FunASR](../inference/worker.py) 转写。[顾问](../backend/academy/sales.py)用本机 Qwen 和 LangGraph 处理，缓存过期后从 PostgreSQL 恢复确认信息。 | [录音摘要、转写与跨日记录](evidence/dialogue-recovery.json) |
| 02.2 | [回调回放](../backend/academy/evaluations/dialogue_recovery.py)包括迟到的语音、重复投递和生成中补充预算。过时回复不发送，按原序号取回模拟回执。 | [6 次投递、5 个唯一入站编号、首日 1 份出站回复](evidence/dialogue-recovery.json) |
| 02.3 | [路由与工具](../backend/academy/sales.py)检索已成交和未成交案例。获批云端批次由模型 Function Calling 选择查价工具，再由 MCP 查询当期班型。核对历史优惠不混入。 | [案例、工具与实际答复](evidence/samples/M04.jsonl) · [工具测试](../backend/tests/test_protocols.py) |
| 02.4 | [资料选择](../backend/academy/sales.py)依据时间和基础条件发送学习量、试听或反馈，保留版号、位置与发送记录。 | [逐轮选材](evidence/samples/M04.jsonl) · [原会话回查](evidence/feedback.json) |
| 02.5 | [试听跟进](../backend/academy/sales.py)先区分卡在选法还是推导，再结合已知预算比较批改、答疑和回放。 | [跨日追问](evidence/dialogue-recovery.json) · [班型建议](evidence/images/sales.png) |
| 02.6 | [模拟报名和核款](../backend/academy/sales.py)绑定作品与咨询。重复凭据不重记，退款关联原支付，按首次来源统计。 | [980 元核款、100 元退款、880 元实收](evidence/desktop-journey.json) · [转化对照](evidence/samples/M03.jsonl) |
| 02.7 | [逐轮回放](../backend/academy/evaluations/dialogues.py)隔离案例和测试身份。两个版本分别评估 5 段对话，自动整理错例并优先重跑。 | [原始回放](evidence/samples/M04.jsonl) · [回归集](evidence/samples/regression-dialogues.jsonl) |

### 03　[招生与教学数据中心](demo/03.md)

| 编号 | 实现及验证方法 | 通过依据 |
| --- | --- | --- |
| 03.1 | [Prefect](../backend/academy/data_flow.py)计算两个跨日整点并实际运行导入。[Polars](../backend/academy/data.py)清洗、去重、脱敏，按说话人、话题及指代归组，保留附件引用和结果。 | [27 条输入到 24 条消息、8 个案例，重复导入只留 1 批](evidence/intake.json) |
| 03.2 | [资料与班型](../backend/academy/fixtures.py)区分原导出、清洗结果与可见版本，按时点查询服务和费用，标注成绩年份及范围，反馈使用合成截图。 | [班型交界测试](../backend/tests/test_offers.py) · [取材结果](evidence/samples/M05.jsonl) |
| 03.3 | [资料库](../web/src/Centre.tsx)解析新截图和音频，修订保留新版本，触发受影响资料重建索引。 | [OCR 与录音任务](evidence/desktop-journey.json) · [两次索引与引用](evidence/handout.json) |
| 03.4 | [资料反馈](../backend/academy/data.py)按版本、顾虑、会话去重。首次发送起 7 天内按入站消息核对同类追问，支持按回执返回原会话。 | [实测比率和选中消息](evidence/feedback.json) · [重复发送与时间边界](../backend/tests/test_sales.py) |
| 03.5 | [转化统计](../backend/academy/data.py)只计已观察满 14 天的去重考生，按确认报名、有效收款、部分退款与全退复核。 | [3 组 30 人逐条账务](evidence/samples/M03.jsonl) |
| 03.6 | [核班](../backend/academy/api.py)按报名、期次和班型双向查异，确认入班后从同一名单选人组卷。 | [同一模拟学员从报名到试卷](evidence/isolated-desktop.json) · [核对程序](../backend/academy/evaluations/verify_desktop.py) |
| 03.7 | [题库关联](../backend/academy/bank.py)以精确指纹去重，MinHash 提供候选，复核公式、参数和附图，并按母题查讲义和录播。 | [匹配反例](../backend/tests/test_bank.py) · [浏览器核对](evidence/desktop-journey.json) |
| 03.8 | [学情快照](../backend/academy/data.py)保留轮次、末次有效成绩及提示状态。两入口按同一截止时点和快照读取。 | [10 对指标](evidence/samples/M06.jsonl) · [快照](evidence/images/snapshot.png) |

### 04　[大模型服务平台](demo/04.md)

| 编号 | 实现及验证方法 | 通过依据 |
| --- | --- | --- |
| 04.1 | [检索](../backend/academy/search.py)改写问题、过滤版本、按父子块返回原文。Elasticsearch BM25 与 BGE 加 pgvector 分路召回，RRF 融合后用交叉编码器重排。 | [12 问的候选、引用与召回](evidence/samples/M07.jsonl) |
| 04.2 | [FastAPI 流式适配](../backend/academy/streaming.py)实跑 Qwen、DeepSeek。[LangChain 和 MCP](../backend/academy/protocols.py)校验请求与返回，回执先持久化，再发送。 | [两路分片与用量](evidence/model-streams.json) · [超时和重复调用测试](../backend/tests/test_protocols.py) |
| 04.3 | [记忆与任务](../backend/academy/jobs.py)保存输入依赖和版本，隔离短期会话与长期错因。Redis 失效可恢复，进程更换后复用匹配的节点结果。 | [对话](evidence/dialogue-recovery.json) · [制作](evidence/production-recovery.json) · [重连](evidence/sse.json) |
| 04.4 | [Celery](../backend/academy/delivery.py)与 PostgreSQL 锁配合调度，分别实测共用和独立队列。[Langfuse](../backend/academy/telemetry.py)回读任务、工具、模型用量和耗时。 | [重投](evidence/queue-recovery.json) · [首轮](evidence/samples/M08.jsonl) · [复测](evidence/retest/M08.jsonl) · [追踪](evidence/traces.json) |

### 05　[智能组卷与分步评阅](demo/05.md)

| 编号 | 实现及验证方法 | 通过依据 |
| --- | --- | --- |
| 05.1 | [OR-Tools CP-SAT](../backend/academy/bank.py)同时约束题量、分数、考点、难度、时间和母题唯一性。 | [4 次可行、2 次冲突、1 次限时未决](evidence/samples/M09.jsonl) |
| 05.2 | [模型候选](../backend/academy/bank.py)在已批准的批次中由 Qwen 生成。桌面端从原回执读取已有候选，重新核验题干、表达式、结果、单位与评分点，教师确认后再分配。 | [原始生成](evidence/teaching.json) · [不足到可行](evidence/supplement.json) · [错解和条件变化测试](../backend/tests/test_teaching.py) |
| 05.3 | [分步评阅](../backend/academy/assessment.py)保留原答片段、字符位置、评分依据、原因和建议。Pydantic 校验结构与范围。 | [10 份初评与复核](evidence/samples/M10.jsonl) · [评阅页面](evidence/images/review.png) |
| 05.4 | [程序复核](../backend/academy/assessment.py)依据答案类型校对选项、单位和容差，限制表达式语法并用 SymPy 校验等价性，不确定时交给教师。 | [等价式、漏步、图文冲突与伪引文](../backend/tests/test_teaching.py) |
| 05.5 | [签分与复测](../backend/academy/assessment.py)按练习或正式测验处理，保留申诉前后的分数版本，按改判同步计划、学情和复测选题。 | [7 分改判至 10 分的记录](evidence/teaching.json) · [两端快照](evidence/samples/M06.jsonl) |

### 06　[858 AI 私教](demo/06.md)

| 编号 | 实现及验证方法 | 通过依据 |
| --- | --- | --- |
| 06.1 | [错因诊断](../backend/academy/tutor.py)对照原题、原答与首错。Agentic RAG 检查证据缺口，GraphRAG 沿 NetworkX 母题、讲义与课次关系补查录播。 | [两轮检索与引用](evidence/desktop-journey.json) · [录播画面](evidence/images/evidence-path.png) |
| 06.2 | [分层提示](../backend/academy/tutor.py)使用 LangGraph 按尝试状态推进，保存草稿，刷新后续答。提示后答对单列。 | [草稿、提示与复测](evidence/isolated-desktop.json) · [回归用例](../backend/tests/test_teaching.py) |
| 06.3 | [复练与记忆](../backend/academy/tutor.py)只记录已确认错因。复练和独立复测使用不同母题，改判后同步学习计划。 | [三个不同母题、申诉与快照](evidence/teaching.json) · [模拟一周结果](evidence/samples/M11.jsonl) |
| 06.4 | [LoRA 训练](../inference/lora.py)按母题分为 64 条训练、8 条验证、8 条测试。保存损失、权重摘要、混淆矩阵和逐例预测，在独立进程重载。 | [样本](evidence/lora-samples.jsonl) · [训练](evidence/lora-initial.json) · [重载](evidence/lora-reload.json) |

## 核对脚本和运行环境

在已安装的 Windows 工作台根目录打开 PowerShell。完整浏览器回放会添加模拟数据。各命令的作用范围见下表。独立副本使用自己的数据库与端口，在同一台电脑上先关闭其他推理进程可以节省显存。

| 目的 | 命令和前提 |
| --- | --- |
| 离线复算 | `.\Verify-858.cmd`，只读随库证据。无需 Docker 和模型服务。 |
| 系统检查 | 双击 `Start-858.cmd`，服务就绪后运行 `.\Check-858.cmd`。本机口令和存储目录由启动器管理。 |
| 后端回归 | 工作台启动后运行 `.\.local\engine\Scripts\python.exe -X utf8 scripts\check_backend.py`，结果保存在 `.local/resume/proof/tests.json`。临时数据库用随机名称，部分用例使用回滚事务。 |
| 浏览器 | 进入 `web` 后运行 `npm run test:journey`。独立入口用 `npm run test:entrances`，不同宽度用 `npm test`。按功能选择 `npm run test:handout`、`npm run test:supplement` 或 `npm run test:feedback`。 |
| 跨层核对 | 在 `backend` 下运行 `..\.local\engine\Scripts\python.exe -X utf8 -m academy.evaluations.verify_desktop`。追加 `--handout` 单独核验讲义版号、全部下载文件和配音视频。运行前先执行相应的浏览器命令。 |
| 离线回放 | 在完成一次完整浏览器实跑和跨层核对后，进入 `web` 并运行 `npm run replay`。只打包经摘要比对的 16 张合成流程截图。断网检查显示、缩放、键盘和 5 种窗口宽度。生成的 `.local/resume/proof/858-replay.html` 可独立打开。 |
| 中断恢复 | 同一解释器运行 `-m academy.evaluations.recovery`、`-m academy.evaluations.production_recovery`、`-m academy.evaluations.dialogue_recovery` 或 `-m academy.evaluations.reconnect`。各实验会创建自己的测试记录。建议在独立副本运行，避免覆盖存档。 |
| 两个模拟整点 | 在 `backend` 下运行 `..\.local\flow\Scripts\python.exe -X utf8 -m academy.data_flow --verify-hourly`。生成两个相邻的计划时刻，实际执行两次导入后退出，不注册常驻任务。 |
| 模型结构与训练 | 在根目录用 `.\.local\inference\Scripts\python.exe` 分别运行 `inference\attention_probe.py`、`inference\lora.py --epochs 3`、`inference\replay_adapter.py`。训练会更新本地实验目录，重载时需要对应权重。 |
| 停机保留 | 在 `backend` 下用工程解释器运行 `-m academy.evaluations.persistence before`，停止再启动工作台，不进行其他业务写入，运行相同命令并将末尾改成 `after`。[重启记录](evidence/persistence.json)核对 25 张业务表和 216 个成品文件，表示该次检查时的存量。 |
| 全部停止 | 在根目录运行 `.\Stop-858.cmd`。等待追踪服务正常退出，通常约两分钟。应用进程和本项目容器停止，数据库卷、成品和实验保留。 |

## 结果解读

- [实测模型结构](evidence/attention.json)来自 Qwen2.5-0.5B-Instruct 的一次 CUDA 前向计算。示例语句分为 6 个词元，加聊天模板后共 35 个词元。24 层 Transformer 每层含 14 个查询头，共享 2 个键值头。每个头的注意力矩阵为 35 × 35，未来位置最大权重为 0。归一化行和最大误差约 0.000355。安装模型的配置上限为 32,768 个位置，工作台把日常输入限制在 3,072 个词元。
- 模型按通道执行不同任务。桌面端以本机模型组织摘要、选择候选或给出建议，并由资料、规则和审批流程复核。云端基准包含 Qwen Flash 70 次与 DeepSeek 2 次。按记录中的 Token 和当时单价估算 0.018838 元。实际金额以服务商账单为准。离线复算不会访问云服务。
- [LoRA](evidence/lora-initial.json) 的宏平均 F1 为 0.3750，提示基线为 0.3333，检索增强为 0.2500。范围定位和时移方向各 2 个样本均误判为采样条件。四类 F1 分别为 0、0、0.5、1。重新加载的 8 条预测与训练结束时一致，其中答对 4 条。
- [检索、排队与业务对照](evidence/measurements.md)按首轮和复测分别保存。检索 Hit@5 均为 12/12，样本难度不足以区分方法。队列 P95 的首轮和复测排序不同。M02 的校对版在原 4 份简报上回测，仍需独立样本。人工时长、判分标签及一周学习效果均为模拟。
