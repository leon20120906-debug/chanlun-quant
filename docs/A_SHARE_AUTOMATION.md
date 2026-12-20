# Windows 一键部署 A 股定时任务

[下载 Windows 64 位便携包](https://github.com/leon20120906-debug/chanlun-quant/releases/latest/download/Chan9_Win64_Ashare.zip) · [返回首页](../README.md)

更新无需重新注册或启用任务。请在原目录使用 [03 一键更新](PORTABLE_UPDATE.md)。

## 首次启用

1. 用 Windows 的“全部解压”把整个 `chan9` 文件夹放进本机可写的短路径，例如 `D:\chan9`。根目录完整路径不要超过 58 个字符。不要覆盖旧项目。GitHub 自动生成的 Source code 压缩包不含便携环境。
2. 双击 `00_一键部署.cmd`，等待离线检查通过。到这一步为止不会注册任务、发送消息或启动 MT5。只运行 A 股无需安装 MT5。
3. 确认 Windows 使用北京时间，登录需要运行任务的 Windows 账号。双击 `02_管理A股自动任务.cmd`，按菜单选择。按回车直接退出。
4. 输入 `ENABLE` 确认启用。若启用收盘任务，按下方步骤完成收件人核对。返回菜单查看两项状态。启用后等下一个触发时间，不立即运行。

| 选项 | 用途 |
| --- | --- |
| 1 | 启用盘中观察和收盘推送 |
| 2 | 启用盘中观察，不需要 Telegram |
| 3 | 启用收盘扫描和 Telegram 推送 |
| 4 / 5 | 分别禁用盘中 / 收盘任务 |
| 6 / 7 | 分别卸载盘中 / 收盘任务 |
| 8 | 刷新状态 |

单项操作不会更改另一项。只想在新电脑静默观察、原电脑仍负责推送时选 **2**。两台电脑不共享发送记录，切勿同时启用相同的收盘推送。安装器不会联系其他电脑关闭任务。

## 运行时间和限制

| 北京时间（周一至周五） | Windows 任务名称 | 行为 |
| --- | --- | --- |
| 09:20 | `Chan9-Ashare-Intraday` | 启动盘中观察，跟踪到 15:00。只写本地状态，不发消息 |
| 16:00 | `Chan9-Ashare-Daily` | 获取股票池，按当天收盘行情扫描，向确认的对话发送正文和 HTML 图册 |

使用 Windows 任务计划程序，无需 Codex 常驻。触发时需保持当前用户登录、电脑唤醒、网络可用。锁屏可保留登录，会话注销或休眠可能错过任务。不会唤醒、补跑或自动重试。交易日历关闭时跳过，日期未知时停止。随包日历仅覆盖 2026 年，跨年先更新日历。没有有效持仓配置时不查持仓卖点。不连接交易终端或下单。

新安装没有旧电脑的盘中跟踪记录。盘中观察与收盘任务可以独立启用，未积累的历史跟踪点不会回填。已完成盘中任务的通达信异常回包按 [7 天保留规则](A_SHARE_DAILY_OFFICIAL_SCANNER.md) 处理。

## 首次配置 Telegram

- 先在 Telegram 中准备自己的机器人和目标对话。个人对话需先向机器人发起对话，群组或频道需授予机器人相应的发送权限。
- 输入 `CHECK` 后，在本机按提示输入 Bot Token 和数字 Chat ID，群组 ID 保留负号。输入不回显。程序只请求 [getMe 和 getChat](https://core.telegram.org/bots/api#getchat)，不发送测试消息。这一步不能证明实际发言和附件权限。
- 核对显示的机器人、目标名称和 ID 尾号。确定无误才输入 `SEND`，允许以后收盘自动推送。输入其他内容取消。此电脑需要能访问 Telegram API。
- 新安装用 [Windows DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 绑定当前用户和项目路径，保存到 `var/a_share/state/current_l0/recipient.dpapi`。不要上传、复制或分享此文件。无需从旧机迁移凭证或伪造发送回执。已有正式收件人记录的安装仍使用原校验，不能通过新机登记绕过。
- 重新启用时可选 `KEEP` 复用或 `CHANGE` 更换。请先禁用收盘任务，确认没有运行中或待核实的发送，再更换。禁用和卸载不删除本地授权。如需彻底移除，在确认无需复核旧投递后手动移除上述加密文件，并在 Telegram 撤销旧令牌。

## 状态与排错

在 `var/output/a_share_current_l0/` 下查看结果。

- `scheduler/日期-intraday.json` 和 `scheduler/日期-daily.json` 是调度检查摘要。盘中 `RUNNING` 只表示独立进程已运行，最终看 `intraday/日期/run_receipt.json`。收盘任务看 `daily/日期/run_receipt.json` 和 `current_delivery_receipt.json`。
- 同日已有目录只核对，不重扫。收盘成功后用本次封存代码执行只读验证。正文和图册分别核对。若出现 `DELIVERY_UNCERTAIN`、`TIMEOUT`、`CHECK_FAILED` 或身份不符，先核对记录和实际对话，不要删除当天目录或手工补发。
- 禁用只阻止后续触发，不中断已启动的工作进程。移动安装目录前应先卸载任务，等任务结束，再在新路径重新部署及登记收件人。同名任务属于其他目录时，安装器拒绝接管。若 Windows 策略不允许注册任务，请联系本机管理员。
- 开发者从源代码安装时，可使用项目内的 `.venv` 和完整构建的 `seg_runner.exe`、`cache_filter.exe`、`chan_py.dll`。还需在 `var/a_share/daily_buy_universe.csv` 准备有效股票池。一般用户直接下载上方便携包即可。
