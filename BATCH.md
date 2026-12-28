# 从已审阅的算例清单启动 GEM

需要 Python 3.10+。预览可离线进行，正式求解需本机正版 GEM 和可用许可。以下 ID 为虚构示例。工具默认串行，每次仅启动一个求解进程。

1. 在研究目录分别登记两个**仅含输入**的算例，例如 base-on 和 base-off。入口 DAT 位于各自算例根目录，随包放齐相对路径依赖；把设计和拟比较的量记入 STUDY.md。读过用户提供的 DAT 不能视为用户已同意运行。旧研究的已登记完整运行结果可用于分析；运行器使用独立登记的输入副本。
2. 先逐项复查 DAT/INCLUDE、restart、输入输出重定向和绝对路径，确保求解器只读已批准的依赖、只向新工作目录写结果。CLI 核对登记集与文件哈希，不解析整个 GEM 语言，也不是文件系统沙箱。未核实来源的输入先只读审阅。
3. 在 study/batch.json 写下执行顺序：

```json
{"cases": ["base-on", "base-off"]}
```

4. 离线检查和打印顺序：

```sh
python batch.py --project study --plan study/batch.json
```

5. 研究者已同意这批算例、时长和许可用量，且同配置短试已验证后，将环境变量 CMG_GEM_EXE 指向本地已验证的 GEM 可执行文件，再执行：

```sh
python batch.py --project study --plan study/batch.json --execute --attempt trial-01
```

可在正式执行时附上 `--expect-inputs` 和预览返回的 `inputs_sha256`，把执行绑定到已审阅的计划原始字节、全部输入登记指纹和重试来源。只比对计划原文可用 `--expect-plan` 与 `plan_sha256`。

运行器为每案复制已登记的输入，核对副本指纹，在 study/runs/trial-01 下保留批次清单、执行程序指纹、启动参数、控制台记录、结果大小及哈希。非零退出或缺少非空同名 OUT/SR3 会停止后续作业。中途变更物性或制度应另立算例 ID。运行不会自动把新案选为基准。

6. awaiting_native_review 表示文件已产生，仍需打开原生输出核对末日、警告、关键组分物衡、实达井控及研究响应；退出码为零也可能提前终止。将已核实的结论、未决问题与证据路径通过 checkpoint 写回研究主题。

**发布范围。** runs/ 中可能包含本机软件路径和工程资料，应存放在私有研究目录。公开模板和测试只使用虚构标识及人工夹具。仅分享有权公开的脚本、抽象流程与脱敏材料。

## 中断后从哪里接手

同一项目的所有 attempt 共用 `runs/.active.json`。运行锁记录协调进程 ID、时间、计划和输入指纹。一个进程持锁期间，另一进程即使换了 attempt 也无法提交。不要同时从外部 Launcher 提交同一工况。

```sh
python batch.py --project study --inspect trial-01
python batch.py --project study --plan study/remaining.json --retry-from trial-01
```

第一条只读核查。第二条预览剩余清单，例如只剩 base-off 时，remaining.json 写作 `{"cases":["base-off"]}`。执行前核对以下状态。

|状态|下一步|
|---|---|
|awaiting_native_review|输出已保存且指纹可核对，进入原生验收。|
|failed|保留失败记录，排除原因后才能按授权重试。|
|not_started|没有启动记录，可列入剩余清单。|
|unknown_after_launch|存在启动记录而缺结束回执。先核查求解器进程和原生输出。|
|legacy_review_required|旧记录缺输出指纹，另行核对原件。|

只有确认前一作业已结束、许可已释放、无人再写入此目录后，才可将残留的 `.active.json` 另存为有日期的故障记录并移出锁位置。遇到未决启动记录时，先依据真实日志判定并归档，原回执留存，另拟经审阅的剩余批次。不要推定中断的算例已经失败。

已批准的重试在预览命令后加 `--execute --attempt trial-02 --expect-inputs <预览的指纹>`。检查 `retried_by`，每个原算例只能由一个直接后继接手。后继再次失败时，从该后继编号继续。旧批次保留以备追溯。运行器的重试从登记入口启动。需要从模拟器重启文件续算时，另行准备与验证重启依赖、日程及累计量衔接。
