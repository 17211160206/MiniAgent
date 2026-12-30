# MiniAgent

MiniAgent 是一款为老电脑设计的 Windows 桌面 AI 助手。它能帮你整理文档、核对表格、汇总会议记录，也能在你确认后操作本地文件。

不少人每天还在用 32 位 Windows 7、只有 4 GB 内存的办公电脑。这些电脑处理日常工作依然够用，却常常连新的 AI 工具都装不上。对很多人来说，换一台电脑也不是自己能决定的事。

这个项目想做的，就是让暂时换不了电脑的人，也能在熟悉的桌面上用上 AI。

## 下载

**[到 GitHub Releases 下载 MiniAgent](https://github.com/17211160206/MiniAgent/releases)**

展开版本下方的 **Assets**，挑一个就好。

| 下载哪个 | 怎么打开 |
| --- | --- |
| [EXE 安装版](https://github.com/17211160206/MiniAgent/releases/download/v0.1.0-beta.1/MiniAgent-Desktop-x86-Setup.exe) | 适合每天用。双击安装，之后从桌面打开 MiniAgent |
| [ZIP 便携版](https://github.com/17211160206/MiniAgent/releases/download/v0.1.0-beta.1/MiniAgent-Desktop-x86.zip) | 适合先试试。解压整个文件夹，双击「启动助手.bat」 |

上面的直链指向 **v0.1.0-beta.1**。两种包都带了 Python，不需要自己配环境。文件名里的 `x86` 表示 32 位。`Source code` 是给开发者看的源码，`.sha256` 是校验文件，日常使用不用下载。

**新版启动方式（开发版）**　安装版直接从桌面打开。便携版请完整解压 MiniAgent-Portable-x86.zip，双击 MiniAgent.exe，保留旁边的 app 文件夹。重复打开会唤醒已有窗口。上表的 beta.1 下载仍使用旧版启动方式。

**系统兼容性**　目标系统为 Windows 7 SP1 32 位。目前已在新版 Windows 的 32 位运行环境中测试，尚未在 Windows 7 真机上验证。新版可在「设置 → 通用 → 离线自检」检查运行环境，无需 API Key。自检报告保存在用户目录的 .miniagent/selfcheck.txt。

## 第一次打开

MiniAgent 在本机运行，通过网络调用云端模型。无需在电脑上部署大模型，也不用另外搭建服务器。

首次使用需要一个 API Key，用于连接模型服务。调用可能产生费用。

1. 到 [DeepSeek 开放平台](https://platform.deepseek.com/) 创建 API Key。
2. 打开 MiniAgent，把密钥填进首次启动窗口，点「测试连接」。
3. 连接成功后点「保存并开始」。以后想换密钥或调整模型，去左下角的「设置 → 模型服务」。

如果提示找不到模型，核对一下平台当前提供的模型名称。离线自检通过，只说明本机的程序能跑，不能代替这一步。

> **办公资料请谨慎处理。** 对话、附件内容和助手读取的文件片段可能发给模型服务商。先确认单位允许使用，别拿客户资料、内部合同或同事的个人信息试手。API Key 也请自己保管。

## 试着整理一份会议记录

可以先新建一个文件夹，放两份自己编的会议记录。点「切换目录」选中它，再点「引用工作区文件」选好材料，试着这样问。

> 帮我把这两份记录对一下。哪些事情还没办完？每件事列出谁来办、哪天前办完、在哪份记录里提到过。没写的地方就留空，两边说法不一样的单独列出来。先给我看看，别改原文件。

核对完人名和日期，点「导出回复为 Word」就能保存。如果手头有好几份材料想合成一篇报告，新会话里的「汇总报告」一次可以选 1 到 7 份。

### 常用操作

- **说到一半想换行**，按 `Shift+Enter`。直接按 `Enter` 就会发送。
- **想接着上次聊**，按 `Ctrl+F` 搜索会话，记得一两个关键词就行。
- **想给它看文件**，点「添加附件」选 Word 或 Excel 文件。截图可以直接按 `Ctrl+V` 粘贴，能否看懂图片取决于模型。
- **想先弄清它准备做什么**，点输入框左下角的「＋ → 计划」开启计划模式（或按 `Shift+Tab` 切换，再点状态标签可退出）。开启后会先列出执行计划，确认无误再动手；涉及批量修改时，最好先拿副本试一次。文件上传（图片或文档附件）也在「＋ → 文件」里。
- **换模型或接入其它平台**，在「设置 → 模型服务」添加供应商（支持 OpenAI 兼容格式和 Anthropic 格式），一个供应商下可添加或一键拉取多个模型。点输入框内上方的模型按钮即可打开模型菜单（可切换供应商、在右侧子菜单调整思考强度、底部搜索模型），也可输入 `/model` 唤起菜单、`/provider` 打开供应商管理。其它供应商切换后，文档解析和余额查询等 DeepSeek 专属服务仍只在使用 DeepSeek 官方接口时可用。
- **让 AI 帮你改配置**，内置 `updateConfig` 技能（输入 `/updateConfig` 或直接说「帮我切换到某个模型 / 添加某个模型供应商 / 改成浅色主题 / 调一下思考强度」即可触发）。它通过专用的 `update_config` 工具修改用户目录 `~/.miniagent/config.json` 中的白名单项，自动备份旧文件并热生效；密钥请在「设置 → 模型服务」中填写，不要发到聊天里。更换服务地址时需重新填写密钥。
- **整理侧边栏会话**，右键会话（或点右侧 `···`）可重命名、归档或删除；也可以直接双击会话标题改名。手动改过的名字不会再被自动标题覆盖。归档的会话在侧栏标题栏「≡」菜单的「已归档会话」里查看和恢复，恢复后会回到原来的工作目录。会话和工作区分组按最新一轮对话时间排序，置顶的目录仍排在最前。

### 把常用要求保存为技能

比如每次整理记录，你都希望它标明出处，没写日期就留空。可以在「设置 → 技能管理 → 创建技能」里把这些要求写下来，取个自己记得住的名字。以后在输入框打一个 `/`，选中它就行。

选过的技能会一直留在这次会话里。哪次不想用了，点标签上的 ×。也可以导入 Markdown 文件、带 `SKILL.md` 的目录或单个技能的 ZIP 包。技能能引导助手操作文件，导入前请先看看里面写了什么。

| 输入 | 可以做什么 |
| --- | --- |
| `/new` | 另开一段对话 |
| `/plan` | 打开或关闭「先看计划再执行」 |
| `/skills` | 管理、导入或创建技能 |
| `/context` | 看看对话和文件各占了多少上下文 |
| `/compact` | 一键压缩上下文，自动生成并应用交接摘要 |

### 管理长对话

一次能交给模型看的内容有限。点右下角的「上下文」，能看到大致还剩多少空间。这里是本地估算值，不能拿来对账。

点「压缩上下文」（或输入 `/compact`）后，模型会直接整理早期对话生成交接摘要，并保留最近几轮原文，不用再手动预览确认。完成后对话里会出现一张摘要卡片，点「查看摘要」就能看到当前生效的摘要内容（「上下文 → 查看摘要」也可以打开）。原聊天记录仍完整保留在界面上。

当用量达到上下文容量的约 85%（或逼近预留缓冲线），或快到历史条数上限时，发送消息会自动先在后台压缩再接着发送，中途不需要操作；若自动压缩暂时失败，会保留原上下文照常发送。

### 文件操作权限

建议刚开始把输入框下方的权限设成「每次询问」，看清它要操作的文件和路径再同意。

「必要时询问」会自动执行常规操作，遇到敏感文件或危险命令再问。「完全自动」会跳过常规确认。工作目录也不能隔离所有操作，尤其是目录里有链接，或助手需要执行命令时。重要文件请事先备份。

### 撤销文件修改（开发版）

在「任务中心」选中任务，点「文件变更」查看差异。可以只撤销一个文件，也可以撤销整轮。撤销会删除本轮新建的文件，恢复被改写或删除的文件内容。如果你后来又编辑过文件，程序会停止撤销，避免覆盖你的修改。

桌面端会在内置工具写入前备份文件。命令和 Python 脚本只能按工作目录前后的变化来判断，带星号的文件也可能是其他程序修改的，请核对后再撤销。快照限 2000 个文件，每轮原文件备份上限 64 MB。超限时命令仍可能执行。目录外、链接、部分依赖和缓存目录、第三方工具不在保障范围内。

备份保存在本机 `%USERPROFILE%\.miniagent\undo`，未加密。启动时和运行期间每天清理超过 7 天的备份。清空或删除会话也会清理对应备份。

## 遇到问题

- **便携版双击没反应**，确认整个 ZIP 都已解压，且 `MiniAgent.exe` 旁边的 `app` 文件夹完整保留。新版可在「设置 → 通用 → 离线自检」生成报告（位于 `%USERPROFILE%\.miniagent\selfcheck.txt`）；上表的 beta.1 旧包则运行包内的「离线自检.bat」，结果保存在同目录 `selfcheck.txt`。
- **找不到以前的对话**，在资源管理器地址栏输入 `%USERPROFILE%\.miniagent`。会话保存在 `miniagent.db`，设置在 `config.json`，运行日志在 `desktop.log`。备份前请先退出程序。
- **想反馈问题**，欢迎[提一个 Issue](https://github.com/17211160206/MiniAgent/issues)。写一下系统版本、32 位还是 64 位、点了哪里、看到了什么。贴报错前记得遮住私人信息，尤其别上传配置文件或整个会话数据库。

如果你在老电脑上运行成功，也欢迎分享系统版本和配置，方便其他人判断自己的电脑能否使用。

## 从源码运行

桌面窗口用 Python 和 Tkinter 写成。界面入口在 [desktop.py](desktop.py)，模型调用、工具、技能和文档处理在 [miniagent/](miniagent/)。在较新的 Windows 上，准备带 Tkinter 的 Python 3.8 或更高版本，然后运行下面的命令。

```powershell
git clone --branch develop https://github.com/17211160206/MiniAgent.git
cd MiniAgent
python desktop.py
```

也可以双击 `run.bat`。启动出错时用 `run_debug.bat` 查看报错。命令行和网页入口分别是 `run_cli.bat` 和 `run_web.bat`。

<details>
<summary>桌面测试和打包</summary>

```powershell
python -B -E -s -X utf8 tests/desktop_check.py
python packaging/build_desktop_x86.py --runtime "D:\runtime\python37-x86" --ucrt "D:\runtime\ucrt\x86" --output "MiniAgent-Portable-x86.zip"
```

本地打包需要完整的 32 位 Python 3.7.9（含 Tcl/Tk）、Windows SDK 的 x86 UCRT，以及带 C++ x86 编译工具的 Visual Studio（用于编译 `packaging/launcher.c` 生成 `MiniAgent.exe`）。请替换示例路径，并使用尚不存在的 ZIP 文件名。打包会包含 `skills/`，请先检查是否混入了私人资料。安装包用 NSIS 3 编译 `installer/MiniAgent-Win7-x86.nsi`（设置 `MINIAGENT_STAGE` 为解压后的 ZIP 目录，`MINIAGENT_OUTPUT` 为安装包输出路径）。

[GitHub Actions 工作流](.github/workflows/desktop-x86.yml) 支持手动构建。推送版本标签后，工作流会在测试通过后创建 Release 草稿。安装版使用 [NSIS 脚本](installer/MiniAgent-Win7-x86.nsi) 封装干净解压的便携包。

旧版本的打包入口保留在 `installer/build_installer.bat`、`packaging/build_installer.bat`、`packaging/make_portable.bat` 和 `packaging/make_portable_win7.bat`。只检查旧版 Win7 源码兼容性可运行 `packaging/check_win7_compat.bat --src-only`。

</details>

## 致谢与许可

本项目基于 [mxa-123/MiniAgent](https://github.com/mxa-123/MiniAgent) 开发，感谢原作者。原项目的内核设计参考了 DeepSeek Harness，这个分支的权限交互和斜杠菜单参考了 [Kimi Code](https://github.com/MoonshotAI/kimi-code)。

项目可用于学习、研究和个人用途，复制、修改和分发时请保留[原许可声明](packaging/LICENSE.txt)。Mermaid 和 KaTeX 的来源与许可见[第三方资源说明](miniagent/assets/web/NOTICE.txt)。
