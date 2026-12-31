---
name: updateConfig
description: 查看或修改 MiniAgent 自身配置（模型供应商、API Key、模型列表、当前使用的模型、思考强度、温度、界面深浅主题、系统提示词）时使用。用户问「现在用的什么模型/配置存在哪里/帮我切换或添加模型供应商/改一下温度或主题」或需要调整模型配置时触发。
---

# 配置 MiniAgent（updateConfig）

帮助用户查看、解释和安全地修改 MiniAgent 的配置。**修改一律通过内置工具 `update_config` 完成**，不要绕过它去直接编辑配置文件。

## 1. 配置存在哪里、怎么组织的

- 配置文件在**用户目录**下的 `~/.miniagent/config.json`（即 `%USERPROFILE%\.miniagent\config.json`，Windows 下通常是 `C:\Users\<用户名>\.miniagent\config.json`），格式为 JSON。不在项目目录里。
- 多供应商相关字段结构（供你理解和向用户解释）：
  - `providers`：供应商数组，每项含 `id`、`name`、`type`（`openai` 表示 OpenAI 兼容格式、`anthropic` 表示 Anthropic Messages 格式）、`api_base`（接口地址）、`api_key`（密钥）、`enabled`。
  - `models`：模型数组，每项含 `id`（目录内唯一标识）、`model`（调用接口用的模型名）、`label`（显示名）、`provider_id`（指向所属供应商的 `id`）、`enabled`。挂在供应商下的模型会自动继承该供应商的 `api_base` 和 `api_key`，不需要重复保存 Key。
  - `active_model`：当前生效模型的 `id`。
  - 顶层 `provider` / `model` / `api_base` / `api_key`：当前生效模型同步出来的标量镜像（供旧代码和命令行使用，不要手动单独改它们，改模型目录和 `active_model` 时系统会自动同步）。
- `permission_mode`（每次询问 `ask` / 必要时询问 `auto` / 完全自动 `never`）**不允许模型通过工具修改**，请告诉用户在「设置 → 通用」里自己切换。

## 2. 只读查看 / 解释配置

当用户问「现在是什么配置」「有哪些供应商」「我的 Key 配置了吗」时：
1. 调用 `update_config`，传 `action="get"`（不会弹出修改确认，也不会改任何文件）。
2. 用大白话分组告诉用户：当前使用的模型（名称和所属供应商）、已配置的供应商列表（地址、格式、Key 是否已设置）、思考强度、主题等。
3. 返回值里 `has_key` 表示是否已保存密钥，工具永远不会返回完整 API Key；**不要编造或索要已保存 Key 的明文**。用户要新增/更换 Key 时，请他在设置 → 模型服务中填写，禁止通过对话收集密钥。

## 3. 修改配置的流程

1. **弄清意图**：不确定用户要改哪一项、改成什么值时，先用 `ask_user_question`（选项清晰时）或简短文字问清楚。修改服务地址涉及旧密钥时，请用户在设置页重新填写。
2. **调用 `update_config` 执行修改**（`action` 默认 `apply`）：
   - 添加新供应商：`provider={"name":"名称","type":"openai 或 anthropic","api_base":"https://..."}`。返回值或只读查询可看到新供应商的 `id`。
   - 在供应商下加模型并立即切换过去：`model={"provider_id":"供应商id","model":"模型ID","label":"可选显示名"}`，同时传 `activate_new_model=true`。
   - 切换到已有模型：`active_model="模型id"`。
   - 改思考强度时，用 get 返回的 `active_model_id` 定位当前模型，`reasoning_effort` 从 `available_efforts` 原样选取。切换时按目标模型校验，`max` 与 `xhigh` 不互换，空字符串恢复默认。
   - 改主题或参数可传 `ui_theme_mode="dark|light"`、`temperature=0.3`、`max_tokens=4096`、`system_prompt="..."`（可多项一起传）。
   - 工具执行时若权限模式要求确认，会先向用户展示本次修改内容。工具内部已完成：**参数预检 → 把旧 `config.json` 复制到 `~/.miniagent/backups/config-时间戳.bak` → 校验写入 → 重建模型后端热生效**，无需重启程序；若中途失败会自动回滚原配置。
3. **向用户汇报结果**：简明说明改了什么、当前生效的模型是哪个；不用让用户手动去改文件或重启。

## 禁忌（Do NOT）

- 禁止用 `write_file`、`python_eval`、`run_command` 等工具直接改写 `config.json`（它不在工作目录内，直接写会绕过备份、校验和模型热重载，容易把用户配置改坏）。
- 禁止编造 API Key、模型名或 `provider_id`；不确定模型 id 时先调 `action="get"` 查一下现有 `models` 列表。
- 工具返回错误说明时，先根据错误原因修正参数再重试；若因权限被拒绝，尊重用户决定不要反复尝试。
