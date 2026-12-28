# CMG 2022 Research Harness

给 Codex 一个 CMG 工程目录或一份模型文件，就能从手头的资料开始核查井控、梳理算例或分析结果。v0.5.0 加入分档协作、批次恢复和跨求解器导出数据核查。

**[下载当前版本 ZIP](https://github.com/mochaccinowww-glitch/cmg2022-harness/archive/refs/heads/main.zip)**，完整解压，用 Codex 打开含 `AGENTS.md` 的文件夹。把工程路径发给它，或者直接附上文件，说出你想查什么。

> 我的工程在 `my-study`。帮我找出基准算例，核对注采井的实际控制方式，先别改模型。

> 看一下我附上的 DAT：生产井控制的是产油量还是产液量？如果有最低井底流压限制，也一起列出来。

有 DAT 时可以先读模型设置；要判断哪种控制实际生效，还需要对应的 OUT 或 SR3。换个会话说“继续”，agent 会从已保存的项目记录接着做。

## 用几名 Agent 合作

查一个参数或解释一段 DAT，主线程可以直接完成。多工况比较和机理分析默认使用标准档。可以直接在对话里指定档位。

> 经济档。只读核查这两组算例。请独立复算累计注气量，再请另一人检查提前见气能否用井控切换解释。先别重跑。

|模式|总人数上限，含主线程|适用任务|
|---|---:|---|
|经济档|4|一组对照、局部复核、算力或名额有限|
|标准档，默认|8|多工况比较、历史拟合核查和机理归因|
|高效率档|12|多个独立工况、模型审查和图表核对可同时开展|

三档都优先安排独立复算和反方审查。人数按可用名额和工作量缩减，也可明确指定总人数。实际派工由支持多 Agent 的客户端完成。Python 工具可以离线预览分工、核查派工记录和证据。GEM 运行另需明确授权、软件与许可，配套执行器按单项目串行运行。[分工、换档与验收](skills/cmg2022-harness/references/team.md)

## 先试一下

没有现成模型时，发一句“开始”，或在解压目录执行以下命令。离线示例使用 Python 3.10+ 标准库，数据均为手工构造。

```sh
python start.py
python team.py plan --tier economy
python team.py audit --project examples/audit --log review.json --final
python physics.py --project examples/audit --case export-a --compare export-b
```

第一条应得到三天累产油 12.6 m³。后面三条分别演示人员分配、审查记录回放和两份不同单位导出表的物衡核查。[审查范围与迁移条件](AUDIT.md)

**想在自己的项目里直接用？** 把解压包里的 `skills/cmg2022-harness` 文件夹复制到项目的 `.agents/skills/`，重新打开项目，输入 `$cmg2022-harness` 并附上任务即可。使用登记、批算和审查命令时，保留完整工具包。

要从头建模或组织成组计算，可以直接说：“根据现有分层和井位资料拟定地质方案，列出缺项，再设计两组可比的数值试验，先给我审阅。” 方案确定后可预览并串行运行已登记的 GEM 输入。[地质建模与试验设计](skills/cmg2022-harness/references/model-to-study.md) · [批次运行](BATCH.md)

[English](README.en.md) · [没有模型？试试离线示例](START_HERE.md) · [命令行与项目管理](ARCHITECTURE.md) · [MIT 许可证](LICENSE)
