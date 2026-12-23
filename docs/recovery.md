# 数据迁移与回退

本机 Docker 仅绑定 127.0.0.1。服务名称固定在独立 Compose 项目 course858 下。按 [容器定义](../deploy/compose.yaml) 使用三个独立数据卷。停止服务不会删卷。凭据由 [启动程序](../scripts/services.py) 现场生成，不在代码库中。请把 .local/resume/services.json 与本机卷一同安全保管。

## 0012 到 0013

旧的业务序号和版次一律保留。新系统用 content、admissions 等稳定标识授权。只读视图 academy.historical_owner 为 01 和 02 标注旧创作来源，不产生任何授权。历史 01 中的咨询记录需按业务种类复核后导入。旧 02 的原片、预览及时间线不授予招生。未知标识不自动归类。

在专用本机测试环境，以下命令从 backend 目录运行。先停止 API 和 Worker，核对连接身份与版本。现有资料应先独立备份再操作。

```powershell
python -m academy.migrate --to 0013
python -m academy.migrate --to 0012 --rollback
python -m academy.migrate --to 0013 --restore
```

回退会将新 schema 更名为 academy_held，并保留历史表和写入新结构的数据。此时普通升级会失败，显式恢复才会重用原数据。已有更高版本时先逐版本回退。程序使用本项目配置，不采用环境中的 DATABASE_URL。

## 复验

```powershell
$env:ACADEMY_TEST_DB = 'disposable'
python -m pytest tests/test_workspace.py tests/test_migrations.py
```

测试生成随机数据库名，只销毁本次创建的临时库。写入同编号的旧 01、02 和未知归属素材，检查原始记录、重复迁移、回退、误用普通升级的拒绝和显式还原。旧版代码在 Git 提交 48241e0 可独立还原。
