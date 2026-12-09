# 文档索引

更新于 2026-12-09。可从结项验收打开两局语音课堂，逐句勘误收录红方整局测量发现的 23 处实错。[结项验收](../reports/结项验收_20261202.md) · [红方错题讲解](../reports/红方36停点逐句勘误_20261203.md)

## 现行入口

| 想了解什么 | 读哪里 |
| --- | --- |
| 中文论坛、B站、知乎等找到了哪些资料，哪些真正读过 | [中文社区资源索引](knowledge/中文社区资源索引.md) · [筛选后补入的判断条件](knowledge/中文社区经验补充.md) |
| 击杀、处理兵线、回补、再行动怎样连成一个计划 | [复盘知识手册与 Agent 接入](knowledge/README.md) |
| 什么时候需要队友、该给谁什么信号、没跟上怎么办 | [个人复盘的联动判断与证据边界](回合复盘方案_v0.1/AGENT_MCP_IMPLEMENTATION.md#个人决策如何考虑队友) |
| 刷完这组还有多少血，兵线如何推到下一波，何时需要打野解线 | [两局回测、教练与论文依据、推演设计](回合复盘方案_v0.1/刷野血线与兵线推演_20261118.md) |
| 和主播复盘相比，哪些取舍还讲不清，Agent 可以多算哪一步 | [个人决策缺口、潘森实战改写与下一轮验收](回合复盘方案_v0.1/从主播复盘到个人决策_20261118.md) |
| 本人已经在做什么、事前选择与实际经过怎样分开 | [两局六帧、断言复核、自动取点及边界](../reports/个人行动链路实现_20261118.md) |
| 课程表单第 5 题的七项材料 | [完成情况、证据与复验命令](COURSE_SUBMISSION.md) |
| 安装、公开测试、仓库边界 | [根README](../../README.md) |
| 公开证据清单与课程校验包 | [证据清单](evidence-manifest.json) · [课程校验包](evidence/course-verification.json) |
| 实际命令和私有数据前提 | [项目运行手册](../README.md) |
| 版本资料如何本地更新，潘森 R 何时吃到符文增伤 | [本局对照与离线运行](../reports/符文伤害与本地预加载_20261116.md) |
| 交手时我还差多少伤害，会不会先被打断或击杀 | [潘森 07:28 的玩家建议与核算](../reports/潘森交战判断_20261117.md) · [模型如何判断](回合复盘方案_v0.1/交手时怎样判断击杀与生存.md) |
| 最新接管点与待办 | [CURRENT_TASK](CURRENT_TASK.md) |
| 准备提速、DeepSeek 审稿、中断续跑（2026-12-09） | [优化需求与验收](OPTIMIZATION_TASK_20261209.md) · [ADR-10](ARCHITECTURE_DECISIONS.md) |
| 正在路上、敌人消失、协助等信号如何按个人视角读取 | [逐条实战、红蓝方对照和复跑命令](../reports/replay_pings_20261115.md) |
| 如何复跑逐回合 Agent，实战有哪些通过和失败 | [运行手册](../README.md)、[工程自验与两张决策卡](../reports/round_agent_acceptance_20261112.md) |
| 怎样区分地图回合延续、回合内改走法和结束旧计划 | [两局四帧、复跑命令与模型实测](../reports/macro_round_pipeline_20261112.md) |
| 辅助这波该留线、接应打野还是支援中上 | [三段中文复盘、取舍和核对方式](回合复盘方案_v0.1/辅助游走目的地与收益.md) |
| 已实现能力与未解缺口 | [PROJECT_SUMMARY](PROJECT_SUMMARY.md) |
| 后续依赖、验收、模型与训练边界 | [DEVELOPMENT_GUIDE](DEVELOPMENT_GUIDE.md) |
| 国服潘森训练局与二进制阶段收尾 | [本局报告与复跑命令](../reports/replay_closeout_20261112.md)、[已归档的玩家操作单](CURRENT_STAGE_EXPERIMENTS_20261101.txt) |
| 对手何时看到本人、哪个地点亮或暗 | [潘森中路暴露窗口、两次眼到期及地图查询](../reports/vision_20261112.md) |
| 哪些录像可以省、哪些仍需同局对照 | [公开数据可行性实测与国服补证范围](../reports/hf_experiment_feasibility_20261111.md) |
| 哪些事情依赖录像 | [依赖表](VIDEO_AND_OFFLINE_BACKLOG.md) |
| 宪法原文与执行规则 | [PROJECT_CONSTITUTION](PROJECT_CONSTITUTION.md)、[WORKFLOW](WORKFLOW.md)、[AGENTS](../AGENTS.md) |

## 最近交付及证据

| 主题 | 结果 | 规格/任务卡 |
| --- | --- | --- |
| 整段调度、资料接入、真实承接、外部标签工具 | [OFFLINE-003](OFFLINE_FINISH_RESULTS.md) | [任务卡](OFFLINE_FINISH_TASK.md) |
| 新版容器、原包检查与候选导出 | [OFFLINE-002](OFFLINE_EXECUTION_RESULTS.md) | [任务卡](OFFLINE_EXECUTION_TASK.md) |
| 兵线可知视图 | [兵线结果](LANE_WAVE_RESULTS.md) | [任务卡](LANE_WAVE_TASK.md)、[基础研究](LANE_DYNAMICS_TASK.md) |
| 前后计划承接 | [链路结果](ROUND_CHAIN_RESULTS.md) | [任务卡](ROUND_CHAIN_TASK.md) |
| 时间预测、失效与已有视频核查 | [时间](ACTION_TIME_TEST_RESULTS.md)、[失效](TRAVEL_VALIDITY_RESULTS.md)、[补证](TRAVEL_EVIDENCE_RESULTS.md) | [时间验收T5/T6](ACTION_TIME_TEST_TASK.md)、[失效规格](TRAVEL_VALIDITY_TASK.md)、[补证规格](TRAVEL_EVIDENCE_TASK.md) |
| 文档整理及公开同步 | [同步记录](../reports/github_sync_20261101.md) | [任务卡](DOCUMENT_CLEANUP_SYNC_TASK.md) |

完整历次执行按时间保留在[STATUS](../reports/STATUS.md)。报告中的私人路径和未公开JSON是本地证据指针，不是缺失的公开下载文件。

## 专题资料与设计依据

- [复盘 Agent 技术实施方案](回合复盘方案_v0.1/AGENT_MCP_IMPLEMENTATION.md)包含代码接入点、工具参数契约和两帧验收命令草案。

- [复盘 Agent 与 MCP 设计稿](回合复盘方案_v0.1/AGENT_MCP_REVIEW_DESIGN.md)涵盖回合判断、时间余量计算、工具权限和同帧对照实验。

- [项目初始目标](PROJECT_BRIEF.md)、[原始首轮任务](FIRST_TASK.md)、[来源索引](SOURCES.md)：背景，不重复初始化。
- [宏观快照结构](MACRO_SNAPSHOT.md)、[分析信息需求](ANALYSIS_INFORMATION_REQUIREMENTS.md)、[地图格式](MAP_FORMAT_NOTES.md)：接口/研究背景；当前覆盖以能力总结为准。
- [国服调研、回合框架、模型使用与模拟记录](回合复盘方案_v0.1/README.md)：保留来源阅读级别和历史草案身份。
- [对照实验原设计](CONTROLLED_REPLAY_EXPERIMENTS.md)：竞争解释与分析方法。实际采集步骤以完整TXT为准，避免两份操作清单漂移。
- [早期四项逆向进度](../reports/replay_completion_progress.md)、[旧剩余矩阵](../reports/remaining_decode_matrix.md)：历史证据，后续兵线/物品计数等变化见最新交付。

## 历史与维护规则

[整理前文档归档](history/README.md)保留多轮追加原文。其他`*_TASK.md`和旧日期报告仍保留在原路径，避免破坏引用；它们是该切片规格/执行历史，不是同时生效的当前任务队列。

更新能力时修改PROJECT_SUMMARY；更新接管点时修改CURRENT_TASK；运行方式放项目README；每轮证据追加STATUS并链接专门报告。不要再次向所有入口粘贴整段历史更新。宪法原文和原始实验文件不随文档整理改写。
