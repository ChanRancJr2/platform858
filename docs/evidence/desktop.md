# 桌面端验证

首次桌面联调于 2026-12-23 在 Windows、Microsoft Edge 上完成。测试所用的输入、对账和发布均为合成演示数据。只使用回环地址。网页中的新输入由本机处理。

[工作台总览](overview.png)

主机和独立副本分别执行了 19 步浏览器操作，每次均核对 13 个异步任务和 15 次桌面模型调用。图文、下载文件和视频轨道由独立进程核验。详细记录见[主机](desktop-journey.json)、[隔离副本](isolated-desktop.json)与[重启核对](persistence.json)。

| 复现命令 | 验证过程 |
|---|---|
| `Check-858.cmd` | 检查 HTML、模块脚本类型、实际 HTTP 接口、任务处理和本机数据服务 |
| `Verify-858.cmd` | 离线核对清单与证据路径，重算逐项评测及 LoRA 的宏平均 F1。不会重放云端请求。 |
| `cd web` 后 `npm run test:entrances` | [六个独立入口](entrances.json)与私教复用同一计划 |
| `npm run test:handout` | [新增资料、修订、制作与下载](handout.json)。在 backend 下继续运行 `python -m academy.evaluations.verify_desktop --handout` 解码两段配音视频。 |
| `npm run test:supplement` | [题量不足后复核已生成候选，确认后再分配](supplement.json) |
| `npm run test:feedback` | [发送后追问比例、返回会话、工具成功计数](feedback.json) |
| `cd web` 后 `npm test` | Playwright 对总览与六工作区逐个访问，在 1440、1024、768、390、320 像素宽度下检查，共 35 项。结果见 [页面检查](screens.json)。 |
| `npm run test:journey` | 导入咨询、解析截图、更新索引、检索和本机生成，创建五个渠道的内容。实际检查视频尺寸和时长并下载两个 MP4。编辑一张图，模拟发布并转入顾问，语音接待、跨日跟进、报名、核款、部分退款、入班。继续组卷、签分、恢复草稿、复练、独立复测，生成快照。 |
| `python -m academy.telemetry` | 从后台任务与调用回执导入本地 Langfuse，使用公开 API 回读，核对各节点数量，生成 [追踪核对记录](traces.json)。 |

首次使用桌面服务时，补齐 Windows 的 JavaScript 模块内容类型，分离 Prefect 运行目录，改由正常桌面进程调用本机中文语音。中断的制作计划保留三份成功图文，仅补做两段视频。界面检查记录、运行时日志、原始视频和输入文件留在本地，仓库保留可复现测试和经过筛选的证据。

自托管配置参考 [Langfuse 的初始化说明](https://langfuse.com/faq/all/self-hosting-default-login)。数据库和项目密钥在本机生成，记录任务状态、时间与用量，关闭外部遥测。
