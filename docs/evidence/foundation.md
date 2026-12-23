# 本机基础验证 · 2026-12-23

所有资料为虚构的 858 课程样例。下表记录具体用例，不代表生产吞吐量或经营成效。带服务的程序在本机隔离环境执行。

| 项目 | 方法 | 本轮观察 |
|---|---|---|
| 旧版基线 | 在独立副本运行旧版 scripts/check.ps1 -WithAgent -Offline | 328 项常规、66 项数据库与权限、155 项检索和业务、9 项 Agent、1 项浏览器通过 |
| 迁移与隔离 | pytest tests/test_workspace.py tests/test_migrations.py | 21 项通过。旧 02 仍指向创作，招生不继承旧授权。回退后显式恢复成功 |
| 数据导入 | 在独立 Prefect 环境运行 python -m academy.data_flow 两次 | 27 条含 1 条未获准记录，去重 2 条后共 24 条。形成 8 个跨日案例，其中成交 3 个、未成交 3 个、未知 2 个。第二次复用同一批次。修正 Prefect 空地址导致的事件线程异常后复测通过 |
| 本地感知 | python -m academy.media | Windows 中文 TTS 合成一段咨询，FunASR 正确识别在职、夜间、预算一千二百元、试听请求。RapidOCR 读出截图中的年份、脱敏标识和端点提示 |
| 召回 | python -m academy.search | 18 个分块写入 Elasticsearch，BGE 在 CUDA 生成 512 维向量存入 pgvector。两次检索卷积平台，首两条均为 conv-note 和 conv-clip。第一次 7,133 ms 含重排模型加载，第二次 Redis 命中 85 ms。内部资料及勘误旧版未出现在结果中 |
| 真实模型网关 | 操作员限定的同一条自编讲义问题，逐事件解析并保存实际用量 | Qwen Flash 输入 165、输出 38 Token、16 个事件。DeepSeek V4.1 Flash 1214 输入 143、输出 46 Token、26 个事件。两者都引用讲义第 18 页并说明重叠。没有读取服务商账单 |

30 项新基础与迁移测试合计通过。云端调用默认关闭。日常启动、页面刷新和离线回归不应消耗云额度。用户自己的凭据、账本、原始响应与本机运行日志不进入 Git。
