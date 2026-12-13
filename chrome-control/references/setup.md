# Windows 首次设置

需要适合这台电脑的安装步骤时，告诉 Codex「用 $chrome-control 带我安装 Chrome 扩展」，或从技能目录运行 `scripts/chrome.ps1 guide`。回执会给出已打包的扩展文件夹绝对路径、实际安装脚本和 Chrome 按钮名称。

1. 运行本技能的 `scripts/setup.ps1`。它使用 Windows 自带的 .NET Framework 编译本机程序，写入当前用户的 `%LOCALAPPDATA%\CodexChromeControl\`，并注册 `HKCU\Software\Google\Chrome\NativeMessagingHosts\local.codex.chrome_control`。无须管理员权限。如果已经安装，直接进行下一步。
2. 在要使用的 Chrome 配置中打开 `chrome://extensions`，开启「开发者模式」，点「加载已解压的扩展程序」，选择本技能的 **extension** 文件夹（里面有 manifest.json）。这个目录需要保留在原位。扩展名为「Chrome 网页控制」。
3. 如果 Chrome 显示安装权限，请按提示确认。全新安装默认允许普通 HTTP 和 HTTPS 网页，包括该配置中已登录的网站。在某个网站的弹窗关闭「当前网站」可将其排除。关闭「默认允许所有网站」后，仅单独允许的来源可用，范围是相同协议、主机和端口。
4. 用 `scripts/chrome.ps1 status` 检查本机连接，用 `scripts/chrome.ps1 tabs` 核对已允许的标签。日常使用可以直接用自然语言调用 `$chrome-control`。

本机命令和扩展通过 Chrome Native Messaging 以及仅限当前 Windows 用户的本地命名管道交换消息。一个 Windows 用户同时连接一个 Chrome 配置。Chrome 启动时扩展重新建立本机连接。调试端口 9222 的设置与本连接独立。扩展只操作授权网站的顶层文档，普通文字输入和 DOM 点击适用于支持这类事件的控件。

标签定位随安装生效。普通网页包含 `http://localhost` 上的应用。已在 Chrome 打开的本地 HTML 也可操作，受此扩展的「允许访问文件网址」设置约束。Chrome 设置页、应用商店和其他扩展阅读器的处理方式见[特殊标签与远程调试](tab-types.md)。

从旧版升级时，将新版技能文件复制到原安装目录，用 `scripts/setup.ps1 -UpdateOnly` 更新已注册的本机程序。在 `chrome://extensions` 找到「Chrome 网页控制」，点一次刷新。如果 Chrome 要求确认新增权限，确认后启用。运行 `status`，核对返回的 `version` 与本技能 [extension/manifest.json](../extension/manifest.json) 中的版本一致。升级保留之前的全站或逐站模式，以及排除的网站。

`open URL` 默认后台打开并保留标签。已经有唯一匹配的可用标签时直接复用。同一网址有多份时优先匹配当前标签或唯一的任务标签，无法区分时返回 `AMBIGUOUS_TAB`。要继续操作原表单，可直接使用已核实的标签 ID。

允许的网站可在后台读取、点击、填写、选择和核对表单值。用 `locate '完整标题或网址'` 可查找已有后台页。`tabs` 的默认列表仍限于当前获准页面、技能打开的任务页、单独授权的网站及获准的本地文件。

## 临时标签与电源

`read-url.ps1` 只对新开的普通网页申请关闭令牌。读完全部分页或等待失败后尝试清理，已打开的本地文件和复用的标签会保留。需要 PDF 阅读器接手时保留页面，读取结束后可用回执中的 `cleanup.closeToken` 清理。使用 `-KeepOpen` 可直接保留页面。

例如，要在后台列出网页的全部控件，可在技能目录中运行以下命令。先等页面载入，再逐页列出控件。异步加载的页面还可用 `wait TAB text '完成' 10000` 等待目标文字。令牌只属于本次新开的后台标签。扩展重启、页面跳转或用户接管后，旧令牌失效。

```powershell
$cc = Join-Path (Get-Location) 'scripts\chrome.ps1'
$opened = & $cc open 'https://example.com/' --temporary | ConvertFrom-Json
if (-not $opened.ok) { throw $opened.error }
$tab = $opened.data
try {
    $ready = & $cc wait $tab.tabId ready 10000 | ConvertFrom-Json
    if (-not $ready.ok) { throw $ready.error }
    $offset = 0
    do {
        $page = & $cc controls $tab.tabId $offset | ConvertFrom-Json
        if (-not $page.ok) { throw $page.error }
        $page.data.controls
        $offset = $page.data.nextOffset
    } while ($null -ne $offset)
} finally {
    if (-not $tab.reused -and $tab.closeToken) {
        & $cc close $tab.tabId --token $tab.closeToken
    }
}
```

扩展使用 `chrome.power` 的 `system` 级别在运行网页操作时防止系统自动睡眠，允许屏幕关闭。临时阅读和长文分页时，相邻步骤之间最多保持 3 秒。需要覆盖更长的空档时用 `awake 分钟数`，范围 1–120。每次设置会替换之前的期限。`awake off` 结束定时请求，正在执行的网页操作仍会在完成后自行释放。`status` 的 `data.power` 返回接口是否可用（`supported`）、是否持有请求（`holding`）和定时截止时间（`until`，UTC）。系统已睡眠时需先恢复运行。[Chrome 电源管理](https://developer.chrome.com/docs/extensions/reference/api/power)

## 连接诊断

| 现象 | 下一步 |
| --- | --- |
| `REGISTRY_ACCESS_DENIED` 或旧脚本的 `Requested registry access is not allowed` | 终端读取本机程序注册项时被拒。读取链接时按下方的一次命令审批流程继续。 |
| `HOST_NOT_INSTALLED` | 核对当前 Windows 用户和已有安装。确认缺少本机程序后执行首次设置。 |
| `BRIDGE_BUSY` | 本机程序正在处理另一条命令。只读请求在发送前会再等一段时间。仍返回忙时，等前一条完成后再查询。 |
| `BRIDGE_OFFLINE` | 打开目标 Chrome 配置，在扩展弹窗检查连接，必要时点「重新连接」。旧版的 `BRIDGE_OFFLINE_OR_BUSY` 同时可能表示上一条命令仍在执行。 |
| `BRIDGE_CONNECTION_ERROR` | 连接命名管道时发生其他错误。查看回执中的 `detail`，并核对扩展弹窗状态。 |
| `BRIDGE_ACCESS_DENIED` | 终端打开当前用户的命名管道时被拒。沙箱内可走同一次命令审批，在用户会话内仍被拒时核对 Chrome 和终端所属的 Windows 用户。 |
| `PROFILE_BUSY` | 已有另一个 Chrome 配置连接。仅在要使用的配置启用此扩展，再点「重新连接」。 |
| `SITE_NOT_SHARED` 或 `open` 返回 `siteShared: false` | 检查弹窗显示的实际网站及排除状态。全站模式可用 `status` 核对；逐站模式以落地页的授权为准。Chrome 设置页和应用商店等受保护页面不支持扩展注入。 |
| 旧版返回 `TAB_NOT_CURRENT` | 运行 `status` 核对版本。在 `chrome://extensions` 刷新「Chrome 网页控制」至 1.5.1 或更高版本，再对原标签重新获取 `controls`。 |
| `TAB_FROZEN` / `TAB_DISCARDED` | `locate` 的 `frozen` 和 `discarded` 表示页面被冻结或已被回收。只需读链接可重新调用 `read-url.ps1`，它会避开这些页面。原页表单等状态依赖该页恢复运行。[Chrome 标签状态](https://developer.chrome.com/docs/extensions/reference/api/tabs) |
| `TAB_NOT_OWNED` / `TAB_PROTECTED` / `TARGET_CHANGED` | 目标已被接管、已固定、正在跳转或与原记录不同。停止清理。需要手动关闭时，由用户明确指定目标后再重新定位。 |
| `cleanup.reason` 为 `NO_CLOSE_TOKEN` | 这次阅读保留了标签。检查本机程序和扩展版本，更新后刷新一次扩展。 |
| `POWER_UNAVAILABLE` | 当前浏览器未提供电源接口，普通网页操作仍可使用。先核对已加载扩展的版本和权限。 |
| `EXTENSION_RELOAD_REQUIRED` | 在扩展管理页刷新「Chrome 网页控制」，再看 `status` 中的版本。旧扩展收到新版静默打开命令时会停止。 |
| `NO_BACKGROUND_WINDOW` | 当前没有可容纳后台标签的普通 Chrome 窗口。下次已有普通窗口时继续。 |
| `FILE_ACCESS_REQUIRED` | 在当前文件标签的弹窗点「扩展详情」，开启 Chrome 的「允许访问文件网址」后重试。[Chrome 文件访问权限](https://developer.chrome.com/docs/extensions/develop/concepts/declare-permissions#allow-access) |
| `LOCAL_TAB_NOT_OPEN` | 在 Chrome 打开用户指定的本地文件，再重试同一网址。 |
| `TAB_NOT_FOUND` / `AMBIGUOUS_TAB` / `TARGET_CHANGED` | 用完整标题或实际网址重新定位，核对所选窗口。 |
| `PDF_VIEWER_REQUIRED` / `BROWSER_UI_REQUIRED` | 通过 PDF 工具、已授权的 DevTools 会话或可见界面继续，按[特殊标签说明](tab-types.md)识别可用操作。 |
| `WAIT_TIMEOUT` | 指定时间内未满足条件。读取目标标签的实际内容，检查是否跳转、文字有无变化或内容尚在加载。 |
| `NO_PAGE_TEXT` / `CONTENT_NOT_READY` / `EXPECTED_TEXT_MISSING` | 正文仍为空、仍在加载，或指定文字尚未出现。慢网页可用 `-TimeoutMs 30000` 延长等待。若标签保留，可在同一标签继续运行 `read-start`。 |
| `SNAPSHOT_EXPIRED` / `SNAPSHOT_REQUIRED` / `SNAPSHOT_LIMIT` | 读取长文时传回同一份 `snapshotId`。读完或两分钟未续读后快照释放；失效时从头读取。单个文档最多保留八份未完成的快照。 |
| `TEXT_NOT_UNIQUE` / `TEXT_NOT_FOUND` | 读取正文，使用原句。重复出现时在 `select-text` 最后提供从 1 开始的序号。它建立原生 DOM 选区，依赖真实鼠标拖动的阅读器须另行核实。 |
| `SCREENSHOT_TAB_NOT_VISIBLE` / `SCREENSHOT_TARGET_CHANGED` | [Chrome 截图接口](https://developer.chrome.com/docs/extensions/reference/api/tabs#method-captureVisibleTab)截取目标窗口所选标签的可见区域。该窗口可以在后台。截图期间切换标签、移走目标或导航后，重新确认目标。 |
| `SCREENSHOT_PERMISSION_REQUIRED` | Chrome 要求截图授权时，在目标网页点一次扩展图标，关闭弹窗后再截图。`activeTab` 授权可在该标签的同来源页面复用。 |
| `OUTPUT_EXISTS` / `IMAGE_SIZE_MISMATCH` | 换一个新的 PNG 输出名；对比截图需使用相同视口尺寸。 |
| `PAGE_LOADING`、`PAGE_CHANGED`、`STALE_REF` | 导航中或文档还未解析时，先等目标文字出现。控件已就绪时可直接操作，无需等图片下载。页面变化后核对标签 ID、实际网址和标题，再取一份正文或控件列表。 |
| `OUTCOME_UNKNOWN`、`PIPE_ERROR` 或脚本注入在导航中断开 | 用 `tabs`、`read` 或 `controls` 核实页面是否已执行动作，尤其是会提交数据的按钮。 |
| `CONTROL_COVERED` | 页面有其他元素遮住目标。检查弹窗或当前布局，再选择用户实际可操作的控件。 |
| `EDITOR_UNAVAILABLE` | 页面尚未加载 Monaco，或未公开 `monaco.editor.getEditors()`。先等编辑器就绪，再重新获取控件。编辑器在 iframe 内时，当前扩展无法直接操作。 |
| `AMBIGUOUS_EDITOR` | 多个编辑器共用同一模型标识。关闭对比视图或定位到独立草稿后再核实。 |
| `EDITOR_READ_ONLY` / `EDITOR_REJECTED` | 编辑器只读或拒绝写入。保留原稿，检查是否选中了只读示例、其他人的共享片段或对比视图。 |

**Codex 沙箱中的链接读取。** 使用已安装技能中的固定脚本，将示例中的路径和网址替换为实际值。网址作为单独的字面参数传入。

```powershell
powershell.exe -NoProfile -File '本技能目录\scripts\read-url.ps1' 'https://example.com/article'
```

注册表、脚本或管道访问在沙箱里明确被拒时，为这条读取命令申请一次 `require_escalated`。审批通过后直接读取目标链接，`status` 留给只查连接的任务。若宿主或用户拒绝这次审批，报告该结果。`SITE_NOT_SHARED` 是 Chrome 的网站授权结果，应尊重弹窗中已有的选择。

失败回执的 `stage` 表示停在 `open`、`wait` 还是 `read`。已取得的标签 ID 会随错误返回。结合 `cleanup` 判断页面是否还在。若返回 `OUTCOME_UNKNOWN`，先按目标网址检查已有标签，核实上一步是否完成。

如需停用，在 Chrome 的扩展管理页停用或移除「Chrome 网页控制」即可断开。彻底卸载时，可一并移除上述名称的当前用户注册项和本机程序目录。

Chrome 的自动调试连接会在请求新的调试会话时询问用户。本扩展保存网站选择，并在执行操作时检查 Chrome 授予的访问范围。[DevTools 自动连接](https://developer.chrome.com/blog/chrome-devtools-mcp-debug-your-browser-session) · [Chrome 扩展权限](https://developer.chrome.com/docs/extensions/reference/api/permissions) · [Native Messaging](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging)
