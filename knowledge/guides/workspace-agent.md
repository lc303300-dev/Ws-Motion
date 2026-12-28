# WsMotion 全工作区按需查询

只打开 Studio 仍用一次 `wsmotion_studio_start`。其他查询用 `wsmotion_workspace`，也可以在仓库根目录用 Python 3.11 执行下列命令。已有 MCP 会话需重新连接以加载新工具。修改工程、提交生成、调用服务或应用前，仍须遵守 [专项规范](../../AGENT-WORKFLOWS.md)。

## 选模块

```powershell
python -m motionforge workspace areas
python -m motionforge workspace projects --query 片名 --fields id,title
python -m motionforge workspace overview --project ID
```

项目用任务目录名或完整版本 ID。工作区查询读取磁盘，尚未保存的页面状态请查 Studio 会话。

| 范围 | area | 可查内容 |
| --- | --- | --- |
| 全局 | commands、guides、search | CLI 参数、指南章节、灵感库检索 |
| 全局 | projects、settings、neural、report | 项目库、本机应用与 API 池开关、神经增强状态、报告 |
| 工程 | overview、versions、references、review | 工程概要、版本、项目参考、审片记录 |
| 工程 | motion、three、audio、timeline | 合成与图层、三维场景、音轨、时间轴 |
| 工程 | story | [剧情画布](story-canvas.md)的镜头、参考资料、候选、采用结果及时间线关联 |
| 工程 | ad、drama | [广告片](ad.md)和[短剧](drama.md)按作品名分别查看脚本、素材与分组。广告片可按 `片名/ad/rows` 分页读取 |
| 工程 | grade、color | 调色工作台方案、工程调整及主合成图层调色 |
| 工程 | assets、fonts、bin | 工程资源、字体、素材库 |
| 工程 | music、backgrounds、blender | 任务目录下的配乐和背景生成记录、Blender 工作文件。文件清单不代表应用已获授权 |
| 工程 | exports、deliveries | 导出记录、当前版本交付目录中的媒体及 AE 等文件 |
| 在线 | gradeJob、exportJob、sessions | 调色作业、最近导出、当前项目的 Studio 会话 |

在线查询需正在运行的同一工作区 Studio，可传 `--port`。查文件、查命令和读任务记录不启动外部应用，不发起生成。查应用开关用 `settings --path apps`，查 API 池用 `settings --path pool`，按需翻页确认服务已开启且可用。

## 定位到字段

```powershell
python -m motionforge workspace motion --project ID --path main/layers/title/transform/x/k --fields t,v --limit 2
python -m motionforge workspace three --project ID --path product/camera/fov
python -m motionforge workspace audio --project ID --path tracks/0/gainDb
python -m motionforge workspace color --project ID --path layers/shot/grade
python -m motionforge workspace grade --project ID --path shots --limit 3
python -m motionforge workspace deliveries --project ID --query after-effects
python -m motionforge workspace commands --path blender
python -m motionforge workspace guides --path production-workflow
python -m motionforge workspace guides --path production-workflow/1
python -m motionforge workspace search --query 逆光
```

MCP 示例为 `{"area":"motion","project":"ID","path":"main/layers/title/transform/x/k","fields":["t","v"],"limit":2}`。请换成实际项目、图层和场景名。路径中的键若含斜杠或波浪号，分别写成 `~1` 或 `~0`。数组从 0 开始，motion 的 layers 用图层 ID。指南先查标题再按从 0 开始的序号读，子目录用冒号分隔，例如 `blender:agent-workflow`。

- 每页默认 8 项，最多 50 项，按返回的 `nextOffset` 传 `--offset` 继续。字符串按字符翻页。复杂对象只展示大小或部分字段，继续追加路径可读原值。
- 同一查询复查时带上 `--since CURSOR` 或 MCP 的 `since`。查询内容不变只回 `{"unchanged":true}`。不同项目、字段或分页参数需重新获取游标。
- 影像索引 `scripts/video_index.py next` 和 `find` 可传 `--fields`、`--offset`、`--limit`，保留定位和核实状态。三维素材索引 `scripts/index_local_assets.py search` 可配合 `--json` 使用这些参数。选镜前仍需先做 intake。

## 大报告与兼容性

通过通用报告器返回的渲染、检查、批处理等 JSON 超过 2400 字符时，默认输出摘要。优先检查状态、异常数量、审批或额度提示。摘要只列部分问题，需核对整批报价和每条异常时用报告 ID 继续读。禁止为恢复报告而再次执行收费或写入操作。

```powershell
python -m motionforge workspace report --result-id RESULT_ID
python -m motionforge workspace report --result-id RESULT_ID --path shots/98
```

MCP 用 `{"area":"report","resultId":"RESULT_ID","path":"shots/98"}`。报告存放在本地 `tasks/_cache/agent-results`，按内容去重，通常保留最近 32 份。常见凭据字段和内嵌二进制会被过滤，报告仍可能含本机路径、提示词和项目资料，请勿公开。缓存过期后查原始交付文件。

依赖完整通用报告的脚本用 `python -m motionforge --raw <命令>` 或环境变量 `MOTIONFORGE_RAW=1`。支持 `--json 文件` 的报告命令仍写入完整文件。专用分页、指令文本、交互协议保留各自约定，`--raw` 不取消它们自己的分页和字段选择。

同一会话首次阅读即梦指南可用 `python -m motionforge dreamina-guides ad --receipt`。完整读过后复查用 `python -m motionforge dreamina-guides ad --if-read GUIDE_ID`，内容变化时重新返回全文。新会话不可复用未阅读的 ID。
