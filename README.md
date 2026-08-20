# QQ 机器人服务端(QQBotX)

基于 **qq-botpy 1.2.1** 的 QQ 开放平台机器人服务端，通过通用 WebSocket 长连接接入，支持群聊 @、单聊（C2C）与频道消息。

> **当前版本处于破坏性迭代中，请勿在生产环境使用。**

## 快速开始

```bash
cd QQBotX
pip install -r requirements.txt        # qq-botpy>=1.2.1,<2 + PyYAML
python main.py                         # 或双击 start.bat（Windows）
```

首次使用需在 QQ 开放平台（https://q.qq.com）创建机器人，将 appid/secret 填入 `config.yaml`，并按需在平台申请事件权限（见下文「事件与权限」）。

## 目录结构

```
QQBotX/
├── config.example.yaml   # 配置模板
├── requirements.txt      # 依赖
├── main.py               # 入口：读配置 → 构建 Intents → 启动
├── bot.py                # BotClient(Client) 子类，注册 on_xxx 事件
├── events.py             # 消息事件入口路由（异常兜底）
├── handlers/             # 场景处理
│   ├── group.py          # 群聊 @
│   ├── c2c.py            # 单聊
│   ├── channel.py        # 频道（按需启用）
│   └── lifecycle.py      # 生命周期事件（进群/退群/加好友/删好友等）
├── commands/             # ★ 指令系统（插件化，新增文件即注册）
│   ├── __init__.py       # 统一文本路由 + 自动加载
│   ├── conversation.py   # 多轮会话生命周期与严格会话键
│   ├── permissions.py    # 指令白名单解析与匹配
│   ├── plugin_runtime.py # 插件上下文校验与安全日志入口
│   └── basic.py          # help
├── utils/
│   ├── reply.py          # 被动回复封装（文本/MD/富媒体/引用/键盘）
│   ├── messaging.py      # ★ 发送核心（目标+内容，主动消息/频控/错误映射）
│   ├── api_server.py     # ★ 外部调用 HTTP 服务（/api/v1，见 docs/外部调用.md）
│   ├── plugin_scheduler.py # ★ 插件定时任务调度与脚本执行
│   ├── media.py          # 媒体上传（URL/字节/分片 → 富媒体，见下）
│   ├── keyboard.py       # 键盘构造（接口暂不可用，代码保留）
│   ├── ratelimit.py      # 进程内滑动窗口频控
│   └── alert.py          # ★ 统一告警渠道（SMTP 邮件 / 企业微信 webhook）
├── botpy/                # ★ vendored SDK（从 pip 1.2.1 复制并本地修复，勿动 pip 版）
└── test/                 # 测试脚本
└── start.bat             # Windows 一键启动
```

## 外部调用接口（HTTP API）

服务端运行时暴露 HTTP 接口，**其他脚本 / 程序可调用发送消息到指定群 / 用户**（主动消息）：

```
POST /api/v1/messages         # 通用入口（chat_type 路由）
POST /api/v1/groups/{group_openid}/messages
POST /api/v1/c2c/{user_openid}/messages
GET  /api/v1/health
```

示例（curl）：

```bash
curl -X POST http://127.0.0.1:8500/api/v1/messages \
  -H "Content-Type: application/json" \
  -d '{"chat_type":"c2c","user_openid":"4E2F71A3CBC1B5D9066ED7C476C4754D","msg":"你好"}'
```

- 配置：`config.yaml` 的 `server.api`（enabled/host/port/token）
- 默认只监听 `127.0.0.1`；跨机器调用改 `host: 0.0.0.0` 并配置 `token`（`Authorization: Bearer <token>`）
- 完整参数、错误码、频控规则与调用示例见 **`docs/外部调用.md`**

## 插件定时任务

目录型插件可以在入口模块声明 `SCHEDULES`，由宿主统一按 Cron 时间执行插件目录内的 Python 脚本。定时任务默认关闭，需要在 `config.yaml` 中开启 `scheduler.enabled`。

定时任务约束：

- 只有 `commands/<plugin>/__init__.py` 目录插件可以声明任务；
- `script` 必须是插件目录内的 `.py` 相对路径；
- `trigger` 当前固定为 `cron`，`expression` 使用五段式 Cron；
- 每个任务默认不允许并发执行，超时后会终止子进程；
- 脚本使用当前 Python 解释器运行，不经过 Shell；
- 脚本不能直接访问内存中的 `BotClient`，需要发消息时调用现有 HTTP API；
- 任务由宿主在 Bot 进程启动和退出时统一管理，插件不要自行创建 Scheduler 或后台任务。

完整字段、路径校验和失败策略见 [`docs/插件开发指南.md`](docs/插件开发指南.md) 的「插件定时任务」章节。

## 指令系统

指令前缀在 `config.yaml` 的 `behavior.command_prefix` 配置（默认 `/`）。

### 内置指令

| 指令 | 功能 | 参数 |
|---|---|---|
| `/help` | 列出所有可用指令 | 无 |

### 新增一个指令（插件化）

完整的加载契约、权限、多轮会话、安全日志、测试要求和 AI 工作模板见 [`docs/插件开发指南.md`](docs/插件开发指南.md)。下面只保留最小示例。

在 `commands/` 下新建任意 `.py` 文件（或加进已有文件），用 `@command` 装饰器注册即可，无需改动其他代码：

```python
# commands/mylove.py
from commands import command
from utils.reply import reply_text

PLUGIN_NAME = "hello"
REQUIRED_CONTEXT = frozenset({"client", "message", "args"})

@command("hello", "问候演示", allow=["global"])
async def hello(client, message, args):
    await reply_text(message, f"你好，{args or '朋友'}！")
```

重启 bot 后即生效（`/help` 会自动列出新指令）。说明：

- **handler 签名**：`async def (client, message, args) -> None`
  - `client`：BotClient 实例，可通过 `client.config` 读取配置
  - `message`：当前指令路由支持的 `GroupMessage` 或 `C2CMessage`
  - `args`：指令后剩余文本（`/echo 你好` 中为 `你好`；无参数为空字符串）
- **消息对象常用字段**：`message.content`（内容）、`message.id`、`message.author`（openid）、`message.ref_index`（引用索引，见下）
- 指令名冲突时后注册者覆盖先注册者；`/help` 按名称排序显示

### 多轮会话与统一路由

所有 C2C 和群聊文本都先进入 `route_message(client, message, prefix) -> RouteResult`。路由顺序固定为：精确取消指令、活动会话、孤立前缀、已注册命令、未知命令、未处理普通文本。`/取消` 仅完全一致时取消当前会话；其他 `/...` 在活动会话中仍作为回答消费。

插件通过全局 `conversations` 使用 `ConversationManager.prompt()` 或 `wait()`；结果为 `ConversationResult`，状态是 `REPLIED`、`CANCELLED` 或 `TIMED_OUT`。每轮成功结果都携带最新消息对象，调用方必须更新回复上下文：

```python
from commands import ConversationStatus, conversations

result = await conversations.prompt(message, "请选择选项", timeout=120)
if result.status is ConversationStatus.REPLIED:
    message = result.message
    answer = result.text
elif result.status is ConversationStatus.CANCELLED:
    return
elif result.status is ConversationStatus.TIMED_OUT:
    await reply_text(message, "操作已超时")
```

会话键严格为 C2C 的 `user_openid`，或群聊的 `group_openid + member_openid`。频道消息尚未接入命令和多轮会话；缺少身份字段或消息类型不支持时会明确失败。

### 插件契约与日志

插件可导出 `PLUGIN_NAME` 和 `REQUIRED_CONTEXT`。加载器会在启动时读取声明，并报告当前上游不能提供的字段。当前可声明的稳定上下文为 `client`、`message`、`args`、`prefix` 和 `user_id`。`prefix` 只传给插件的 `on_startup(prefix)` 初始化钩子，不再传给 handler；handler 统一使用 `handler(client, message, args)`。需要 `user_id` 时，插件应从 C2C 的 `message.author.user_openid` 或群聊的 `message.author.member_openid` 严格推导。

插件控制台输出统一调用 `commands.plugin_runtime.plugin_console()`。输出至少包含插件名和日志级别；入口只接受预定义安全事件码以及标识符/计数类结构化字段白名单，其他事件会归一为 `custom_event`，任意字符串值不会写入。正文、openid、user_id、Cookie、密码、token 和完整响应默认不会输出。仅在受控诊断环境可将 `logging.detailed_diagnostics` 设为 `true` 记录指令异常 traceback。

### 指令白名单（按 openid 限定）

`@command` 支持 `allow` 参数（白名单，默认不写 = 所有 openid 可用）。格式：

- `user:<openid>`：仅匹配该用户的 C2C 单聊，不匹配群聊成员
- `group:<openid>`：仅该群聊的任何成员
- `global`（或 `*`）：所有 openid（显式写法）
- 别名 `u:` / `g:` 与 `user:` / `group:` 等价

```python
@command("admin", "管理指令", allow=["user:ABCD1234", "group:EFGH5678"])
async def admin(client, message, args):
    ...

@command("open", "开放指令", allow=["global"])   # 显式全局
```

匹配规则：群消息只按 `group:<群>` 判定（该群任何成员均可触发），单聊只按 `user:<本人>` 判定。不在白名单的用户触发受限指令会被静默忽略（不回复、不计入未知指令、`/help` 中也不可见）；白名单拦截只记录命令名，不重复记录作用域。非法 scope 在注册时直接抛错；`allow=[]` 表示无人可用（注册时告警）。`route_message()` 会记录 C2C 的 `user_openid`，或群聊的 `group_openid@member_openid`，但仍不记录消息正文或认证凭据。

### 回复工具（utils/reply.py）

| 函数 | 说明 |
|---|---|
| `reply_text(message, text)` | 纯文本回复（msg_type=0，被动） |
| `reply_markdown(message, md)` | Markdown 回复（msg_type=2，自定义模板） |
| `reply_media(message, file_info)` | 富媒体回复（msg_type=7） |
| `reply_reference(message, text)` | 引用回复（自动使用 REFIDX 索引） |
| `reply_with_keyboard(message, text, keyboard)` | 文本 + 键盘按钮（接口暂不可用） |
| `messaging.send_text(client, chat_type, openid, text)` | 主动消息（目标+内容，带频控保护，见下） |
| `messaging.send_message(client, chat_type, openid, ...)` | 通用发送（markdown/媒体/msg_id/event_id） |

文本、Markdown 和引用回复兼容群聊、单聊与频道，群聊和单聊会带 `msg_type`，频道不带。富媒体和键盘回复只支持群聊与单聊；键盘接口目前由平台返回“该接口尚不支持”。

### 媒体上传（utils/media.py）

富媒体需先上传获取 `file_info` 再发送（有效期 ttl，过期需重传），支持图片/视频/语音/文件四种类型。上传与发送的协议细节见 `docs/参考_富媒体.md`：

```python
from utils.media import send_media_by_url, send_media_by_data, send_media_file

await send_media_by_url(message, "https://example.com/pic.png")       # 远程 URL（平台下载转存）
await send_media_by_data(message, image_bytes, file_name="pic.png")   # 本地数据（小图 multipart 直传）
await send_media_file(message, "/path/video.mp4")                     # 本地文件（大文件自动分片上传）
```

- `file_type`：1 图片、2 视频、3 语音、4 文件；缺省按 `file_name` 扩展名（其次文件头）自动推断，URL 推断失败按图片
- 本地上传自动选路：≤20MB 图片走 multipart 直传；其余（视频/语音/大文件）走 `upload_prepare → 分片 PUT → part_finish → 合并` 的分片上传（按服务端下发并发数）
- 超过软限制（图片/语音 20MB、视频 30MB）自动降级为文件类型上传，超过硬限制 200MB 报错
- 单聊与群聊上传接口隔离，上传的文件不能跨场景使用；主动消息发送可在 `messaging.send_message` 传 `media_url` / `media_data`（HTTP 接口见 `docs/外部调用.md`）

### 引用回复的正确姿势

引用回复必须用 **REFIDX 索引**（`REFIDX_xxxx`），**不是**普通消息 ID。该索引在消息事件的 `message_scene.ext[].msg_idx` 里，原版 SDK 解析时会丢弃该字段，本项目 vendored SDK 已修复（见下）。

## 生命周期事件（handlers/lifecycle.py）

进群 / 退群 / 加好友 / 删好友 / 主动消息开关，均属 `public_messages` intent，无需额外权限：

| 事件 | 处理函数 | 触发场景 |
|---|---|---|
| 进群 | `on_group_add_robot` | 机器人被拉入群 |
| 退群 | `on_group_del_robot` | 机器人被移出/退群 |
| 群主动消息开关 | `on_group_msg_receive` / `on_group_msg_reject` | 群主在资料卡开关 |
| 加好友 | `on_friend_add` | 用户添加机器人 |
| 删好友 | `on_friend_del` | 用户删除机器人 |
| 单聊主动消息开关 | `on_c2c_msg_receive` / `on_c2c_msg_reject` | 用户在资料卡开关 |

当前处理为**日志记录**（记录 openid 供追踪），不自动发欢迎语，避免占用主动消息频次。事件对象：`GroupManageEvent`（`group_openid` / `op_member_openid`）、`C2CManageEvent`（`openid`）。

## 运维与告警

### 主动消息频控保护（utils/messaging.py + ratelimit.py）

官方频控（`QQ机器人.md`）：单聊 5qps/30qpm、群聊未认证 30qpm、单关系 20qpm、每条关系/群每日 1000 条。

`messaging.send_message()`（不带 msg_id/event_id 时）发送前做进程内三重检查：单关系 20/min、全局 30/min、每日 1000 条，超限抛 `SendError`（code 4291）。**被动回复（reply_text 等）不受影响**（平台自带 5 分钟/5 次限制）。频控为进程内计数，重启即清零。

### 统一告警渠道（utils/alert.py）

事件处理异常（`on_error`）与频控触发时通知，支持多渠道，配置于 `config.yaml` 的 `channels`：

```yaml
channels:
  smtp:                     # SMTP 邮件
    enabled: false
    host: "smtp.example.com"
    port: 465
    ssl: true
    user: ""
    password: ""
    from: ""
    to: ""
  wecom:                    # 企业微信机器人 webhook
    enabled: false
    webhook_url: "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx"
```

- 渠道类：`SmtpChannel` / `WechatWorkBot`，实现 `Channel` 基类（`is_enabled` / `send`）并注册进 `_CHANNELS` 即可新增渠道（如钉钉/飞书）
- `alert.notify(subject, detail, config, image)` 遍历所有已启用渠道各发一次；失败只记日志不抛异常
- 全部渠道禁用时仅写【告警】日志

## vendored SDK（server/botpy/）

从 pip 的 `qq-botpy 1.2.1` 复制，本地修改：

- **message.py**：`BaseMessage` 增加 `message_scene` 解析与 `ref_index` 属性（提取 `msg_idx=REFIDX_xxx`）
- **types/gateway.py**：`MessagePayload` 补充 `message_scene` 类型声明
- **http.py**：`_handle_response` 异常消息携带业务 code（`[11255] 描述`），原 SDK 丢失 code 导致上游错误无法按开放平台错误码区分（外部调用接口依赖）
- **api.py**：`post_c2c_file` / `post_group_file` 增加 `file_name`、`upload_id` 参数；补充单聊/群聊的 `upload_prepare` 与 `upload_part_finish` 分片上传接口（富媒体大文件上传依赖）

从 `server/` 目录运行时 `import botpy` 优先命中该副本；pip 包保持原样。**升级 qq-botpy 后需重新复制并重打补丁**（差异见上）。注意项目根的 `botpy/` 是另一份（旧版，勿混用）。

## 事件与权限（Intents）

`config.yaml` 的 `intents` 开关对应 WS 订阅位，**除 `guilds` / `public_guild_messages` / `guild_members` 外均需在开放平台申请权限**，无权限的 intents 会在 identify 时被网关拒绝（4014 断连）。当前仅启用：

| intents | 位 | 事件 |
|---|---|---|
| `public_messages` | 1<<25 | 群@、单聊、加好友、进群、主动消息开关等 |

## 连接与守护

- SDK 内置断线重连（resume / re-identify）与心跳
- 进程守护：Windows 用 `start.bat` 或 NSSM 注册服务；Linux 用 systemd/supervisor
- 被动回复有效期：群 5 分钟/5 次，单聊 60 分钟/4 次；主动消息受平台频控 + 本地频控保护

## 已知问题

- **内联键盘接口暂不可用**：按官方文档 `keyboard.content.rows` 结构发送，接口返回「该接口尚不支持」。代码保留在 `utils/keyboard.py` / `reply_with_keyboard`（供后续启用）。注意 SDK 1.2.1 的 `Keyboard` 类型标注为顶层 `rows`，与官方文档不符，以官方文档为准。

## 排障

- 日志双路输出：控制台 + `logs/bot.log`（`config.yaml` 的 `logging.save_path`）
- 启动失败先检查 `config.yaml` 的 appid/secret 是否填写、格式是否正确
- 4014 断连 = intents 无权限；鉴权失败 = 密钥错误
- 想看原始 WS 事件：`python main.py -d`（botpy DEBUG 模式）
- 修改 `commands/` 或 `handlers/` 后需重启 bot 生效（无热重载）
- 告警渠道测试：临时在某 handler 抛异常或填错配置，观察【告警】日志与渠道是否收到通知
