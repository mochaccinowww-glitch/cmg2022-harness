# CMG 2022 Research Harness

[Download the current ZIP](https://github.com/mochaccinowww-glitch/cmg2022-harness/archive/refs/heads/main.zip), extract it and open the folder containing `AGENTS.md` in Codex. Give it a CMG project path or attach a model file.

> Read the attached DAT. Does the producer target oil or total liquid? List the BHP limits and leave the model unchanged.

A DAT describes requested controls. Supply the matching OUT or SR3 to check which control actually operated. For use in another project, copy `skills/cmg2022-harness` into its `.agents/skills/` folder and reopen the project. The full bundle includes the Python CLI for saving and resuming study context.

## Choose a review team

For a single lookup, use the lead agent. For multi-case work choose economy (up to 4 people), standard (8, default), high (12), or an explicit total including the lead. Reserve two distinct identities for an independent recalculation and a challenge review. The host dispatches agents subject to its own limits. The CLI previews assignments and checks recorded events. Changing the team size grants no simulator permissions.

> Use economy mode. Check two runs against the actual well controls. Have one reviewer recalculate the injection volumes and a second reviewer investigate alternative explanations. Use existing files only.

Offline checks use the Python 3.10+ standard library. The review log and exports are synthetic.

```sh
python start.py
python team.py plan --tier standard --children 3
python team.py audit --project examples/audit --log review.json --final
python physics.py --project examples/audit --case export-a --compare export-b
```

The first example yields 12.6 m³. The mapped exports use different time, pressure, rate and mass units. They represent 55 kg of net component accumulation. Use one validated measurement mapping per solver. Real solver equivalence requires native case testing.

For geological model construction and experimental design, consult the [workflow](skills/cmg2022-harness/references/model-to-study.md). Preview a GEM input manifest with `python batch.py --project study --plan study/batch.json`. Licensed execution is opt-in. Inspect interrupted work before resubmitting. [Batch recovery](BATCH.md) · [Team modes](skills/cmg2022-harness/references/team.md) · [Verification boundaries](AUDIT.md)

[中文](README.md) · [Offline example](examples/starter/HANDOFF.md) · [Project management](ARCHITECTURE.md) · [MIT license](LICENSE)
