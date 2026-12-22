# 阳光采购公告监控

采集青岛阳光采购平台“采购公告”的近三天列表，按公告 ID 去重，通过钉钉发送新增项目。Gemini 默认为关闭状态。

## 本地运行

使用 Python 3.11 或 3.13、Chrome。Selenium Manager 首次运行可能需要下载匹配的驱动。

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.venv/Scripts/python.exe -m unittest discover -s tests -v
```

在 .env 填写钉钉机器人地址与加签密钥。执行以下命令会实际发送通知。

```powershell
.venv/Scripts/python.exe src/main.py
```

Windows 计划任务沿用 deploy_schedule.bat 和 run_monitor.bat，使用 PATH 中的 Python。建议只启用一个部署环境，避免重复发送。

## GitHub Actions

1. 在 gh-pages 分支保留 data/project_history.json。新部署初始化为空对象 `{}`。旧版名称历史会自动兼容，首次升级前建议备份，旧版本无法直接读取新格式。
2. 配置 Actions Secrets 中的 DINGTALK_WEBHOOK_URL、DINGTALK_SECRET。授予工作流写入 gh-pages 的权限。
3. 按需设置下表中同名的 Actions Variables。生产监控仅在 main 执行。手动运行受同一时段去重保护，未执行的时段会发送真实通知。
4. 首次运行可能补发近三天的项目。旧历史只有名称和日期，同名且发布日期不晚于旧通知日的记录会暂时跳过。新记录按公告 ID 去重，保留 30 天。

| 配置 | 默认值 | 用途 |
|---|---|---|
| FILTER_KEYWORDS | 造价,审计,决算,财务,预算 | 标题或招标人命中即保留 |
| MAX_PAGES | 100 | 每轮每次尝试的页数上限，优先采用页面可选的最大分页 |
| AI_ENABLED | false | 设为 true 且提供密钥后启用 |
| GEMINI_MODEL | gemini-3.1-flash-lite | Gemini Developer API 模型 ID |
| AI_MAX_CALLS | 15 | 每轮请求总上限，包含分类和分析，非每日配额 |
| AI_DETAIL_RESERVE | 5 | 预留给正文的请求次数，包含重试，至少保留一次标题分类 |
| AI_BATCH_SIZE | 3 | 单次请求合并 1 至 4 条公告，合计正文最多 16000 字符 |
| AI_MAX_DETAILS | 16 | 每轮最多分析的候选正文数，受剩余调用次数限制 |

## 外部调度与兜底

[cron-job.org](https://cron-job.org/en/) 在北京时间 08:00、12:00、16:00、21:00 请求 GitHub workflow_dispatch。GitHub 自带 schedule 在相应小时的第 47 分钟兜底，避开整点。两种服务都可能延迟。只有完成外部配置后，整点请求才会生效。

1. 在 cron-job.org Settings 生成 API Key。在 GitHub 生成细粒度令牌，只选择本仓库并授予 Actions 读写权限。令牌将保存在外部定时任务的 Authorization 请求头，勿复用个人登录凭据。
2. 将两者分别写入仓库的 CRONJOB_API_KEY 和 MONITOR_DISPATCH_TOKEN 两个 Actions Secrets。运行 main 的 Configure external scheduler 一次，确认日志中的任务编号及下次执行时间。此工作流只创建或更新外部任务，不触发生产监控。轮换令牌后重新运行配置工作流。
3. 在 cron-job.org 观察 HTTP 返回以及 GitHub Actions 中的实际执行。外部请求成功只代表 GitHub 接收请求。若外部账号停用或令牌失效，GitHub 兜底仍可运行。停用外部任务时应同时在外部控制台禁用任务并撤销专用令牌。

以 GitHub 创建运行的北京时间归属最近一个时段，凌晨归前一日 21 点。排队后跨时段的旧运行跳过。相同时间段的外部、手动和兜底共用 gh-pages 的 data/monitor_slots.json。duplicate 表示时段已占用，expired 表示运行已过期。生产任务串行，开始 Gemini 或通知前必须成功推送时段记录，写入冲突时停止。保留最近 128 个时段，状态值为 claimed、success 或 failure。采集前置失败且没有待补发时可由兜底接管。占用后失败或中断不会在同一时段自动重试，需查看日志，下一时段按已保存的通知状态继续。Windows 本地任务不共享此锁，请勿并行部署。

## Gemini 试用

先确认[可用地区](https://ai.google.dev/gemini-api/docs/available-regions)、[定价](https://ai.google.dev/gemini-api/docs/pricing)、[额度](https://ai.google.dev/gemini-api/docs/rate-limits)及[数据条款](https://ai.google.dev/gemini-api/terms)。需要免费试用时请选择符合条件、未启用付费的项目。应用内次数控制不能替代计费控制。

在 Actions Secrets 配置 GEMINI_API_KEY，在 Variables 设置 AI_ENABLED=true。本地使用 .env。禁止将真实密钥写入仓库。免费层数据可能用于改进产品。只处理适合提交给外部服务的公开信息。正文截断联系方式并过滤常见电话和邮箱，无法保证移除全部个人信息。不得加入非公开投标文件。

- 每批最多 40 个标题，覆盖关键词未命中项。AI 判为低相关的关键词命中项仍保留，标注复核。AI 排除的其他公告 ID 缓存 30 天。调整模型后如需重评，备份后清空状态中的 ignored。
- 优先使用列表附带的公告正文，缺失时访问详情页。每条最多分析前 10000 字符，不读取附件。预算与资质摘录必须能在输入中逐字找到。AI 摘要请核对原文。
- 未启用、请求失败、限额或响应异常时保留关键词结果，未分类的非命中项在下轮窗口内继续尝试。首批出现候选时先分析一条，分类不能占用余下的正文预留次数。未用完的分类额度可供正文使用。每轮总上限包含重试，不自动切换模型或启用付费。
- 超时、连接中断及 HTTP 408、429、500、502、503、504 最多重试三次，退避 6、12、24 秒。429 无提示时等待至少 30 秒。服务端要求等待超过一分钟或持续限流时停止本轮 AI。缺少摘要的已发公告只补充分析，不再发送原公告。
- 手动运行没有新增候选时，可使用一条已有正文的已发送公告检查分析功能，仅记录统计，不重新推送。日志中 classified 表示通过格式校验的标题数，details 表示尝试处理的公告数，summaries 表示有效摘要数。
- 公开 gh-pages 仅保存历史日期、公告标识、旧版名称及待发送的公开公告基础字段。补发不含 AI 分析。不要将私有公司资料写入此分支。

## 补充分析

启用 Gemini 时，新公告确认送达但缺少摘要会进入 backlog。新公告与积压任务交替处理，共享每轮 15 次请求、16 条正文上限。正文不足或批量响应中缺失、重复的序号留待后续处理。每条摘录仅核对该条正文。确认补充消息成功后以公告 ID 标记 summarized，部分批次失败仅保留未确认项。公开分支保存队列所需的公开字段，不保存正文或摘要。队列随 30 天历史过期。

升级前的历史没有摘要标记。仅在手动运行时可通过 backfill_ids 指定已核对的缺摘要 ID，以英文逗号分隔。只有已发送、仍在当前列表且未标记完成的公告可以导入。常规定时运行无需填写。针对 cddb7ce 旧历史，首次运行仅在已发 ID 顺序指纹完全吻合时，按两次运行日志和发送顺序推断并导入缺少摘要的 29 条记录，跳过推断已有摘要的 7 条。其他历史不自动迁移。钉钉回执丢失或状态推送失败仍可能导致重复消息。

## 运行维护

采集总数变化或不完整时重试。只合并完整遍历、首尾两页 ID 集合相同且总数稳定的扫描，独立 ID 数必须与平台总数一致才算成功。最终仍不完整会发送已采集的匹配项并报错。任务返回非零时检查日志和状态分支是否成功保存。钉钉成功确认后才标记已发送，失败批次下轮优先补发。若钉钉已接收但网络超时，或 Git 推送失败，可能重复通知。超过近三天的停机窗口需人工补查。网页结构变化导致采集失败时请检查 src/crawler.py。
