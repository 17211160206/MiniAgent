# MiniAgent（灵枢）

**一个会自己干活的 AI 助手。** 你说一句「把桌面这些照片按月份整理好」，它会自己拆步骤、动手做、看结果，不对就换个办法，直到把事办完。

它和聊天 AI 的区别只有一句话：**聊天 AI 给你答案，它帮你把活干完。**

- 有软件窗口：双击 `run.bat` 直接开一个桌面窗口，不用开浏览器、不用记命令
- 有安装包：`dist/MiniAgent-安装包.exe` 双击就装，不用管理员权限、不用先装 Python
- 多个模型随时切换：云端、本地 Ollama、离线演示都存进同一个「模型目录」，窗口顶上一拉就换，不用改配置文件
- 四档模式：极简 / 标准 / 编程 / 创作，按任务挑一档，自动调整步数和提示词
- 本地优先：文件、对话都留在你自己的电脑里，断网也能用
- 全免费、全开源：[github.com/mxa-123/MiniAgent](https://github.com/mxa-123/MiniAgent)
- 老电脑：源码方式仍可在 Windows 7 / 8.1 上跑（见下面「Windows 7 说明」）

---

## 一、最快上手：双击两个文件

### 方式 A：直接用（项目文件夹里）

**双击 `run.bat`** → 弹出「MiniAgent」桌面窗口。第一次打开会让你填 DeepSeek API Key（模型名、服务地址已按 DeepSeek 官方配置填好），填完点「保存并开始」就能聊天。

窗口从上到下就三块：顶栏是「模型」「思考」下拉，中间是聊天记录，底部输入框打字后按 **Enter 发送**、**Shift+Enter 换行**（截图等图片可以直接 **Ctrl+V** 粘贴，也可以用「＋ 添加附件」一次性选图片和文档）。输入框左下角的「权限」下拉用来选择敏感操作的确认规则，都是即选即生效，不用重启。

> 窗口没出来？双击 `run_debug.bat`，黑框会把错误留着不关；详细记录也在 `~/.miniagent/desktop.log`。

### 方式 B：装到电脑里（推荐给不想折腾的人）

**双击 `dist/MiniAgent-安装包.exe`** → 一路点「下一步」→ 装好。

- 装在 `C:\Users\你的用户名\AppData\Local\MiniAgent`，**不弹管理员权限窗口**
- 自动建好桌面快捷方式「MiniAgent」和开始菜单文件夹
- 不用先装 Python，安装包里已经自带
- 不想要了：开始菜单 → MiniAgent → Uninstall，或到「设置 → 应用」里卸载
- 你的设置存在 `~/.miniagent/config.json`，**卸载不会删掉它**

> 安装包只是文件，构建时只做了编译和完整性检查，没有真的装到任何电脑上。

### 第一次打开：配置 DeepSeek

设置向导只支持云端模型，已默认填好 DeepSeek 的配置：模型名 `deepseek-flash`、服务地址 `https://api.deepseek.com/v1`。你只需要去 `platform.deepseek.com` 申请一个 API Key 填进去，点「保存并开始」即可（可以先用「测试连接」确认能否连上）。

界面上有一排「不知道说什么？点一个试试」，六个卡片点一下就发送。或者直接用自己的话说，比如「读一下 README.md，用三句话讲清楚」。

---

## 二、常见问题

**没有 API Key 怎么办？**
去 DeepSeek 开放平台（`platform.deepseek.com`）申请一个，填进设置向导即可。桌面设置向导只提供 DeepSeek 云端模型；命令行 / 配置文件仍可自行配置 Ollama 或演示模式。

**报错看不懂？**
窗口会把技术报错翻译成人话，还会写清楚下一步，配一个「去设置」按钮。比如「API Key 不对 → 去设置检查 Key」。

**它会动我别的地方的文件吗？**
默认只能在**软件所在文件夹**里操作。写文件、执行命令、跑代码这三类操作，会先弹窗问你「允许 / 拒绝」，**90 秒不点就自动拒绝**，不点绝不会偷偷执行。重要文件仍然建议先备份。

**设置存在哪？安全吗？**
存在你自己的用户目录 `~/.miniagent/config.json`，**不会写进项目文件夹**，也不会被提交到 GitHub。API Key 输入框是星号，而且不会回显完整值。

**想换模型？**
窗口顶上「模型」下拉直接选，立刻生效；网页版和命令行也各有对应的切换入口。想加一条新模型，点「设置」里新增，或命令行用 `/addmodel`。已经存过 Key 的话，Key 留空就表示不修改，只改模型名不会丢 Key。

**四档模式是干嘛的？**
桌面窗口固定使用「标准」模式（顶栏的模式下拉已经去掉）。「极简」省步骤省算力，「编程」和「创作」给更多步骤和更专门的提示词，需要时仍可在命令行用 `/mode` 或配置文件切换。

**权限确认有哪几档？**
输入框左下角「权限」下拉，参考 Kimi Code 分三档：**每次询问**（默认，只读操作自动放行，写文件 / 执行命令 / 联网等每次确认）、**必要时询问**（普通操作自动放行，只有 `.env`、SSH 私钥等敏感文件和 `rm -rf`、`format` 等危险命令才确认）、**完全自动**（不再弹确认框；「先看计划再执行」的计划确认仍然保留）。选择会写进配置文件记住。

**模型思考和工具操作看得到吗？**
看得到：模型的思维链会以灰色「思考」块实时流式显示，点标题可以折叠/展开（单块最多显示 8000 字）；工具和命令调用显示成卡片（动作标题 + 命令/代码预览 + 成功✓/失败✗/耗时），点「查看输出」展开完整结果，新建的 Word/Excel 还会附「打开所在目录」。

**能调思考强度吗？**
顶栏「思考」下拉：低 / 高（默认）/ 最强 / 关闭，对应 DeepSeek 官方 `reasoning_effort` 取值 `low / high / max / none`（官网核对：思考模式默认开启、默认强度 high；不选则不发该参数用服务端默认）。选完记住。

**回复里的格式都能显示吗？**
标题、粗斜体、删除线、行内代码、链接（可点）、有序/无序/嵌套/任务列表、引用、分割线、脚注、表格（对齐+导出 Excel）、带语言名和配色高亮的代码块都在窗口里直接渲染。Mermaid 图和数学公式会显示成卡片，点「浏览器预览」用系统浏览器打开完整排版（资源已离线附带，断网可用）。

**能发图片给模型看吗？**
输入框上方「＋ 添加附件」会自动分辨类型：图片（png/jpg/gif/bmp/webp，单条最多 4 张、单张 ≤ 8MB）存进当前会话目录，历史重开也看得到缩略图，需要所用模型支持图片输入；文档会走 DeepSeek 解析（见下文）。旁边的「引用工作区文件」只把工作区里的文件路径放进输入框，由助手按需读取。

**想用网页版或命令行？**
`run_web.bat` 开浏览器界面，`run_cli.bat` 开命令行。两者都保留着，功能没变。

**Windows 7 能用这个安装包吗？能。**
用专门的 **`MiniAgent-Win7-32位安装包.exe`**（见下面「Windows 7 说明」），一个包通吃 Win7 / Win8.1 的 32 位和 64 位系统。旧的 `MiniAgent-安装包.exe` 才是 64 位 Win8+/Win10/Win11 专用。

### 怎么下载（给 B 站观众）

打开 <https://github.com/mxa-123/MiniAgent/releases> → 进最新一条 **v0.1.0-win7-x86** → 点 **Assets** 展开 → 下载 **`MiniAgent-Win7-32.exe`**。

**不要点绿色的「Code」→「Download ZIP」**。那是源码压缩包，里面没有 exe，也不会自动安装。

### 怎么安装

1. 双击下载好的 `MiniAgent-Win7-32.exe`
2. 一路 Next（不需要管理员权限，不弹 UAC）
3. 装完桌面出现 `MiniAgent` 图标，双击打开

### 怎么用

- 打开后按向导填 DeepSeek API Key（默认配置已填好）；之后可在顶栏切换已保存的模型
- 底部输入框打字回车，工具调用会翻译成人话显示
- 左栏可切换会话，开机自启在「设置 → 通用」中调整
- 命令行入口：开始菜单 → MiniAgent → `MiniAgent-CLI`，加 `-y` 可无人值守

> 若下载后浏览器/系统提示「Windows 保护了你的电脑」：这是未签名安装包，点「更多信息」→「仍要运行」。安装包已在本机 Win7 虚拟机实测通过。

---

## 三、Windows 7 说明（重要）

### 有专门的 32 位安装包

**`dist/MiniAgent-Win7-32位安装包.exe`** —— 一个包通吃 Win7 / Win8.1 的 32 位和 64 位系统。

| 项 | 值 |
|---|---|
| 大小 | 约 20 MB |
| PE 位数 | `0x014c`，真 32 位（32 位程序在 64 位系统上照样跑） |
| 内置运行时 | Python 3.7.9 win32 + tkinter 8.6，**目标机不需要装 Python** |
| 安装位置 | `C:\Users\你的用户名\AppData\Local\MiniAgent` |
| 权限 | HKCU，`RequestExecutionLevel user`，**不弹管理员窗口** |
| 桌面快捷方式 | `MiniAgent`（图形界面）+ 开始菜单里 `MiniAgent-CLI`（控制台） |
| 卸载 | 开始菜单 → MiniAgent → Uninstall |

> **为什么必须用 Python 3.7.9 而不是 3.8**：Python 3.8 在裸 Win7 SP1 上依赖 `KB2533623`（微软已下线该补丁），`import ssl` 必然失败；3.7 走老式 `LoadLibrary`，不需要这个补丁。`packaging/README_Win7打包.md` 记着这条铁律。

### 其他情况

| 情况 | 怎么做 |
|---|---|
| Win7 / Win8.1（任意位数） | 直接用 `dist/MiniAgent-Win7-32位安装包.exe` |
| Win10 / Win11 64 位 | 用 `dist/MiniAgent-Win7-32位安装包.exe` 也行；`dist/MiniAgent-安装包.exe` 是 64 位专用版 |
| 想跑源码 | 源码只用标准库，兼容 Python 3.7 / 3.8，双击 `run.bat` |

### Win7 上的四个功能入口

| 功能 | 怎么用 |
|---|---|
| **开机自启** | 在「设置 → 通用」中切换开机自启。写 `HKCU\...\CurrentVersion\Run`（Win7 上写启动文件夹脚本会被安全策略拦，注册表 Run 键是唯一可靠路径） |
| **无人值守执行** | `MiniAgent-CLI.bat -p "把 D:\notes 汇总成 md" -y`。`-y` 会自动批准工具调用，不再等人输入，适合挂计划任务 |
| **多项目与会话** | 左栏按文件夹项目分组管理对话：「项目」右侧「＋」添加项目文件夹，点项目名折叠/展开，悬停项目浮出「···」（新建会话/打开目录/复制路径/重命名/置顶/移除）和「＋」，悬停会话浮出「···」可重命名/删除；「≡」可切换平铺列表或全部展开/折叠 |
| **插件面板** | 左栏「插件」看已加载插件和工具，放 `.py` 进 `plugins/` 就能扩展，面板里可「启用 / 禁用」单个插件并热重载 |
| **执行轨迹** | 左栏「轨迹」看这次会话每一步的思考 / 计划 / 工具调用 / 观察 / 最终回答，可导出成文本 |
| **规划执行** | CLI 里 `/plan <目标>` 先拆步骤再逐条跑工具，`/plan-only <目标>` 只看拆解不执行（DSH 式规划-执行闭环） |
| **一键自检** | 开始菜单 → MiniAgent → **MiniAgent 自检**，7 项逐条打印 PASS/FAIL，结果写到 `~/.miniagent/selfcheck.txt` |

---

## 四、它能替你干什么

| 场景 | 你可以这样说 |
|---|---|
| 整理文件 | 「把当前文件夹里的图片按月份归类，先给我一份计划」 |
| 查资料 | 「帮我搜索一下 Python 3.7 和 3.8 的主要区别」 |
| 读文档 | 「读一下 README.md，三句话讲清楚」 |
| 批量改内容 | 「把这些文件里的旧称呼统一换成新的」 |
| 写代码 | 「写个脚本统计每种后缀各有多少文件，先把代码给我看」 |
| 记事 | 「记住：我偏好中文、简短直接的回答」 |

内置 12 个工具：读写文件、列目录、搜文件、搜内容、执行命令、跑 Python、抓网页、联网搜索、长期记忆、看时间。工具调用在窗口里显示成人话（比如「正在读取文件 README.md」），不会甩一堆看不懂的 JSON 给你。

配置 DeepSeek 时，网页搜索和抓网页优先走 DeepSeek 官方 Search / Fetch 接口（返回结构化结果和 Markdown 正文），官方接口不可用或失败时自动退回原来的网页抓取。官方接口按成功请求计费，约 0.005 元/次，失败、无结果、超时不计费。

通过「＋ 添加附件」选中的 PDF、Word、PPT、表格、文本和电子书，会经 DeepSeek Files API 解析后随对话发给模型（文档解析按页计费，纯文本/表格/电子书免费）。新会话第一句会自动生成简短标题；左下角显示 DeepSeek 账户余额，点击可手动刷新。

---

## 五、接下来做什么（迭代顺序）

已完成：修好所有 bat 的启动目录 Bug、加上桌面窗口、做出可双击的安装包，并把内核换成插件化架构——**模型从「一个配置」变成「一个目录」**，加了四档运行时模式。架构细节见下面第六节。

已完成（后续补记）：结构化步骤记录与执行轨迹、DSH 式 `/plan` 规划-执行闭环（Planner / Executor / Pipeline）。

下一轮（对新手有直接感知）：
- 长对话自动压缩，聊久了不卡、不爆内存
- 界面里直接点按钮触发 `/plan`（目前需切到 CLI）

更后面（决定上限）：本地 / 云端自动路由、按槽位贡献界面的正式插件包。完整分层与阶段见 [PLAN_DeepSeek重构.md](PLAN_DeepSeek重构.md)。

---

## 六、技术说明（进阶，新手可跳过）

### 插件化内核：这一轮改了什么

以前模型是配置里四个写死的标量，加能力就得改主循环。现在换成「内核 + 可插拔部件」：

| 部件 | 文件 | 作用 |
|---|---|---|
| 微内核 | `kernel.py` | 服务定位 `provide/get/require`、可拦截事件链 `on/emit`、可卸载副作用 `effect/inject`、槽位 `slot/contributions`、分段提示词 `section/compose_prompt`、插件 `load/unload/dispose` |
| 模型目录 | `models.py` | 多条模型 + 当前生效模型，切换时重建 LLM 后端 |
| 运行时模式 | `mode.py` | 四档模式，影响步数与提示词段 |
| 装配中心 | `runtime.py` | 把上面几样接起来，给三个界面提供统一入口 |

一次提问经过的路径：`agent.chat()` 先发 `agent.request` 事件，插件可以改写本轮用的 `llm`（**只改本轮，不动全局**）或短路；系统提示词由 `compose_prompt()` 把 `persona` 段和各模式段拼起来；模型由 `ModelRegistry.resolve()` 给出只读视图传给 `create_llm`。所有注册都返回 `Disposer`，卸载时逐项回滚，不留残留。

这样带来的实际好处：加一种模型来源、加一段行为约束、加一个界面区块，都不必再动 ReAct 主循环。

### 启动入口

```
run.bat         默认：pythonw.exe desktop.py（桌面窗口，无黑框）
run_debug.bat   带控制台启动桌面窗口，排错用
run_web.bat     浏览器界面（保留）
run_cli.bat     命令行界面（保留）
install_win7.bat  Win7 / 8.1 环境检查
build.bat       旧版 PyInstaller 打 CLI 的脚本
installer/build_installer.bat   一键生成安装包
```

每个 bat 都在调用 python 之前做了 `cd /d "%~dp0"`，从任何目录（包括 `C:\Windows\System32`）双击都能找到自己的文件。bat 内容保持纯 ASCII，避免 Win7 GBK 控制台中文乱码。`run.bat` 还会逐个检查 PATH 里的 Python，挑一个真的带 tkinter 的来开窗口。

### 安装包怎么来的

`installer/build_installer.py` 先用 PyInstaller 把 `desktop.py` 打成自带 Python 的 `MiniAgent.exe`（`--onefile --windowed --add-data` 带上 config / skills / plugins），再调 `C:\Program Files (x86)\NSIS\makensis.exe` 编译 `installer/MiniAgent.nsi`，成品放 `dist/`。

- 如果 PyInstaller 和本机 Python 不兼容，脚本会自动降级：改成安装源码 + 检测系统 Python + 快捷方式指向 `pythonw.exe desktop.py`，并明确提示「需已安装 Python 3.8+」
- NSIS 只写 HKCU 卸载信息、装到 `%LOCALAPPDATA%\MiniAgent`，不写 HKLM、不弹 UAC
- 构建中间物（build/、*.spec、__pycache__）用完清理；**不会执行生成的安装程序**

### 桌面窗口的设计

`desktop.py` 只用 tkinter 标准库：对话在后台线程跑，事件经队列交给主线程用 `after` 刷新；危险操作确认用 `threading.Event` 把请求交给主线程弹窗，默认拒绝、90 秒超时拒绝；`pythonw.exe` 没有控制台，所以异常一律写 `~/.miniagent/desktop.log` 并弹窗。

桌面版一律逐条确认危险操作，即使配置里写过 `auto_confirm=true` 也不静默放行。

打包成 exe 后 `__file__` 会指向临时解压目录，所以启动时按 `sys.executable` 把工作目录切回 exe 所在目录，扩展目录也指向安装文件夹，否则 config / skills / plugins 会找不到。

设置只走 `apply_setup()` 写用户目录，保存后按 WebUI 的同样做法同步进模型目录并重建模型后端。模型下拉直接走 `Runtime` 的统一入口；思考等级和权限模式写回 `~/.miniagent/config.json`。

### 为什么源码能跑在 Win7

| 约束 | 做法 |
|---|---|
| Python 3.9+ 安装器拒绝在 Win7 安装 | 全代码兼容 3.8；Win7 便携包用 Python 3.7.9 |
| 中文用户名 + GBK 控制台 | 所有 I/O 显式 UTF-8；CLI / bat 不输出 ANSI 颜色与 emoji |
| 老机器装包困难 / 无外网 | 零必需依赖，只用标准库；`requests` 可选 |

Win7 打包链在 `packaging/`：`prepare_win7.py`、`check_win7_compat.py` 等。

### 目录结构

```
desktop.py              桌面窗口（默认入口，含模型 / 思考下拉、权限模式）
run.py / miniagent/cli.py        命令行入口
miniagent/webui.py      浏览器界面（含模型 / 模式接口）
miniagent/kernel.py     插件化微内核：服务定位 / 事件链 / 槽位 / 分段提示词
miniagent/models.py     模型目录 + 多模型切换（兼容旧单模型配置）
miniagent/mode.py       四档运行时模式
miniagent/onboarding.py 设置向导 / 人话层 / 连接自检
miniagent/agent.py      ReAct 主循环
miniagent/llm.py        OpenAI 兼容 / Ollama 原生 / Mock 三种后端
miniagent/tools.py / builtin.py  工具注册表 + 12 个内置工具
miniagent/config.py / runtime.py 配置与运行时装配
miniagent/db.py         SQLite：会话 / 消息 / 执行轨迹三张表
miniagent/autostart.py   开机自启（HKCU Run 键，Win7 唯一可靠路径）
config/config.example.json
plugins/  skills/       丢文件进去就多出工具 / 能力
installer/              NSIS 脚本 + 构建脚本 + 源码模式启动器
dist/                   最终安装包（Win8+64 位版 + Win7/32 位版）
```

### 模型后端与模型目录

`provider` 三选一：`openai_compat`（DeepSeek / OpenAI / 智谱 / 通义 / vLLM / Ollama 的 OpenAI 端点）、`ollama`（本机原生接口，无需 Key）、`mock`（离线演示）。

> 模型不支持 function calling 时，`fallback_text_protocol` 会自动降级成「输出 JSON 代码块」的文本协议，照样能调工具。

新配置用 `models: [ ... ]` 存多条模型、`active_model` 指定当前用哪条：

| 字段 | 说明 |
|---|---|
| `id` | 唯一标识，只允许字母数字 / 点 / 短横 / 下划线 |
| `label` | 界面上显示的名字 |
| `provider` / `model` / `api_base` / `api_key` | 一条模型自己的连接信息 |
| `enabled` | 是否参与切换 |

**兼容旧配置**：没有 `models` 时，注册表会把顶层那四个标量自动包装成一条 `id="default"` 的模型，行为跟以前完全一样。切换模型时顶层四个标量会同步刷新，所以 `--model`、环境变量、老代码路径都不用改。目录对外只输出 `has_key`，**不回显 API Key 明文**。写盘位置跟着 `Runtime.home` 走，测试与自定义 `--home` 不会碰到用户真实配置。

`mode.py` 的四档模式作用于 `max_steps` 和系统提示词分段：`minimal`(6 步) / `standard`(24 步) / `code`(32 步) / `creator`(40 步)。模式段落通过内核的 `section()` 注入，卸载时一并移除。

### 命令行参数与斜杠命令

```bat
python run.py --init                      :: 生成默认配置
python run.py -p "列出当前目录的 py 文件"  :: 单次提问
python run.py --web                       :: 网页界面
python run.py --list-tools                :: 打印工具清单
```

常用参数：`--model` `--provider` `--api-base` `--api-key` `-w 工作目录` `--session` `--no-stream` `-y`。

`-y`（无人值守）会**自动批准所有工具调用**，不再等人工输入，配合 `-p` 就是一条命令跑完一个任务，适合挂 Windows 计划任务。

斜杠命令：`/help /status /tools /skills /plugins /mcp /model /config /new /save /sessions /load /reload /confirm /exit`。

本轮新增：`/models`（列出模型目录，★ 标记当前）、`/use <id>`（切换）、`/addmodel <id> <来源> <模型名> [地址]`（新增）、`/mode [名称]`（查看或切换四档模式）、`/kernel`（查看内核里的服务 / 提示词段 / 槽位）、`/plan <目标>`（拆解步骤并逐条执行）、`/plan-only <目标>`（只拆解不执行）。网页版对应接口是 `/api/models`、`/api/modes`、`/api/kernel`。

### 数据存在哪

| 内容 | 位置 |
|---|---|
| 会话与消息 | `~/.miniagent/miniagent.db`（SQLite，三张表：`sessions` / `messages` / `trajectory`） |
| 执行轨迹 | 同上库的 `trajectory` 表，逐条记 `thought` / `plan` / `action` / `observation` / `final` |
| 配置 | `~/.miniagent/config.json` |
| 日志 | `~/.miniagent/desktop.log` |

数据库路径刻意避开中文用户名目录，Win7 上不会出现编码问题。

### 自测

```bat
python -m py_compile desktop.py installer\build_installer.py
python tests/smoke_test.py        :: 18 项，不联网，Mock 后端跑通全链路
python tests/py38_compat.py       :: Python 3.8 语法/API 兼容检查
python tests/check_webui.py       :: 网页、状态接口、设置接口、SSE 对话流
python tests/test_onboarding.py   :: 新手引导层
python tests/test_kernel.py       :: 微内核 / 模型目录 / 四档模式
python tests/vm_test_kernel.py    :: Win7 虚拟机内的内核逻辑自检（写软盘回传结果）
installer\build_installer.bat     :: 编译安装包并列出 dist 内容
```

### 已知限制

- `dist/MiniAgent-安装包.exe` 是 **64 位 Win8+/Win10/Win11 专用**；Win7 和 32 位系统请用 `dist/MiniAgent-Win7-32位安装包.exe`。
- 长期记忆是关键词检索的 Markdown，没有向量数据库。
- 上下文超限只做「保留最近 N 条」的朴素裁剪，还没做自动摘要（下一轮）。
- 插件面板只做「加载 / 卸载 / 列工具」，插件热替换（运行中替换实现）还没做。
- Win7 上 Node 类 MCP 服务器需 Node ≤ 16。
- 插件化内核提供机制（服务 / 事件 / 槽位 / 分段提示词），**还没有做成可分发的插件包格式**；自动路由（本地 / 云端择优）也还没做。
- `/plan` 目前只在 CLI 可用；界面里没有触发按钮。

---

## 七、设计灵感与版权说明

本项目在架构上参考了开源项目 **DeepSeek Harness** 公开的设计思想：插件化内核、服务定位、事件拦截、把模型当作可插拔目录、分段系统提示词、多档运行时模式。

需要明确几点：

- **只借鉴架构思想**。`kernel.py` / `models.py` / `mode.py` 及所有接线代码均为从零独立编写，仅用 Python 标准库；未使用、未复制、未翻译任何第三方项目的源码、注释、常量、配置键名、UI 文案、图标与素材。
- **不冒用名称**。MiniAgent（灵枢）与 DeepSeek / DeepSeek Harness 没有官方关联，也不是其分支或衍生版本；文档提到对方仅用于如实说明设计灵感来源。
- **参考资料不入库**。本机上仅用于阅读理解的其他项目源码，没有被复制进本仓库，也不会被打进安装包。
- **第三方组件**：运行时可选依赖 Ollama 及各类 OpenAI 兼容接口服务，打包用到 PyInstaller / NSIS；它们各自遵循自己的许可证，本项目不重新分发它们的源码。
- **本项目自身许可**：见 [`packaging/LICENSE.txt`](packaging/LICENSE.txt)（自由用于学习、研究与个人用途，复制 / 修改 / 分发需保留该声明）。参考项目的许可证以其自身仓库声明为准，本项目不作断言。

> 若相关权利方认为本项目的表述或实现有不妥，欢迎提 issue，我们会及时调整。
