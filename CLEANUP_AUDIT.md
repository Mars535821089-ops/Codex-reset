# Codex Reset Notifier 冗余代码安全清理审计

审计日期：2026-08-29

审计范围：本仓库全部产品文件、测试文件与测试 fixture。测试文件全程只读。

约束：仅判定冗余，不改变业务逻辑、接口、参数、返回值、异常、报错文本或测试。

## 1. 项目理解总结

### 1.1 完整目录树与分类

```text
Codex reset/
├── .gitignore                              # Git 发布卫生规则
├── CLEANUP_AUDIT.md                        # 本审计记录
├── README.md                               # 使用与运维文档
├── com.mars.codex-reset-notifier.plist     # macOS LaunchAgent 配置
├── configure-pushcut.command               # Pushcut Keychain 配置入口
├── src/
│   └── codex_reset_notifier.py             # 全部业务源码
└── tests/                                  # 测试，审计中未修改
    ├── fixtures/
    │   └── status.json                     # 状态 API 固定样本
    ├── test_cycle.py                       # 状态机与重试测试
    ├── test_entrypoint.py                  # CLI 入口顺序测试
    └── test_status_api.py                  # API 解析与 Pushcut URL/请求测试
```

静态资源、数据库、vendored 第三方脚本：无。

### 1.2 整体用途

这是一个本地 macOS 定时通知器。LaunchAgent 每 120 秒启动一次 Python 程序，经 Mac 本机代理读取 `codex-resets.com` 的公开状态 API；当确认出现新的 reset 事件时，分别发送 macOS 本地通知和 Pushcut webhook。Pushcut webhook 只保存在 macOS Keychain。程序不调用模型、不启动 AI CLI，也不消耗 Codex 配额。

### 1.3 全部入口与触发点

1. `com.mars.codex-reset-notifier.plist`：登录加载并每 120 秒执行 `/usr/bin/python3` 与安装后的通知器脚本。
2. `src/codex_reset_notifier.py` 的 `if __name__ == "__main__"`：CLI 主入口，调用 `main()`。
3. 默认 CLI：执行一次状态拉取与通知状态机。
4. `--configure-pushcut`：打开隐藏 AppleScript 输入框，将校验后的 webhook 写入 Keychain。
5. `--test-mac`：发送一次本地 macOS 测试通知。
6. `configure-pushcut.command`：面向 Finder 双击的配置入口，转调已安装脚本的 `--configure-pushcut`。

### 1.4 模块、类与函数说明

- `Observation`：不可变事件值对象；保存 reset ID 与通知摘要，并拒绝空 ID。
- `CycleResult`：不可变执行结果值对象；保存 `seeded`、`unchanged`、`pending`、`delivered` 或 `already-running` 状态。
- `parse_status`：读取 API 的 `data.latest_reset`，校验事件和 ID，生成通知摘要。
- `fetch_status`：加载 ETag 缓存，经代理请求状态 API，处理 304、HTTP 错误、网络错误和 JSON 错误，并原子保存缓存。
- `send_mac_notification`：通过 `osascript` 发送 macOS 本地通知。
- `_validate_pushcut_url`：只接受 HTTPS、`api.pushcut.io`、默认 443、无用户信息且路径非空的 webhook。
- `send_pushcut_notification`：从 Keychain 读取 webhook，经代理发送无正文 POST；隐藏响应正文和 secret。
- `_build_pushcut_request`：构造免费固定通知 webhook 所需的无正文 POST。
- `_security_framework`：通过 `ctypes` 加载并声明 Security.framework Keychain 函数签名。
- `_keychain_read`：从指定 service/account 读取 webhook，失败时返回固定业务错误。
- `_keychain_write`：更新或新增 Keychain 项，释放 CoreFoundation 对象并保留系统错误码行为。
- `configure_pushcut`：显示隐藏输入对话框、校验 URL 并写入 Keychain。
- `_read_json`：UTF-8 读取 JSON 文件。
- `run_once`：创建私有运行目录、取得非阻塞文件锁、拉取并解析状态，然后进入通知状态机。
- `main`：解析 CLI 参数、分派入口、输出正式状态或固定错误文本并返回退出码。
- `run_cycle`：负责首次播种、去重、跨轮次 pending、逐通道重试和原子状态持久化。
`_save_state`：使用同目录临时文件、0600 权限、flush/fsync 和原子 replace 保存 JSON；失败时清理临时文件并原样抛出异常。

### 1.5 完整数据流

```text
launchd / CLI
  -> main
     -> run_once
        -> 文件锁
        -> fetch_status
           -> http-cache.json / ETag
           -> 本机代理 -> codex-resets.com
           -> _save_state(http-cache.json)
        -> parse_status -> Observation
        -> run_cycle
           -> state.json
           -> 新事件: pending(mac=true, push=true)
           -> send_mac_notification -> Notification Center
           -> send_pushcut_notification
              -> Keychain -> 本机代理 -> api.pushcut.io
           -> 每个成功通道立即持久化
           -> 全部成功后清空 pending
```

配置流：`configure-pushcut.command -> main(--configure-pushcut) -> configure_pushcut -> 隐藏输入 -> URL 校验 -> Keychain`。

### 1.6 分支、异常与边界场景

- API 缺少 `latest_reset`、值为空或 ID 非字符串/空白：保留原有 `ValueError` 文本。
- API 返回 304 且有缓存：使用缓存 payload；其他 HTTP 错误保留状态码错误。
- 网络、超时或 JSON 解码失败：统一为 `status API unavailable`。
- 重复进程无法取得锁：返回 `already-running`，不重复执行。
- 首次运行：只播种，不发送历史事件通知。
- reset ID 未变化：返回 `unchanged`。
- 新事件：先持久化 pending，再投递，避免崩溃丢事件。
- 单通道发送失败：捕获后保留该通道 pending；下一轮只重试未成功通道。
- 旧事件尚在 pending 时出现新事件：先完成旧事件，再由下一轮处理新事件。
- Keychain 不存在、URL 非法、AppleScript 失败、文件系统失败：由 `main` 保留既有异常映射和退出码。
- 原子写入失败：尝试关闭描述符并移除临时文件；兜底异常原样抛出。

### 1.7 外部依赖

- Python 3.9+ 标准库；无第三方 Python 包。
- macOS：launchd、AppleScript、Security.framework、CoreFoundation.framework、Keychain、Notification Center。
- 网络：`https://codex-resets.com/api/v1/status`、`https://api.pushcut.io/...`。
- 本机代理：`http://127.0.0.1:1082`。
- 文件：`http-cache.json`、`state.json`、`notifier.lock`、stdout/stderr 日志；均在仓库外运行目录。
- 环境变量、数据库：无。

### 1.8 文本调用关系

```text
LaunchAgent -> Python module main guard -> main
main(default) -> run_once
run_once -> fetch_status -> _read_json / _save_state
run_once -> parse_status -> Observation
run_once -> run_cycle
run_cycle -> CycleResult / Observation / _save_state
run_cycle -> send_mac_notification
run_cycle -> send_pushcut_notification
send_pushcut_notification -> _keychain_read -> _security_framework
send_pushcut_notification -> _validate_pushcut_url -> _build_pushcut_request
main(--configure-pushcut) -> configure_pushcut
configure_pushcut -> _validate_pushcut_url -> _keychain_write -> _security_framework
main(--test-mac) -> Observation -> send_mac_notification
main guard -> SystemExit(main())
```

对外或动态边界：CLI 参数、LaunchAgent、Finder 双击脚本、Keychain C API、AppleScript、dataclass 生成方法、JSON 状态字段、sender 回调协议。其余函数只由同模块或测试静态调用。

## 2. 冗余风险分级清单

### 【确认可安全移除】

业务源码：无。

审计工具生成的 `.ruff_cache/` 已移出项目。证据：它由 Ruff 扫描生成、不在初始产品文件清单中、不被任何入口引用、仅含 Ruff 缓存元数据。它不是业务源码，且可从废纸篓恢复。

### 【高度疑似冗余，人工复核】

1. `src/codex_reset_notifier.py:113`，`send_pushcut_notification(observation: Observation)` 的 `observation` 参数。
   - 片段：`def send_pushcut_notification(observation: Observation) -> None:`
   - 疑点：函数体不读取该参数。
   - 保留理由：它实现与 `send_mac_notification` 相同的 sender 回调签名，`run_cycle` 统一传入 `Observation`；删除会改变接口和调用约定，违反本次约束。

2. `src/codex_reset_notifier.py:320,340`，状态 JSON 顶层 `summary` 字段。
   - 片段：`"summary": observation.summary` / `state.update(..., summary=observation.summary, ...)`
   - 疑点：当前模块不从顶层读取该字段。
   - 保留理由：这是序列化状态 schema，可能供人工诊断或外部工具读取；序列化字段属于明确禁止自动删除范围。

### 【不可判定，禁止改动】

- `ctypes` 的 Security.framework/CoreFoundation.framework 函数签名与调用：系统动态链接边界。
- LaunchAgent plist、`configure-pushcut.command`、CLI 参数：外部入口与配置驱动。
- `@dataclass` 类与生成方法：装饰器驱动。
- `mac_sender` / `push_sender`：回调注入协议。
- Keychain service/account 常量、状态枚举文本、URL、代理、路径和 plist 配置：配置与常量。
- `except`、重试、临时文件清理、锁、权限、fsync：异常兜底与数据完整性逻辑。
- `--test-mac`：公开 CLI 入口，不因默认路径不调用而删除。
- 所有测试、fixture、README 文档与安全注释：按约束原样保留。

## 3. Diff 变更预览

没有业务源码满足删除标准，因此业务源码删除 diff 为空：

```diff
# no business source lines removed
```

仓库卫生变更仅包括新增本审计文档、`.gitignore`，以及移走静态扫描生成的 `.ruff_cache/`；不改变运行行为。

## 4. 清理后的完整项目源码

清理后的完整源码就是本仓库当前目录树。所有产品源文件与清理前备份逐字节一致：

- `src/codex_reset_notifier.py`
- `com.mars.codex-reset-notifier.plist`
- `configure-pushcut.command`
- `README.md`
- `tests/` 全部文件（未修改）

产品源码没有被重写或格式化，避免产生无意义 diff。Git 提交保存完整目录结构和每个文件的全文，可直接审核、克隆和回滚。

## 5. 校验与回滚方案

### 5.1 必须执行的校验

```sh
PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -c 'from pathlib import Path; p=Path("src/codex_reset_notifier.py"); compile(p.read_text(encoding="utf-8"), str(p), "exec")'
ruff check src/codex_reset_notifier.py --select F401,F841,F821,E902
plutil -lint com.mars.codex-reset-notifier.plist
zsh -n configure-pushcut.command
```

### 5.2 功能回归清单

- 首次状态播种不通知。
- 相同 reset ID 静默。
- 新 reset 同时投递 Mac 与 Pushcut。
- Pushcut 失败后重试且不重复 Mac 通知。
- pending 旧事件不会被新事件覆盖。
- 空/缺失 reset ID 被拒绝且不写状态。
- ETag/304 缓存路径、HTTP/网络/JSON 错误映射保持不变。
- Keychain 隐藏输入、读取、更新和固定错误文本保持不变。
- Pushcut URL 端口/主机/协议限制保持不变。
- LaunchAgent 每 120 秒运行且最近退出码为 0。
- iPhone、iPad、Apple Watch 的实际 Pushcut 通知链路验收。

### 5.3 回滚

- 原始项目备份保存在仓库外：`/Users/mars/projects/Codex reset.backup-20260829-1540`。
- 业务源码未发生变化；若需回滚仓库卫生文件，可从 Git 首个提交审阅并恢复指定文件。
- 不使用 `git reset --hard`、强推或批量覆盖。优先通过新提交恢复，确保历史可审核。
- 运行时 Keychain、状态、缓存和日志不进入 Git；回滚源码不会删除任何凭据或运行状态。
