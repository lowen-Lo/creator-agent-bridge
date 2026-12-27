# 达人合作核对单

**邀请回执 · 可核对 4 / 4 行**　排队 1 · 跳过 1 · 重复 1 · 失败 1。以上状态均不能证明发送成功。

- 运营待确认　计划 P02 #1 C01、议价 T01
- 服务端下轮需重试　回执 P01/C04 · inviteResults[4]

候选、计划与回执分别核对。计划编号是请求中的行号，回执按原始列表从 1 编号。「可推进」仅指可执行所列下一步。
标有「演练」的行来自合成故障，不计入回执。异常定位见 [errors.log](errors.log)。

## 可推进（11）

| 对象 | 分类 | 证据 | 建议下一步 |
|---|---|---|---|
| 候选 #1 C01 | 可推进 | hasContact=true · 均播 31,000 · 粉丝 85,000 | 运营复核内容匹配度，再选入计划。 |
| 候选 #2 C02 | 可推进 | hasContact=true · 均播 24,000 · 粉丝 120,000 | 运营复核内容匹配度，再选入计划。 |
| 候选 #3 C03 | 可推进 | hasContact=true · 均播 24,000 · 粉丝 120,000 | 运营复核内容匹配度，再选入计划。 |
| 候选 #4 C04 | 可推进 | hasContact=true · 均播 24,000 · 粉丝 67,000 | 运营复核内容匹配度，再选入计划。 |
| 候选 #5 C05 | 可推进 | hasContact=true · 均播 5,000 · 粉丝 10,000 | 运营复核内容匹配度，再选入计划。 |
| 计划 P02 #3 C03 | 可推进 | duplicate/duplicate_email · 首次见第 1 行 | 同一地址仅保留首行，不补发。 |
| 计划 P02 #4 C01 | 可推进 | duplicate/duplicate_in_request · 首次见第 1 行 | 保留首次出现的行，核对其结果。 |
| 计划 P02 #5 C04 | 可推进 | duplicate/already_queued | 查原队列进度，不再入队。 |
| 计划 P02 #6 C05 | 可推进 | duplicate/already_sent | 核对原邀请记录，不重发。 |
| 回执 P01/C01 · inviteResults[1] | 可推进 | queued | 仅排队，等待投递回执，不补发。 |
| 回执 P01/C03 · inviteResults[3] | 可推进 | duplicate/duplicate_email | 同一地址仅保留首行，不补发。 |

## 需补信息（6）

| 对象 | 分类 | 证据 | 建议下一步 |
|---|---|---|---|
| 计划 P02 #2 C02 | 需补信息 | skipped/no_email | 运营核对目录，不能手填收件地址。 |
| 计划 P03 #1 C01 | 需补信息 | skipped/project_expired | 运营重新选择有效项目。 |
| 议价 T02 | 需补信息 | 报价项 1 / 交付物 2 · 预期 D02、D03，收到 D02 | 按交付物顺序核对报价项后再生成草稿。 |
| 回执 P01/C02 · inviteResults[2] | 需补信息 | skipped/no_email | 运营核对目录，不能手填收件地址。 |
| 演练 simulations[4] | 需补信息 | screen_creators · invalid_json | 核对缺失或格式异常的数据后重新检查。 |
| 演练 simulations[5] | 需补信息 | screen_creators · missing_field | 核对缺失或格式异常的数据后重新检查。 |

## 需人确认（2）

| 对象 | 分类 | 证据 | 建议下一步 |
|---|---|---|---|
| 计划 P02 #1 C01 | 需人确认 | ready/pending_confirmation | 运营核对名单与非空正文后，在业务端确认。 |
| 议价 T01 | 需人确认 | 报价项 1 / 交付物 1 · USD 最小单位 D01=25000 | 草稿未提交。运营核对交付物、币种和金额后确认。 |

## 越权拒绝（2）

| 对象 | 分类 | 证据 | 建议下一步 |
|---|---|---|---|
| 演练 simulations[2] | 越权拒绝 | screen_creators · HTTP 401 | 停止调用，请用户在业务端重新认证。 |
| 演练 simulations[3] | 越权拒绝 | screen_creators · HTTP 403 | 停止调用，请项目负责人核查权限与归属。 |

## 成本受限（2）

| 对象 | 分类 | 证据 | 建议下一步 |
|---|---|---|---|
| 回执 P01/C04 · inviteResults[4] | 成本受限 | failed/drain_budget_exceeded | 需重试。由服务端下一轮投递，禁止重新建批。 |
| 演练 simulations[1] | 成本受限 | screen_creators · HTTP 429 · Retry-After=15s | 调用端至少等待 15 秒后再试。 |
