# 项目运行手册

[整局续跑与教学复核](reports/整局续跑验收_20261208.md) · [此前的自主复核实测](reports/Agent自主复核验收_20261207.md) · [蓝方 23 停示范课与人工编辑记录](reports/蓝方23停点整局盲测_20261207.md) · [两局原课堂与验收记录](reports/最终交付验收_20261207.md) · [界面三轮实测](reports/课堂界面三轮验收_20261202.md)

### 打开网页课堂

这台电脑上可双击[红方打野课堂](打开复盘课堂.cmd)或[蓝方辅助课堂](打开蓝方辅助课堂.cmd)。启动器优先打开本机同阵营、同位置最新通过整局审核并已配好音的课堂。两间课堂各有 36 和 23 个停点，可以看地图、提问、听整局。关闭启动窗口即可结束服务。

回放、开局日志、讲义和音轨都保存在玩家电脑上。换一场回放时，先核对构建号、本人身份、十名英雄和阵营可见记录，再用下文的 `scripts.review_match --serve` 开课。当前完成整局验证的样本为国服 16.22.836.1077 的两场潘森。[新回放的接入条件](docs/CURRENT_TASK.md)

蓝方辅助潘森的新课有 23 章，整局语音长 1 小时 27 分 25 秒，配有 718 句同步字幕。打开后可以跳到 18:02，看女警和潘森能否对同一个剑圣出手，也可以跳到 24:04，看卡牌附近重新出现了谁。点回看可查看随后实际发生的动作，点提问可查当时的理由和改选条件。12 月 7 日的示范课包含 22 处 Codex 编辑，仍可用原目录单独打开。

```powershell
.\打开蓝方辅助课堂.cmd
```

红方打野潘森的回放约 23 分 09 秒。讲解包含当时能看见的局面、回放记录的动作和下次打法。点“听整局”可以连续收听，也可以直接到 04:31 看下路这一手。[红方课堂](http://127.0.0.1:8786/?step=5)

```powershell
.\.venv\Scripts\python.exe -m scripts.run_classroom data/private/reasoning_sessions/course-red-edition-1207-r2 --port 8786 --narration data/private/course-red-audio-1207-r2 --model-api
```

从左侧选择讲解时刻。课堂会在本机英雄联盟回放目录查找同局原始文件，也可加 `--replay "回放文件路径.rofl"` 指定。校验回放后，可拖动时间轴查看整局任意一秒，或点播放查看地图变化。讲解和追问始终属于左侧选中的暂停点，点“回到讲解时刻”可将地图对齐。仅有封存快照时，时间轴切换课程已有的暂停点。

地图下方列出上、中、下三路已知存活的己方兵数。地图上的数字表示聚在一起的只数，虚线表示其中含按移动路径估算的位置。已知清空或缺少存活证据的营地默认隐藏，可在“图层”中打开参考位置，点营地查最后一次记录。本方视野的亮区按可用视野来源和地形估算，暗区表示缺少覆盖证据。敌方英雄按本方实际可见记录显示。

如果 `data/private/coach-edition-*` 里有用这份讲义生成的教练版讲稿，课堂会自动加载，讲解区多出“教练版”标签，“对局概览”里显示整局诊断，点诊断里的时刻可直接跳到那一停。也可用 `--coach-edition 目录` 指定。讲义版本不符的讲稿不会加载。生成教练版讲稿：

```powershell
.\.venv\Scripts\python.exe -m scripts.build_coach_edition $session --kits "$session/05/bundle.json" --output data/private/coach-edition-<日期> --writer-model deepseek-flash --reviewer-model deepseek-flash
```

用本机 IndexTTS 给教练版配音（每停一个 WAV，另有整段音轨和字幕，存进教练版目录的 `audio-neural`）。课堂的“朗读讲解”在教练版标签下会优先播放这些录音；讲稿改过的停点自动退回系统语音：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.render_coach_audio $session --clip-cache data/private/local_voice/coach-clips.sqlite
```

每段讲解下方有“讲得对 / 太保守 / 判断错 / 没用”四个评价和一句备注，事前、事后、教练版分开记。评价存在 `data/private/lesson_dialogues/ratings/`，不写进封存课程；`http://127.0.0.1:<端口>/api/ratings` 可看汇总。用 `--local-answers` 时，问“为什么 / 能不能打 / 接下来怎么打 / 万一……”这类问题，若本停有教练版讲稿，会用讲稿对应段落作答，并标明是模型推演；问具体距离、金币等可核对的事实仍按本机记录回答。

点一种走法可以带着它提问，按发送保存玩家原话。网页和本项目 Codex 共用同一份问答记录。主模型接手待答问题后，浏览器会自动显示答复，也可点“复制给 Codex”把问题带回本项目聊天。“事后回看”展示后来发生的事，“朗读讲解”读当前标签。按左右方向键可前后切换讲解，按 `/` 可提问。

### 从自己的回放生成课程

使用安装了 `review-mcp` 及回放依赖的 Python。在 PowerShell 中将 `$replay` 和 `$log` 分别设为同一场受支持构建的 ROFL 与开局 r3dlog 的完整路径。第一条只在本机还原当时己方可知的信息，结束时会打印冻结序列的路径。

```powershell
$py = 'data/private/agent_study_current/mcp-env/Scripts/python.exe'
& $py -X utf8 -m scripts.review_match --replay $replay --game-log $log --prepare-only
```

将打印的 `sequence.json` 路径赋给 `$sequence`。正式入口用 DeepSeek 写课，在本机调用 Ollama 的 `qwen3:4b-instruct` 独立核对。首次安装审稿权重可运行 `ollama pull qwen3:4b-instruct`。整张讲义和工具回执留在本机。每次修订后，程序从头核对同一张讲义。只有审核通过才把本停建议带到下一停。新课全部讲完后，程序还会自动逐停回放审核记录，核对首稿确由同一组输入生成、前后停点承接正确、该讲的事后窗口全部讲过。整局验收结果保存在新会话的 `release-audit.json`。

```powershell
& $py -X utf8 -m scripts.review_match --replay $replay --game-log $log --sequence $sequence
```

没有装 Ollama 或显卡时，可以把独立审稿也交给 DeepSeek：在上面两条命令里都加 `--review-model deepseek:deepseek-flash`。审稿沿用同一套提示词和逐句校验，只是请求发往 DeepSeek，所以整张讲义和本停证据会离开本机，审稿与写稿也是同一家模型，独立性弱于本机审稿。审稿的 token 逐条记在课程目录的 `reviewer-usage.jsonl`。2026-12-09 实测一停写稿约 5.4 万、审稿约 3.4 万 token。默认仍是本机 `qwen3:4b-instruct`。[取舍记录](docs/ARCHITECTURE_DECISIONS.md) · [本次优化需求](docs/OPTIMIZATION_TASK_20261209.md)

默认命令在整局讲义审核通过后生成本机自然语音、逐句字幕和章节时间轴。程序逐句对照正式课文、WAV 音频采样和 VTT 字幕，写出 `narration-audit.json` 才交付。加 `--serve` 会打开课堂，加 `--text-only` 可以明确选择只生成文字。神经语音使用本机 IndexTTS-2.5、参考音色和 CUDA，Windows 系统音色可用 `--voice-engine system` 选择。

如果中途退出，把命令打印的课程目录赋给 `$session`。下次用同一场回放、同一份日志和选点序列恢复。已签收的停点保留原件。未签收的停点先在本机重跑工具，逐段匹配保存的 DeepSeek 回包，只有尚缺的写作阶段才发起新请求。若请求发出后电脑关机、回包尚未保存，计费以服务商记录为准。

```powershell
& $py -X utf8 -m scripts.review_match --replay $replay --game-log $log --sequence $sequence --resume-job $session --serve
```

只想用本机重审已有首稿时，运行 `& $py -m scripts.resume_review_job $session --repair`。输出会写明已经签收多少停、下一停是否尚缺首稿。整局的 30 秒事后讲评在所有停点签收后开始。旧格式会话保留 `--resume-from $oldSession` 入口，恢复结果写到新目录。

如果独立检查发现已经签收的教学内容有误，正式入口会从最早出错的一停建立修订。此前每停的答卷、回包与签收记录逐件核对。该停用原首稿重审，只要新建议改变，后续各停就跟着它重新判断。旧课程仍可查阅。独立报告里的 `revision` 会列出沿用的停数和用原稿重审的起点。

事后讲评有自己的复核。程序保留 DeepSeek 看到的短窗及首稿，在本机逐句对照暂停时的建议、随后带时刻的动作、下一次可用的判断。若讲评被退回，正常入口会尝试用已有原稿在本机续审。单独运行这一步可给 `scripts.finish_personal_review` 加 `--existing-drafts-only`。尚未整局发布的讲评若混进审稿批注，程序先归档原签收件，再复核给玩家看的版本。已有整局音轨时，`--resume-job ... --serve` 会先检验课程、语音及字幕的对应关系，再打开播放器。

如需重现以前由人工审稿的实验，可显式指定 `--local-judge --local-editor` 使用文件桥。正式课程的自动复核策略、权重摘要与逐停回执会写入新会话。不同策略的课程分别计数。若运行中修改了代码，可以用 `--revalidate-from $oldSession --source-header-sha256 $headerHash` 逐卡重验原始来源、前答和工具计算。`$headerHash` 是原运行开始时固定的 `session-header.json` 的 SHA-256。

核查新会话时，传入整局原始选点序列。`autonomous-course` 要求每停都有新的主讲首稿、自动核对、连续承接，以及所有有效事后窗口的自动签收。只核对事前决策用 `autonomous-decisions`。人工编辑的历史课可用 `reviewed-course` 复查。

```powershell
& $py -m scripts.audit_fresh_course $session $sequence --require autonomous-course
```

### 只有已封存的讲义时恢复语音

将整局课程目录赋给 `$session`。以下命令读取已保存的课程，在本机配音。有了课程目录，即使没有原始回放、游戏日志或云端密钥也能运行。正常复盘入口也调用同一发布程序。已有音轨会逐句复验，重新配音时可复用本机语句缓存。如果配音失败，讲义仍在，可以重跑同一条命令。

```powershell
& $py -X utf8 -m scripts.publish_classroom_audio $session
```

命令打印已通过验收的音轨目录。可加 `--engine system` 使用 Windows 语音，或加 `--output $audio` 指定独立目录。用 `scripts.run_classroom $session --narration $audio --local-answers --open-browser --port 0` 打开这套课。没有原始回放时，小地图使用课程已经保存的暂停点。已有旧音轨会保留，讲义或音色改变后可另存新版本。

若已封存整局决策而尚缺事后讲义，可单独运行下列命令。每题最多查看暂停后的 30 秒，遇到下一停点会提前截断。DeepSeek 只收到当时的建议和去标识的短窗动作，生成的讲解还会由另一次请求逐条核对。相同命令可续跑。将 `api` 改成 `local` 可完全离线按实际记录生成对照。两种方式均将逐点结果写入 `execution-review.md`，并把学生整局讲义写入 `player-review.md`。

```powershell
& $py -X utf8 -m scripts.finish_personal_review --backend api --session $session --sequence $sequence --replay $replay
```

### 看课时插话

红方课堂已接 DeepSeek。首次使用，在项目的 PowerShell 中运行下列命令，在遮蔽的输入框粘贴自己的 DeepSeek API Key。配置写入 Windows 当前用户的 `DEEPSEEK_API_KEY`，当前课堂可以直接发送或重试问题。[获取 DeepSeek 密钥](https://platform.deepseek.com/api_keys)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\configure_deepseek.ps1
```

首次配置后，可以运行 `.\.venv\Scripts\python.exe -m scripts.check_deepseek`（需先按下文安装依赖，至少包含 `zstandard`）。它用一道虚构题验证真实鉴权、模型回答和引用编号，并显示服务端返回的用量。随后就可以到课堂问自己的对局。

在蓝方 02:47 可以问“我现在能用 W 跳到大嘴吗？”程序会从这一停取两项依据，潘森和大嘴的采样间距约 909 码，该版本 W 标注射程 600 码。具体游戏问题按主题发送所需事实。若要纠正原讲义，请用引号选出那句原话；程序在本机核对原句和错误，纠错接口仅发送这一句和直接相关的事实。先前对话、昵称和整张讲义留在本机。课堂也可以直接解释已封存的首选、备选和改选条件。[打开这一停](http://127.0.0.1:8787/?step=3)

整局生成使用下文 `scripts.run_review_agent` 的相同输入与输出参数，将后端选为 `--backend api`。模型按回合请求本机 MCP 工具。全部事前答卷封存后再处理事后经过。项目默认使用 `deepseek-flash`，PowerShell 可通过 `$env:DEEPSEEK_MODEL = 'deepseek-v4-pro'` 选择 Pro，整局命令也支持 `--model`。两种模型的调用按本人 DeepSeek 账户计费。[官方模型说明](https://api-docs.deepseek.com/quick_start/pricing/)

在 Codex 里可以直接说「看辅助潘森这把，停在 02:47。我想往前压大嘴，为什么要先看女警？」老师会接着你的想法讲。接下来可以继续问「那大嘴一直不给机会呢？」也可以说「继续看下一段」。同一停点的对话会保留，切到另一个停点时重新读取那一刻本人能知道的信息。你可以先作答，也可以直接发问。

Codex 或其他主分析大模型负责回答。宿主用 `python -m scripts.lesson_dialogue_mcp 会话目录` 启动赛后对话 MCP，可加 `--step 3` 固定一题。开发侧也可以在项目目录用以下命令走同一入口。问答记录存于本机 `data/private/lesson_dialogues/`。

```powershell
$lesson = 'data/private/reasoning_sessions/fullgame-quota-blue'
python -m scripts.run_lesson_dialogue $lesson list
python -m scripts.run_lesson_dialogue $lesson open --at 02:47
python -m scripts.run_lesson_dialogue $lesson ask --at 02:47 '我想往前压大嘴，为什么要先看女警？'
python -m scripts.run_lesson_dialogue $lesson history --at 02:47
```

`ask` 返回当前的请求编号、证据和回答格式。主模型完成回答后，宿主用 `submit_reply` 工具，或运行 `python -m scripts.run_lesson_dialogue $lesson reply --at 02:47 请求编号 --answer-file 回答.json` 提交。回答文件含 `reply`、`basis` 和 `fact_refs`。写入成功后直接展示返回的 `teacher` 文本。玩家改口时，可显式撤回待答提问。终端单独运行 `ask` 会留下待答问题，在 Codex 聊天中由主模型接手。

个人整局教学从同一名玩家的视角出发。完整抉择、同题短更新、之后怎样核验，会在同一次会话里分别留下记录。看课打开 `player-review.md`；逐题核对暂停点、事前依据和后来确实看见的结果，用同名的 `.lessons.json`。已有封存会话可以离线重新组课。[本轮验收和复跑说明](reports/个人课堂链路验收_20261123.md)

2026-11-19 起，正式会话自动接入[本地知识手册](docs/knowledge/README.md)。模型按需通过 `get_reference` 读取条件知识卡，并在 `follow_through` 给出首选之后的分支和下一次观察点。推完不等于进塔、预期回推不等于已发生。下一帧继承计划再核对事实；安静个人帧仍不强制展开全队联动。已有运行命令无需新增参数。[本轮检查与边界](reports/知识手册接入_20261119.md)

复盘实验入口更新于 2026-11-18。个人行动模式已接入“近期动作 → 继续或改选 → 证据复核 → 封存 → 实际经过”。[两局实跑与边界](reports/个人行动链路实现_20261118.md) · [07:28 实战答卷](reports/潘森交战判断_20261117.md) · [当前接管点](docs/CURRENT_TASK.md) · [文档索引](docs/INDEX.md)。以下命令在`lol-coach/`执行，输出路径使用尚不存在的新文件/目录。

### 复跑个人行动与赛后执行核对

`--personal-actions` 默认围绕本人的操作。只有当时可证、会影响这一步的事件才会打开联动分析，写给谁、该说什么、等到什么变化就自己改选。普通补刀或清营直接给本人建议。所有卡封存后，执行报告才核对同局实际发出的信号和指定队友的后续位置。[个人复盘中的队友联动](docs/回合复盘方案_v0.1/AGENT_MCP_IMPLEMENTATION.md#个人决策如何考虑队友)

本机已安装 MCP 的解释器如下；其他机器按后文安装项目的 `review-mcp,map` 依赖，再改用自己的解释器。以下命令准备红方打野潘森的四个时刻。小数参数加引号，避免 PowerShell 在传给 Python 前缩短精度。

```powershell
$py = 'data/private/agent_study_current/mcp-env/Scripts/python.exe'
$r = (Get-Item -LiteralPath (Read-Host '要复盘的 .rofl 文件路径')).FullName
$log = (Get-Item -LiteralPath (Read-Host '同一场游戏开局的 r3dlog.txt 路径')).FullName
$frames = 'data/private/reasoning/personal-' + (New-Guid)
$out = 'data/private/reasoning_sessions/personal-' + (New-Guid)
& $py -m scripts.prepare_personal_match --replay $r --game-log $log --at '738.6788940429688' '744.606' '750' '750.4241333007812' --output $frames
& $py -m scripts.run_review_agent --sequence "$frames/sequence.json" --subject-replay $r --game-log $log --lane jungle --target dragon --help-seconds 5 --personal-actions --backend file --timeout 3600 --output $out
```

`file` 后端会等待模型读请求并回填文件，并非运行命令后自动获得云端模型。Codex 是本轮读写者。所有回复沿用 `{"request_id":"原请求ID","response":{"answer":规定对象}}`；查询用 `response.tool_requests`。依次处理各帧 `exchange` 和 `claim_exchange`，全部事前卡封存后才出现 `execution_exchange`。文件应原子写入，不能覆盖已有回执。已配置本机模型时可换成 `--backend ollama --model 模型名称`，其独立战术质量需另验。

正式个人会话封存并回看后，打开输出根目录的 `player-review.md`。重点题会讲两条走法的收益与代价，后面紧跟实际发生的事。`execution-review.md` 保留逐点核对，`review.md` 保存事前计划。若会话已有封存结果，可运行 `python -m lol_coach.player_review 会话目录` 重新组稿。逐帧文件保留答案、证据复核与真实工具回执，方便回查；任一决策复核失败会阻止后续实况进入这次判断。

个人整局使用 `--event-checkpoints` 自动选教学暂停点。加 `--schedule-only` 可先看 `schedule.json` 中的全部候选，以及 `selection.json` 中每一项保留或合并的理由。去掉 `--schedule-only` 即按所选时刻生成冻结帧与 `sequence.json`，后者可直接交给上面的 `--personal-actions` 命令。开发时需要给全部候选制帧可加 `--all-event-candidates`，检查指定时刻仍可用 `--at`。

事件取点会把本人的求援、出发、撤退、推进和进攻信号合并到附近的暂停点，同区域的连续同类信号去重。候选只用于决定何时回看；是否需要展开联动由该时刻本人可知的事件决定。

```powershell
& $py -m scripts.prepare_personal_match --replay $r --game-log $log --event-checkpoints --schedule-only --output ('data/private/reasoning/schedule-' + (New-Guid))
```

本机本轮离线回归命令如下。每次换一个新的临时目录；`REVIEW_MCP_PYTHON` 指向带 MCP 依赖的解释器。

```powershell
$env:REVIEW_MCP_PYTHON = (Resolve-Path $py).Path
.venv/Scripts/python.exe -m pytest -q --basetemp ('data/private/pytest-' + (New-Guid))
```

### 更新复盘使用的公开数据

在 PowerShell 进入 `lol-coach`，把 `$log` 指向该场游戏开局的 `r3dlog.txt`。下面第一条同步命令固定历史版本。刷新器从日志认出英雄及双方分路，向 Riot 和腾讯发送版本、英雄和分路参数，本机玩家身份与回放保存在本地。

```powershell
$log = (Get-Item -LiteralPath (Read-Host '同一场游戏开局的 r3dlog.txt 路径')).FullName
.venv/Scripts/python.exe -m scripts.refresh_review_sources --version 16.22.1 --game-log $log --lane-profiles
```

要跟踪这组英雄在后续补丁的变化，运行以下命令。每六小时按 Riot 官方版本目录取当前补丁，同步本阵容的新版数据。前台运行可按 Ctrl+C 停止。临时需要重取可单次加 `--force`。腾讯统计有自己的数据日，轮询频率不代表统计按小时发布。

```powershell
.venv/Scripts/python.exe -m scripts.refresh_review_sources --version current --game-log $log --lane-profiles --interval-minutes 360
```

本机已在 2026-11-13 启动该阵容的六小时后台轮询，运行记录在 `data/private/review_sources/poller-20261113/stdout.jsonl`，错误单记在 `stderr.jsonl`。从项目目录运行下面一行即可停止这一次后台进程。关机后需重新启动同步命令。

```powershell
New-Item -ItemType File -Force data/private/review_sources/poller-20261113/STOP
```

完整批次保存在 `data/private/review_sources/snapshots/<补丁>/`，原始 HTTP 响应与访问记录在同目录树的 `evidence/`。任一请求失败会报告错误并保留上一份完整快照。默认六小时内同范围复用成功结果。换对局可传新日志，手选范围可用 `--champions` 和可重复的 `--matchup 分路 己方英雄 对手英雄`。

按下节运行个人复盘即可离线读取本地快照。英雄技能按回放补丁和场上阵容选取，群体统计按已核实的分路和开局时间选取，来源没列出的对位保留缺项。双帧或多帧共用同一份引用。已有另一份资料库时向复盘命令传 `--external-data-dir 路径`，做对照时传 `--no-external-data`。查看每帧的 `evidence.json → review_round_plan.external_data` 可见实际采用的资料范围及缺项原因。

### 查一帧的技能射程和伤害

在复盘前运行一次下面的更新命令。程序从 ROFL 取十人阵容和四段客户端构建号，从 Riot 选同补丁的 Data Dragon 发布版，还会按 SHA-256 核对并保存本场已审过的游戏资源。省略 `--game-dir` 可以只更新公开资料与已有规则。新构建尚无已核规则时，复盘工具会标记缺项。相同范围默认六小时复用，可加 `--force` 重新同步。一次更新失败仍可使用历史快照。

```powershell
$r = (Get-Item -LiteralPath (Read-Host '要复盘的 .rofl 文件路径')).FullName
.venv/Scripts/python.exe -m scripts.refresh_review_sources --replay $r --game-dir 'C:/Riot Games/League of Legends/Game'
```

按下节运行个人复盘时，会话从本地固定一份版本快照，每帧取本人的六枚符文、三枚碎片和当时装备。下列命令可用现成的 07:28 冻结帧，查询潘森 R 中心命中烬的条件伤害。省略 `--target` 和 `--hit` 可单查技能。传 `--assumptions-file` 可另算假设，例如 `{"effective_magic_resist":40,"target_health_fraction":0.3999}`。血量比例取命中前，0.4 表示恰好 40%。

```powershell
$frame = 'data/private/reasoning_sessions/combat-runes-20261116-release/01/bundle.json'
data/private/agent_study_current/mcp-env/Scripts/python.exe -m scripts.inspect_ability --bundle $frame --slot R --target Jhin --hit R.landing_center
```

输出的 `frame_inputs_only.rune_damage` 是含施法者符文的主结果。查看 `parts`、`blockers` 和 `missing_inputs` 可知哪一击、哪枚符文或哪项抗性影响答案。单一情景的抗性后数值在 `after_resistance_total`，上下界在 `after_resistance_total_interval`。旧字段 `damage` 保留技能本体小计。[本局符文、公式与验收](reports/符文伤害与本地预加载_20261116.md) · [技能数值原件](reports/pantheon_damage_sources_20261116.md)

### 运行 2026-11-12 复盘 Agent 实验

**从开局连续复盘一名玩家。** 以红方打野潘森这场十人局为例，下面的命令先选出会影响本人走法的时刻，再通过正式 Agent 逐帧调用只读 MCP。平静期可抽查。新的暂停点可以续讲同一道题，是否换回合由先前计划和当时的信息判断。

```powershell
$r = (Get-Item -LiteralPath (Read-Host '要复盘的 .rofl 文件路径')).FullName
$game = 'C:/Riot Games/League of Legends/Game'
$py = 'data/private/agent_study_current/mcp-env/Scripts/python.exe'
$log = Join-Path $game 'Logs/GameLogs/2026-11-14T20-24-44/2026-11-14T20-24-44_r3dlog.txt'
$frames = 'data/private/reasoning/match-' + (New-Guid)
$out = 'data/private/reasoning_sessions/match-' + (New-Guid)
& $py -m scripts.prepare_personal_match --replay $r --game-dir $game --game-log $log --event-checkpoints --output $frames
& $py -m scripts.run_review_agent --sequence "$frames/sequence.json" --subject-replay $r --game-log $log --lane jungle --target dragon --help-seconds 5 --personal-actions --backend probe --output $out
```

安装依赖使用下节的 `.[review-mcp,map]`。上面第二条命令生成工具证据。要让模型作答，另选新的输出目录，用 `--backend file --catalog-history` 接文件交换读者，或用 `--backend ollama --model 模型名称` 接本机模型。前一帧的建议通过校验后随下一帧提供。具体实战见[红方打野潘森的逐回合复盘](reports/红方打野潘森逐回合复盘_20261116.md)。

本机这局已归档公开击杀和个人状态。在另一台有同构建客户端的机器上，可先按以下命令从同一局重新生成这两种来源，再准备冻结帧。公开播报采集器用隔离的回放进程连续播放，需几分钟。若已有 2999 服务，它会退出。每次审计输出指定新文件名，同一份审计可反复导入；需要比对两次独立播放的观察时间时可用 `--root` 单存核对副本。

```powershell
$eventAudit = 'data/private/native-events-' + (New-Guid) + '.json'
.venv/Scripts/python.exe -m scripts.audit_native_match_events $r --game-dir $game --output $eventAudit
.venv/Scripts/python.exe -m scripts.publish_native_kill_feed $eventAudit
.venv/Scripts/python.exe -m scripts.sample_native_player $r --game-dir $game --team 200 --champion Pantheon --at 300 448 463 750 1335 1350
```

客户端白名单状态和原生 HUD 的血蓝条、R 图标是两种采样，单跑客户端命令不会凭空生成图像读数。原生取样与使用边界见[本人状态报告](reports/player_state_20261116.md)。

正式复盘默认给本机玩家。指定本场原始 ROFL 和开局的 `r3dlog.txt`，程序核对对局、阵营和玩家。准备冻结帧时传 `--game-log` 就能自动选本机英雄和队伍。研究队友时显式用 `--perspective comparison`，复盘自己的一场训练用 `--perspective practice`。游戏终局的小龙数用于赛后核对，随时间给模型的事实保留当时的可见范围。

连续时刻共用一份地图计划。每次暂停，先结合上轮计划和本队可知的变化，判断这名玩家应继续做什么、改哪一步、或为何结束上轮。`--target` 指定用于计算三种走法代价的候选地点，玩家仍可选择守线、换边或回补。会话有通过校验的答卷时，打开输出目录的 `review.md` 看整段；逐帧细节在 `01/answer.md` 等文件中。[卡牌守中与潘森收龙的实跑和复现](reports/macro_round_pipeline_20261112.md)

宿主为每个冻结时刻启动 `lol-round-review` 只读 stdio 服务。工具包括 `enemy_sightings`、`compare_round_options`、`compare_help_duration`、`review_round_plan`、`get_reference` 和 `read_history`。例如在同一帧调用 `compare_help_duration` 并传 `{"help_seconds":9}`，可以检查多等四秒是否错过目标。原题、玩家、时刻和观察队伍保持绑定。己方兵样本另报最近一秒采到位置的数量，敌兵未被来源覆盖时保留未知。

本人是辅助且选择 `--lane bot` 时，宿主按开局日志的下路分工绑定双方四人。`review_round_plan` 会给出对线组合、射手附近本队能看见的敌人、按出生批次拆开的己方兵，以及离线往返的条件。打开玩家卡先看怎么打这一波，再看短走或跨线支援能换什么。本轮有版本化机制的完整对位为 16.22 的潘森、女警对塔姆、大嘴。[对线判断与实战](docs/回合复盘方案_v0.1/阵容和强势期怎样进入判断_20261113.md)

同局开局日志可核实中野分工时，工具还会生成 `support_lane_opportunity.destination_comparison`。比较照应射手、接应打野、帮中单；能核实己方上单时也比较支援上路。每个去处保留各自的参与者、可见采样、额外收益、撤销信号和适用时钟。答卷的 `destination_choice` 给出当前首选及改选另一处的条件。保留 `--target dragon` 也能发现其他去处。[主播实例与判断依据](docs/回合复盘方案_v0.1/辅助游走目的地与收益.md)

公开克隆可先安装 `pytest` 和本页列出的项目依赖，再运行 `.venv/Scripts/python.exe -m pytest -q tests/test_round_agent_integration.py`。该组测试在本地生成合成输入，包括启动真实 MCP 子进程，无需私人回放。

在已核验的 16.22 回放上，`review_round_plan.team_pings.events` 默认给出最近 30 秒内本人发出的信号。要查队友在频道里发了什么，用 `get_reference` 读取 `team_channel_lookup.reference_id`。本队八类轮盘信号包括撤退、推进、正在路上、全力进攻、协助我、需要视野、敌人不见踪影和敌方视野。个人是否收到、注意或作出回应均需另有证据。可用原版 HUD 复核个别落点，通用二进制坐标字段尚待核实。同构建新文件可运行 `scripts.audit_replay_pings` 做离线核对。[国服实战与复跑命令](reports/replay_pings_20261115.md) · [Riot 的 Smart Ping 说明](https://support.riotgames.com/en-us/league-of-legends/gameplay/smart-ping)

**从本机玩家的第一帧复跑。** 以下例子使用十人实战蓝方辅助潘森的 05:00。若需连续复盘，可在新时刻再次准备冻结帧，并把新的 `--bundle` 依时间追加到最后一条命令。

```powershell
.venv/Scripts/python.exe -m pip install ".[review-mcp,map]"
$rofl = (Get-Item -LiteralPath (Read-Host '要复盘的 .rofl 文件路径')).FullName
$log = (Get-Item -LiteralPath (Read-Host '同一场游戏开局的 r3dlog.txt 路径')).FullName
$frame = 'data/private/reasoning/personal-' + (New-Guid)
$out = 'data/private/reasoning_sessions/round-' + (New-Guid)
.venv/Scripts/python.exe -m scripts.reasoning prepare --vision-replay $rofl --game-log $log --at 300 --output $frame
.venv/Scripts/python.exe -m scripts.run_review_agent --bundle "$frame/bundle.json" --lane-replay $rofl --game-log $log --lane bot --target dragon --help-seconds 5 --backend probe --output $out
```

复用本机 12:20、12:35 两份已带兵线的输入时，沿用上面的 `$rofl`、`$log`，运行以下命令。每帧的 `evidence.json` 包含按目的地计算的结果。

```powershell
$pair = 'data/private/reasoning_sessions/roam-destinations-1220-1235'
$out = 'data/private/reasoning_sessions/roam-recheck-' + (New-Guid)
data/private/agent_study_current/mcp-env/Scripts/python.exe -m scripts.run_review_agent --bundle "$pair/01/bundle.json" --bundle "$pair/02/bundle.json" --subject-replay $rofl --game-log $log --lane bot --target dragon --help-seconds 5 --backend probe --output $out
```

`--lane-replay` 从同源回放补入己方兵与移动采样。复用已经带兵线的冻结包时，改传 `--subject-replay $rofl`。`probe` 输出每帧的 `evidence.md` 和 `evidence.json`。要让模型给建议，可用已启动的本机 Ollama 配 `--backend ollama --model <本机模型名>`，或用 `--backend file` 接入读取请求并按契约回写的模型宿主。每次选择新输出目录。模型通过校验后才生成 `answer.md` 并向下一帧传递计划，原始调用记录保存在 `result.json`。`--catalog-history` 将上一帧事实正文改为可按 ID 取回的目录。`--previous-bundle` 和 `--previous-answer` 用于从指定前卡继续。[真实输入、对照和验收结果](reports/round_agent_acceptance_20261112.md)

在含原有项目依赖的 Python 环境中，可按需加装本地协议 SDK。以下用仓库已有的私有冻结帧运行。每次探测会启动独立的 stdio 服务，核对业务返回，并验证工具拒绝时间、视角覆盖。方法与读数见[调研结论](docs/回合复盘方案_v0.1/自建复盘Agent_20261112.md)。

```powershell
.venv/Scripts/python.exe -m pip install ".[review-mcp]"
.venv/Scripts/python.exe -m scripts.review_sightings_mcp probe data/private/reasoning/vision-blue-pantheon-5m-1622/frame.json
$old = 'data/private/offline_finish_20261101/answers_final'
.venv/Scripts/python.exe -m scripts.measure_review_history "$old/t300/bundle.json" "$old/t320/bundle.json"
```

同一帧上可用 `check` 核一份模型的结构化显隐答卷。答卷四个字段为 `visible`、`last_xz`、`position_fact_id` 和 `entrance_safety_proven`。退出码 1 表示至少一项不成立。以下是本机留存的真实答卷。

```powershell
$run = 'data/private/agent_study_current/reading-528a3c9908da4492b244b55fafd67efd'
.venv/Scripts/python.exe -m scripts.review_sightings_mcp check data/private/reasoning/vision-blue-pantheon-5m-1622/frame.json --entity 0x400000b4 --answer "$run/300-query.answer.json"
```

需要从同一原始 ROFL 重建第二帧时，指定尚不存在的输出目录。使用公开合成样本则可直接运行下方测试。

```powershell
$replay = (Get-Item -LiteralPath (Read-Host '要复盘的 .rofl 文件路径')).FullName
$frame = "data/private/reasoning/agent-study-320-$(New-Guid)"
.venv/Scripts/python.exe -m scripts.reasoning prepare --vision-replay $replay --at 320 --team 100 --player Pantheon --output $frame
.venv/Scripts/python.exe -m scripts.review_sightings_mcp probe "$frame/frame.json"
.venv/Scripts/python.exe -m pytest -q tests/test_review_sightings.py -p no:cacheprovider --basetemp "data/private/review-tests-$(New-Guid)"
```

### 把本人复盘帧画在游戏小地图上

首版做了 16.22 蓝方潘森开局地形的两次暂停，[05:00](data/private/minimap-20261113/05-00/minimap.png) 和 [05:20](data/private/minimap-20261113/05-20/minimap.png)。取本机客户端原版纹理和 16 个营地坐标。兵线用本队真实采样，野怪存活和敌兵数量未接入。以下示例沿用上文的 `$rofl`、`$log`、`$frame`。含兵线的会话需要 `--lane-replay`。绘图时核验会话、开局日志和地图皮肤。

```powershell
.venv/Scripts/python.exe -m pip install ".[minimap,review-mcp]"
$game = 'C:/Riot Games/League of Legends/Game'
$assets = 'data/private/minimap-20261113'
.venv/Scripts/python.exe -m lol_coach.minimap_assets --game-dir $game --output $assets
$out = 'data/private/reasoning_sessions/map-' + (New-Guid)
.venv/Scripts/python.exe -m scripts.run_review_agent --bundle "$frame/bundle.json" --lane-replay $rofl --game-log $log --lane bot --target dragon --help-seconds 5 --backend probe --output $out
.venv/Scripts/python.exe -m scripts.render_review_minimap --bundle "$out/01/bundle.json" --assets "$assets/assets.json" --game-log $log --icons "$assets/icons" --output ("$assets/map-" + (New-Guid))
```

产物为一张 PNG 和一份可追溯到当时帧的坐标清单。本机有十人的 16.22.1 官方头像缓存，缺头像时以首字母标出。底图同真实训练 HUD 做了[方向与两处资源坑的对齐检查](data/private/minimap-20261113/texture-hud-alignment.json)。实现时参考了 [LeagueToolkit 的地图资产与坐标映射调查](https://github.com/LeagueToolkit/ltk-manager/issues/638)和[开源回放查看器的底图、时间线分层方式](https://github.com/chdoyle1/lol-replay-viewer)。

## 1. 安装和公开离线检查

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt -r requirements-video.txt ".[minimap,review-mcp]"
.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider --basetemp .test-tmp-public-new
.venv/Scripts/python.exe -m lol_coach --help
.venv/Scripts/python.exe scripts/reasoning.py --help
.venv/Scripts/python.exe scripts/run_reasoning_session.py --help
```

Python 3.11+为声明范围，3.13.7为实际验证环境；Linux/macOS替换为`.venv/bin/python`。公开副本不含私人素材，离线测试和CLI帮助可运行，不代表每个研究导出命令都能运行。

### 机器相关路径（公开副本不含本机目录）

公开仓库不含贡献者的用户目录。研究脚本统一从环境变量取素材位置：`LOL_REPLAY_DIR` 指向本机回放目录，`LOL_GAME_DIR` 指向游戏 `Game` 目录；未设置时按标准 Windows 路径推断。CI 运行 `python -m scripts.check_public_privacy`，阻止把本机用户目录写回仓库。被报告引用的证据路径、存在性、大小与 SHA-256 由 `scripts.build_evidence_manifest` 生成到[证据清单](docs/evidence-manifest.json)；两局课的聚合重算校验（章节、签收数、用量、音轨哈希，不含讲义原文）发布在[课程校验包](docs/evidence/course-verification.json)。

## 2. 获取官方静态样本（需要网络）

```powershell
.venv/Scripts/python.exe -m lol_coach fetch-champion --patch 16.20.1 --champion Ivern
```

英雄只作样例，不限定产品范围。固定资料补丁不等于本局技能可用，也不自动证明精确客户端兼容。来源缓存和规范化结果由工具记录。

## 3. 真实时刻输入（需要本地配套数据）

必须保留仓库父目录冻结分包器、16.20兼容ROFL，以及对应身份/状态/视野/兵线导出和资料缓存。无需启动游戏。

```powershell
$replayId = Read-Host '这场已导出回放的编号'
$playerId = Read-Host '身份表中的本人实体编号'
.venv/Scripts/python.exe scripts/analysis.py context --replay-id $replayId --at 300 --team 100 --player $playerId --output data/private/analysis/current-300-new.json
.venv/Scripts/python.exe scripts/reasoning.py prepare --replay-id $replayId --at 300 --team 100 --player $playerId --max-chars 250000 --output data/private/reasoning/current-300-new
```

`bundle.json`保留资料库与本地审计；`messages.json`只提供模型应看到的内容。不能把完整回放或审计数据一并放进模型提示。敌方隐藏期间的旧位置不能当当前坐标。

## 4. 前后计划与模型

```powershell
.venv/Scripts/python.exe scripts/reasoning.py chain --bundle data/private/reasoning/current-300-new/bundle.json --previous-bundle data/private/reasoning/previous/bundle.json --previous-answer data/private/reasoning/previous/answer.json --max-chars 250000 --output data/private/reasoning/linked-300-new
.venv/Scripts/python.exe scripts/run_reasoning_session.py --bundle data/private/reasoning/linked-300-new/bundle.json --output data/private/reasoning_sessions/linked-300-new
```

`previous`是要替换成实际存在文件的示例路径；上一答案须与上一帧匹配并通过契约，否则链路按规则降级。会话CLI等待宿主写入响应，不自行调用模型API；无人提供响应会超时，不应当作模型已运行。协议见[模型框架](docs/回合复盘方案_v0.1/REASONING_FRAMEWORK.md)和[会话报告](reports/real_reasoning_validation.md)。

## 5. 整段检查点与评测输入

以下需要现有主回放及配套导出，默认观察队100、玩家`0x40000034`。调度是复盘检查点提议，不是固定时长的游戏回合。

```powershell
.venv/Scripts/python.exe scripts/scan_round_boundaries.py --output data/private/scan-new
.venv/Scripts/python.exe scripts/build_review_sequence.py --scan data/private/scan-new --output data/private/sequence-new
.venv/Scripts/python.exe scripts/finalize_review_sequence.py --sequence data/private/sequence-new --output data/private/ready-new
.venv/Scripts/python.exe scripts/evaluate_review_sequence.py --sequence data/private/sequence-new/sequence.json --output data/private/evaluation-new
```

最后一步输出空白标签模板；有真实外部标签时可增加`--labels <标签JSON>`。没有标签就不计算准确率；未选时刻也保留，不自动标成负例。整局分组，不能将同局切片拆到训练和测试两边。

## 6. 限定研究与实验

视野查询可直接读取已验证构建的 ROFL。用 `scripts/query_vision.py --replay <ROFL> --team 200 --subject entity:0x400000ae --interval 157 167` 可复现潘森中线暴露时长。逐点地面观测、地图坐标查询及决策帧接入方式见[视野实测](reports/vision_20261112.md)。

- 新版容器/旧规则探测：`scripts/probe_new_replay_compatibility.py`、`scripts/research_new_build_families.py`，需要脚本指定的本地样本。
- 时间冻结/失效：[时间结果](docs/ACTION_TIME_TEST_RESULTS.md)、[失效结果](docs/TRAVEL_VALIDITY_RESULTS.md)。当前模型`calculations`仍不填未验证ETA。
- 16.22 潘森训练局的实际复盘、复跑命令及二进制阶段收尾见[结项报告](reports/replay_closeout_20261112.md)。先前的[四项操作单](docs/CURRENT_STAGE_EXPERIMENTS_20261101.txt)已归档。
- 更早命令及阶段细节保留在[整理前运行手册](docs/history/PROJECT_README_before_20261101.md)和各报告；历史命令可能依赖原机器素材，不作为公开启动流程。

## 7. 数据与验证边界

16.20.824.8524是主要游戏字段研究构建；16.21.829.9102仅容器恢复，游戏语义未适配。实际施法/冷却、完整连续背包、区域视野和可靠实局到达时间仍有缺口。身份已解、当时可知、进入模型、战术正确是不同验收层。

原始ROFL/视频/客户端、缓存、`data/private`及完整机器报告不公开。文档的私有路径仅供本机追溯。所有历史失败和未验收项保留在[STATUS](reports/STATUS.md)，不由测试数量或发布状态替代。
