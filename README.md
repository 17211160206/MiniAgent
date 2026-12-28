# MiniAgent（灵枢）

MiniAgent 是一个轻量的 Windows 桌面 AI 助手。你可以把几份会议记录交给它，让它找出待办事项、标注出处，再把核对过的结果导出为 Word。

这个分支基于 [mxa-123/MiniAgent](https://github.com/mxa-123/MiniAgent)，重点改进桌面交互、文档处理和老电脑上的使用体验。主窗口使用 Python 和 Tkinter，日常对话无需打开浏览器，也无需另搭 Agent 服务器。

> **使用前请了解**　程序在本机运行，桌面端默认联网调用 DeepSeek，可能产生 API 费用。对话、作为输入的附件内容和工具读取的资料可能发送给模型服务。第一次试用请选不含敏感信息的文件副本。

## 快速开始

先看你拿到的文件。GitHub 的 **Download ZIP** 下载的是源码，和内置 Python 的便携包启动方式不同。

### 已有桌面便携包

1. 将整个 ZIP 解压到有写入权限的文件夹，例如 `D:\MiniAgent`。不要在压缩包内直接运行。
2. 双击 **离线自检.bat**，结果保存在同目录的 `selfcheck.txt`。这一步无需 API Key。
3. 双击 **启动助手.bat**，进入桌面窗口。便携包已包含 Python，无需另外安装。

**Windows 7 用户**请使用面向 Windows 7 SP1 32 位构建的 x86 便携包。该方案使用 32 位 Python 3.7.9、Tcl/Tk 和 x86 UCRT。已在 Windows 11 上使用 32 位运行环境验证，尚未在 Windows 7 真机上验证。离线自检通过后，还需单独测试模型连接。

### 从源码运行

在较新的 Windows 上，准备带有 Tkinter 的 Python 3.8 或更高版本，并确保能在终端运行 `python`。已下载源码的用户可以解压后直接双击 **run.bat**。使用 Git 获取本分支可运行以下命令。

```powershell
git clone --branch develop https://github.com/17211160206/MiniAgent.git
cd MiniAgent
python desktop.py
```

桌面端基本功能使用 Python 标准库。需要可选的 `requests` 依赖时，可运行 `python -m pip install -r requirements.txt`。

### 首次连接模型

1. 在 [DeepSeek 开放平台](https://platform.deepseek.com/) 创建 API Key。
2. 在首次启动向导中填入密钥。项目预填的模型是 `deepseek-flash`，服务地址是 `https://api.deepseek.com/v1`。
3. 点击 **测试连接**，成功后点击 **保存并开始**。以后可在 **设置 → 模型服务** 中修改。

如果服务提示模型不存在，请核对账号可用的模型名称并修改预填值。离线自检只检查本地环境，无法验证密钥、额度或模型是否可用。

## 第一次任务：把会议记录整理成待办表

新建一个文件夹，放入两份测试用的会议记录。在输入框上方点击 **切换目录** 选中它，再用 **引用工作区文件** 选取材料。也可以通过 **添加附件** 直接选择文件。

把下面这段话发给助手。

> 请对照这两份会议记录，按「事项、负责人、截止日期、来源文件」整理成表格。没写明的地方填“待确认”，两份记录有冲突的地方单独列出。先在对话里展示，不要修改原文件。

核对人名、日期和出处后，点击 **导出回复为 Word**。要把多份材料整理成一篇报告，也可以从新会话的 **汇总报告** 入口选择 1 到 7 份材料，核对报告正文后再保存。

## 日常操作

| 想做什么 | 在哪里操作 |
| --- | --- |
| 找回旧对话 | 按 `Ctrl+F` 或点击左侧「搜索会话」 |
| 发送多行消息 | `Shift+Enter` 换行，`Enter` 发送 |
| 发送截图 | 在输入框按 `Ctrl+V` 粘贴。能否识别图片取决于所选模型 |
| 处理文档 | 添加 Word（`.docx`）或 Excel（`.xlsx`）附件，也可引用工作区文件 |
| 先确认步骤 | 勾选「先看计划再执行」，检查计划后再决定是否继续 |
| 调整开机自启 | 打开「设置 → 通用」 |

### 用斜杠选择操作和技能

在空输入框输入 `/`，继续输入关键词筛选，用方向键选择、回车确认。列表里也会显示可用技能。

| 命令 | 用途 |
| --- | --- |
| `/new` | 新建对话 |
| `/plan` | 开启或关闭「先看计划再执行」 |
| `/skills` | 打开技能管理 |
| `/context` | 查看上下文占用明细 |
| `/compact` | 预览并压缩上下文 |

**把常用要求保存为技能。** 如果你每周都要整理会议记录，可以在 **设置 → 技能管理 → 创建技能** 中保存上面的整理规则，也可以让 `skill-creator` 帮你起草。已有技能支持从 Markdown 文件、包含 `SKILL.md` 的目录或单技能 ZIP 导入。

在消息开头、空格或换行后输入 `/` 即可插入技能标签。一个会话可以同时选用多个技能。**发送消息后，技能仍对当前会话生效**，点击标签上的 × 即可移除。只导入你信任的技能，使用前检查其中的指令和脚本依赖。

### 长对话如何继续

点击输入框右下角的 **上下文**，可以查看系统提示、用户消息、模型回复、工具结果和技能等内容分别占用了多少空间。这里显示的是本地估算值，不能用来核对账单。

当对话接近历史条数上限或上下文容量的 85% 时，程序会尝试在本地提取摘要。你也可以用 `/compact` 主动预览和编辑摘要，保留关键决定、数字和文件名。压缩不会删除原消息，可从摘要界面恢复默认历史窗口。使用模型生成摘要前会另行确认。

## 权限与本地数据

「先看计划再执行」让你检查任务步骤。输入框下方的「权限」决定工具执行时何时需要确认，两者可以同时使用。

| 权限模式 | 适用场景 |
| --- | --- |
| 每次询问 | 初次使用或处理重要文件时，逐次核对需要授权的操作 |
| 必要时询问 | 常规操作自动执行，敏感文件和危险命令仍需确认 |
| 完全自动 | 跳过常规确认，仅建议在有备份、可恢复的测试目录中使用 |

工作目录不是系统级沙箱。目录中的链接可能指向外部，命令也可能影响其他位置。批准批量写入、删除或执行脚本前，请检查目标路径和操作内容。

默认数据目录为 `%USERPROFILE%\.miniagent`。复制这个路径到资源管理器地址栏即可打开。

| 文件 | 内容 |
| --- | --- |
| `config.json` | 模型与应用设置，可能包含 API Key |
| `miniagent.db` | SQLite 数据库，包含本地会话记录 |
| `desktop.log` | 桌面端运行日志，用于排查启动和运行问题 |

备份前先退出程序。反馈问题时，请只提供必要的报错片段，删去密钥、私人对话、文件正文和个人路径。

## 开发与打包

桌面入口是 [desktop.py](desktop.py)。[miniagent/](miniagent/) 包含 Agent 执行、模型调用、上下文、技能和文档处理等模块。项目还保留了命令行入口 `run_cli.bat` 和浏览器入口 `run_web.bat`。

**运行桌面测试**（在仓库根目录执行）

```powershell
python -m unittest discover -s tests -p "test_desktop*.py"
```

**构建 x86 便携包**需要准备包含 Tcl/Tk 的完整 32 位 Python 3.7 运行目录，以及 Windows SDK 的 x86 UCRT 目录。按本机实际位置替换下面的示例路径，输出 ZIP 必须使用尚不存在的文件名。

```powershell
python packaging/build_desktop_x86.py --runtime "D:\runtime\python37-x86" --ucrt "D:\runtime\ucrt\x86" --output "MiniAgent-Desktop-x86.zip"
```

[打包脚本](packaging/build_desktop_x86.py) 会检查运行库架构和 ZIP 完整性。分发前请在新目录解压，运行离线自检并验证目标系统上的启动和模型连接。打包会收录 `skills/` 目录，请先确认其中没有私人技能或敏感资料。

<details>
<summary>其他打包入口（维护旧版本时使用）</summary>

以下路径均以仓库根目录为起点。发布上文介绍的桌面 x86 便携包时，只需使用 `packaging/build_desktop_x86.py`。

| 用途 | 入口 |
| --- | --- |
| 桌面安装程序 | `installer/build_installer.bat` |
| 旧版命令行和网页便携包 | `packaging/make_portable.bat` |
| 旧版 Win7 命令行和网页便携包 | `packaging/make_portable_win7.bat` |
| 仅检查旧版 Win7 源码兼容性 | `packaging/check_win7_compat.bat --src-only` |
| 旧版 NSIS 安装程序 | `packaging/build_installer.bat` |

</details>

## 常见问题

**双击后没有窗口怎么办？**

源码版请运行 `run_debug.bat` 保留错误提示，也可用 `python -m tkinter` 检查图形组件。便携版请确认已完整解压，再查看 `selfcheck.txt` 和 `desktop.log`。

**能不能断网使用？**

可以离线运行自检。默认桌面配置下，对话、生成报告和模型辅助创建技能都需要连接模型服务。使用云端模型无需让另一台个人电脑保持开机。

## 来源与许可

本分支基于 [MiniAgent（灵枢）原项目](https://github.com/mxa-123/MiniAgent)。原项目的插件化内核设计参考了 DeepSeek Harness，本分支的权限交互和斜杠菜单参考了 [Kimi Code](https://github.com/MoonshotAI/kimi-code)。

项目许可见 [packaging/LICENSE.txt](packaging/LICENSE.txt)。可用于学习、研究和个人用途，复制、修改或分发时须保留许可声明。浏览器预览所用 Mermaid 和 KaTeX 的来源与许可见 [第三方资源说明](miniagent/assets/web/NOTICE.txt)。
