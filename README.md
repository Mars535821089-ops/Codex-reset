# Codex Reset Notifier

本地 macOS 通知器每 120 秒读取一次 `codex-resets.com` 的公开只读状态接口。它不调用模型，不启动 `codex` 或 `claude` CLI，也不会重启 Codex。

## 已安装位置

- 程序：`~/Library/Application Support/CodexResetNotifier/codex_reset_notifier.py`
- LaunchAgent：`~/Library/LaunchAgents/com.mars.codex-reset-notifier.plist`
- 状态：`~/Library/Application Support/CodexResetNotifier/state.json`
- 日志：`~/Library/Logs/CodexResetNotifier/`
- Keychain service：`com.mars.codex-reset-notifier.pushcut`

## 配置 Pushcut

在 Pushcut App 中创建通知并复制完整 webhook URL，然后双击：

`~/Library/Application Support/CodexResetNotifier/configure-pushcut.command`

URL 通过隐藏输入框写入 macOS Keychain，不写进源码、状态文件或日志。

## 管理

查看状态：

```sh
launchctl print gui/$(id -u)/com.mars.codex-reset-notifier
```

暂停：

```sh
launchctl bootout gui/$(id -u)/com.mars.codex-reset-notifier
```

恢复：

```sh
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.mars.codex-reset-notifier.plist"
```

查看错误日志：

```sh
tail -n 50 "$HOME/Library/Logs/CodexResetNotifier/stderr.log"
```

卸载时先暂停，再删除上述程序、plist 和非敏感状态文件。Keychain 项应单独确认后再删除。
