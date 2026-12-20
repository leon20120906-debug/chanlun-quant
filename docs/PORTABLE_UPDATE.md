# 新电脑从 GitHub 更新

[完整便携包](https://github.com/leon20120906-debug/chanlun-quant/releases/latest/download/Chan9_Win64_Ashare.zip) · [旧版更新入口补丁](https://github.com/leon20120906-debug/chanlun-quant/releases/latest/download/Chan9_Updater.zip) · [A 股自动任务](A_SHARE_AUTOMATION.md)

## 平时怎么更新

双击项目根目录的 `03_从GitHub更新.cmd`。只读查询 GitHub 最新正式 Release，版本相同直接退出。有新版本时，在本机下载、核验、备份并安装。无需 Git、GitHub 账号或管理员权限。不会把本机文件上传到 GitHub。

- 请使用原来的本地目录，保持 Windows 登录用户不变。预留至少 1 GB 可用空间，更新期间不要手动启动其他入口。不要把新版本整包覆盖解压到旧目录。
- 先等本目录的 MT5 周期程序、分钟监控或 A 股任务退出。更新器不会停止它们。已启用任务在触发前 30 分钟至触发后 10 分钟内也会避让。无需停用或重新安装 Windows 任务。
- 只更新正式包管理的文件。保留 `config`、`rust_core/config`、`delivery/config`，保留 MT5 目录选择、本地密钥、股票池、跟踪状态、发送回执、行情、历史报告、用户新增文件及现有任务注册。若发生程序文件冲突，更新器会停止并提示，请先另存并核对改动。
- 下载和隔离检查失败不会替换程序。安装后自检失败时，自动恢复被替换的文件。备份保存在 `.chan-update/backup-日期-时间-编号`，只包含本次变更涉及的旧程序文件。遇到断电或恢复未完成，请保留整个目录，先不要运行程序，重新双击 03，恢复完成后再运行一次 03。
- 更新不启动 MT5、选股、推送或交易。若包内有新版指标，外部终端不会被自动改写。按需另行运行 01，注意同名文件保护。正式规则变更后，原程序下一次运行仍可能按原规则重算历史。
- 已安装的交易日历也按配置保留。跨年或遇到配置格式升级时，请看对应版本说明单独处理。

## 已使用旧版

如果原目录已有 03，直接用 03。若只有 00、01 或 02，先下载上面的 `Chan9_Updater.zip`。将补丁解压到空文件夹，再把其中 `chan9` **里面的内容**复制到原项目根目录，让 03 与 00 并排，合并 `deploy` 目录。补丁不含配置或业务数据。若提示替换已有更新脚本，先核对版本。只需补一次。

支持此前发布的 A 股自动任务便携包及同批次的初版 Windows 便携包。缺失 `deploy/sha256.json`、损坏的安装或 Git 源码目录会被拒绝。补丁不会为初版自动注册任务。

## 开发电脑如何发布更新

本机保存或提交代码不会自动发布。先审核并提交要共享的改动；新电脑只跟随正式 Release，跳过草稿、预发布和普通分支提交。Windows 便携版的下载文件名固定为 `Chan9_Win64_Ashare.zip`。

常规 Python 和文档改动可在干净的 Git 源码目录用 `deploy/build_portable_release.py` 打包。准备上一版官方 ZIP、GitHub 给出的 SHA-256 和该版本对应的完整提交号。选择新的标签和严格递增的构建号，输出目录须尚不存在。例如：

```powershell
python -B -X utf8 deploy/build_portable_release.py --base D:\build\previous.zip --sha256 <旧包的SHA256> --from-commit <旧版本40位提交号> --tag <新标签> --build <更大的整数> --out D:\build\next
```

打包器只取上次发布至当前 HEAD 的已提交差异，复用上个包的便携环境，执行离线检查，生成完整包和更新入口补丁。它不执行远端发布。涉及 Rust、MQL、依赖和配置契约变化时，需另行重建并核对原生组件或完整便携包。保留 `deploy/version.json` 的产品名，使用新标签和更大的构建号；`deploy/sha256.json` 须列出除自身外的所有文件及 SHA-256。

发布前核对两份附件不含本机配置、凭证、个人数据及运行记录。用对应提交和同名标签创建 GitHub Release，上传两份附件，核对文件大小和 SHA-256，再发布为最新正式版。不要在旧标签上替换文件。
