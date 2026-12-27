# Creator Agent Bridge · 品牌达人合作助手

> **「这批邀请都发出去了吗？」**
> P01 的 4 条回执里，1 条还在排队，1 条缺邮箱，1 条地址重复，1 条等待服务端重试。当前能证明发出的有 **0 条**。整批再发一次，反而可能重复联系达人。

[看核对单](report.md) · [看错误日志](errors.log) · [读工具契约与产品取舍](../answer.md) · [查看模拟数据](fixtures/fixtures.json)

这个 Python 命令行工具给品牌运营生成候选名单、邀请计划和议价草稿，另行核对已有邀请回执。所有数据均为合成数据。默认离线运行，不需要模型、账号、网络或密钥，不能发邮件、修改报价或扣费。

## 快速复跑

需要 **Python 3.10+**，只用标准库。以下命令从仓库根目录执行。已经在 `agent_bridge/` 内时，去掉脚本路径前缀并把测试的 `-s agent_bridge` 改为 `-s .`。

```sh
python -B -m unittest discover -s agent_bridge -p "test_*.py" -v
python -B agent_bridge/agent_bridge.py
```

在 Windows、Python 3.13.5 上实跑，38 项测试通过。第二条命令输出如下。

```text
report.md: 23 rows | errors.log: 5 entries
```

其中 18 行是业务核对结果，另 5 行是刻意注入的错误。程序在仓库根目录和本目录各写一份 UTF-8 报告与日志。命令可从不同工作目录运行，默认样例相对脚本定位。

| 看哪组数据 | 本次实测 | 运营应如何处理 |
|---|---|---|
| 候选 | 8 人中 5 人满足门槛。C02、C03 并列，C02 在前。C06 均播最高但没有联系资格 | 从候选中选择项目对象，仍需查目录 |
| P02 计划 | 6 行里 1 行待确认、1 行缺邮箱、4 行重复。第 3 行地址重复、第 4 行达人重复，证据都指向第 1 行 | 只核对第 1 行。P03 的另一条计划因项目过期跳过 |
| T01、T02 | T01 已对齐。T02 需要 D02、D03，只收到 D02 | 前者需人工确认，后者补齐 D03 后再出草稿 |
| P01 回执 | 4 行分别为排队、跳过、重复和失败 | C04 的 `drain_budget_exceeded` 交服务端下轮重试，不重建邀请 |
| 故障演练 | 429、401、403、非法 JSON 和缺字段各 1 条 | 按行号定位，日志只保留工具、错误码和处置建议 |

## 单独调用一个工具

以下示例使用 PowerShell。通过标准输入传 JSON，保留字段名的引号。单次调用输出第 2 题规定的五个字段，不改写报告。也可将 `--params -` 换成 `--params '<JSON>'` 直接传值。

```powershell
Write-Output '{"mode":"keyword","aiQuery":"apricot"}' | python -B -X utf8 agent_bridge/agent_bridge.py --tool screen_creators --params -
Write-Output '{"projectId":"P02","creatorIds":["C01","C02","C03"]}' | python -B -X utf8 agent_bridge/agent_bridge.py --tool plan_invite_batch --params -
Write-Output '{"threadId":"T01","negotiationItems":[{"deliverableId":"D01","amount":25000}]}' | python -B -X utf8 agent_bridge/agent_bridge.py --tool draft_negotiation --params -
```

第一条命令的输出如下。证据中的编号可回查输入记录。

```json
{
  "category": "可推进",
  "confidence": 1,
  "blockers": [],
  "recommended_next_action": "运营复核内容匹配度，再选入计划。",
  "evidence": [
    "候选 #1 C01 · hasContact=true · 均播 31,000 · 粉丝 85,000",
    "候选 #2 C03 · hasContact=true · 均播 24,000 · 粉丝 120,000"
  ]
}
```

## 数据从哪里来

`fixtures/fixtures.json` 同时存放请求样例和模拟服务端快照。`authorizedProjectIds` 模拟当前品牌可读的项目，计划、线程和回执都按项目检查。工具只接收 [三份输入 Schema](../answer.md) 允许的字段，不能传授权范围、身份、邮箱或写入开关。真实接入时须由服务端从会话确定权限，本地文件只用于演示规则。

1. **筛选**　`creators` 和 `criteria`。默认 TikTok、Global、all、pro。Global 和 all 不限制地区与语言，只有布尔值 `true` 通过联系资格检查。关键词忽略大小写匹配名称子串，数值边界含端点。依次按均播、粉丝数降序，同分保留输入顺序。
2. **预览**　只传项目编号和达人编号列表，超过 1000 行整批拒绝。先看项目有效性、同批 ID 和原邀请记录，再复核联系资格，从服务端目录取地址。去首尾空白、转小写并做基本 ASCII 格式校验。约定前 200 个不同有效地址可进入确认，超出部分标 `email_limit_exceeded`，不自动拆批。重复行只引用首行编号，不展示地址。
3. **议价**　`threads` 提供币种与交付物。草稿逐项核对长度、编号及顺序，金额用币种最小单位。不会接受、拒绝、提交或创建订单。
4. **核对**　回执 `inviteResults` 与项目历史 `history` 按项目、达人交叉检查。已排队、发过或待系统重试时不再建议新邀。两处冲突时暂停该行，不靠数组顺序推断最新状态。报告用从 1 开始的源行号区分同一达人的多条回执。上线后，证明某次投递成功还需关联该批次的邀请标识与时间。

可选的 `simulations` 复用工具的响应解析流程。坏行记录位置，保留其他结果。业务拒绝与可隔离的异常退出码为 0，整份输入无法读取或解析时写失败标记与日志，退出码为 2。

替换点为 [Bridge.call_tool](agent_bridge.py) 内的 `transport(tool_name, params)`。默认使用本地函数。接入时由可信服务端注入 HTTPS 适配器，固定目标和超时，认证后只返回允许的字段。约定响应是字典或对应 JSON 字符串，成功返回 `status=200` 和 `data`，依次对应候选列表、逐行计划列表或含 `currency` 与 `deliverables` 的对象。失败传状态码，429 另把 `Retry-After` 归一为非负整数秒 `retryAfter`。未联调真实服务、发信队列、Claude Code 或 n8n。

## 故障后如何继续

**本地已验证**　坏行单独记错，其他行继续。已有回执阻止重复邀请。用 `-k recovery` 筛选故障注入测试，可复现 503 后显式重查恢复、429 缺少有效等待时间时提示暂停。程序不在后台自动重试。

**生产接入建议，尚未实现**　以下由业务服务负责，本地没有持久队列、多副本或真实投递。

| 故障 | 恢复动作 |
|---|---|
| 节点在批次中途退出 | 先持久化任务再入队，按批次和邀请 ID 保存逐行状态、尝试次数与最近回执。接管节点仅认领未完成且租约到期的任务，先对账再继续。 |
| 已确认的写请求超时 | 标为结果未知，先查原回执。仅在服务端支持幂等、确认内容与版本未变时沿用原键重放。无法核实则转人工，不新建邀请。 |
| 上游持续报错 | 只读请求遇 5xx 或网络超时时，建议指数退避加随机抖动，最多重试 2 次。429 遵守有效的 `Retry-After`，401/403 立即停止。连续失败时熔断并告警，冷却后用一次只读请求探测，仍失败则转人工。 |
| 模型或查询节点不可用 | 模型中断时保留规则生成的逐行核对单。查询不可用时仅展示带时间的已核实快照，缺失状态标为待核实，暂停相关确认与外发。 |

## 核验生成物

从根目录执行以下 PowerShell。用 SHA-256 分别核对两次运行的报告和日志，再检查两处副本，最后显示内容供人工核对。另测自己的样例时，用 `--fixtures 文件路径 --output-dir 临时目录` 将输出隔离。

```powershell
$first = @{}
foreach ($run in 1, 2) {
    python -B agent_bridge/agent_bridge.py
    if ($LASTEXITCODE -ne 0) { throw "第 $run 次执行失败" }
    foreach ($file in 'report.md', 'errors.log') {
        $hash = (Get-FileHash -LiteralPath $file).Hash
        if ($run -eq 1) { $first[$file] = $hash }
        if ($first[$file] -ne $hash) { throw "$file 两次运行不同" }
        if ($hash -ne (Get-FileHash -LiteralPath "agent_bridge/$file").Hash) {
            throw "$file 副本不同"
        }
    }
}
$first
Get-Content -LiteralPath report.md,errors.log -Encoding UTF8
```

本地实测两轮输出相同，根目录与子目录副本一致。仅复制题面指定的 9 个文件到空目录，使用 `python -B -S` 关闭第三方包自动加载后，测试和主流程仍能运行。

要单独复验防重逻辑，可在测试命令末尾加 `-k receipt`。其中一项先确认 P01 的排队记录不会阻塞 P02，再向 P02 追加同一达人的排队或超时回执，检查新计划是否被拦截。测试在内存中进行。

另用本机 `jsonschema.Draft202012Validator` 检查答卷中的 4 份 Schema，23 条逐行结果和两组预期答复均符合输出契约。这项文档核验独立于主程序和测试。真实配额、权限归属、邮件送达及业务指标仍需在授权环境中验证。
