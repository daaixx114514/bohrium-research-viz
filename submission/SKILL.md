---
name: weekly-skill
description: Turn research CSV tables or static SQLite snapshots into checked scientific figures and reproducible analyses. 用于科研数据清洗、实际 SQL 查询、统计比较、图表选型、发表级导出和图元复算。适用于已有数据和明确问题的任务。
---

# 从科研数据到可复核的图件

优先满足实际题目。先交付能回答核心问题的一张图、关键数字和可打开的结果，再按剩余要求补图。所有脚本均在本文件同目录。完整接口、异常处理和组合案例在 [README.md](README.md)。

## 1. 确认问题和数据

在比赛环境读 `/input/case.json`、实际 `task.md`、数据字典和原始文件。以 `case_id` 和 `output_contract` 为准，列出每个问题、分析单位、过滤条件、分母、必需图表和结果字段。查看表头、单位、类别编码及缺失约定，记录源文件位置。SQLite 可先运行 `python /skills/weekly-skill/audit.py /input/实际文件.sqlite` 查看表和主键。

- 原始数据只读。在 `/app/work` 写分析计划和专用代码，最终产物放 `/app/output`。若给出 CSV 和数据库，按题意选主源，用 `mirror` 比对完整记录和重复次数，核对差异后再下结论。
- 有效零、未测、未检出和错误不能混用。先查重复记录代表独立测量还是重复导入，默认保留。特殊缺失码、单位换算、连接、宽转长或复杂筛选要先用专用代码处理，输出原值、源行标识、逐项规则和前后计数，再分析派生表。需要 SQL 时在原始数据库实际运行，保留查询、参数、键关系、NULL 和排序规则。
- Concrete 注意零剂量、龄期顺序、配比及强度单位，不把不同配方当作同一试件追踪。Iris 按实际变体和字典区分花瓣与花萼，避免用库内置版本替代。Wine 先确认首列是否为类别，排除编号和标签后再分析连续测量。上述提示以实际材料为准。

## 2. 按问题选图

| 需要说明什么 | 推荐配置 | 出图后看什么 |
|---|---|---|
| 两个测量量之间的关系 | `scatter`，有分组就用 `group`，需要线性描述时设 `fit:"ols"` | 查看重叠、离群点、组内和合并趋势是否不同。拟合只覆盖实际 x 范围 |
| 分布、组间离散程度 | `boxplot` 或共享箱界的 `histogram` | 写清有效 n、分位数、须和离群点；小样本优先补原始点 |
| 均值及不确定性 | `bar` 选 `error` 为 `sd`、`sem`、`ci95` 或 `none` | 均值柱保留零基线。按题意和独立性决定误差，不把 SD 当成置信区间 |
| 有序趋势 | `line`；每组每个 x 先按题意汇总 | 同一个 x 的重复测量不能随意连线。类别顺序可用 `category_order` 指定 |
| 多个连续指标的关联 | `correlation`，选 Pearson 或 Spearman | 每格显示系数和配对 n，常数列显示 NA。不同单位分面，不把相关解释为因果 |

说明所选图型与问题的关系。任务要求配对检验、模型诊断、不等宽分箱、对数轴或其他专门图型时，按题意写并执行专用脚本，保留可复跑代码、绘图表和独立核对。不要自动添加显著性标记。

## 3. 最小调用

合成示例，仅演示接口。将下列两段分别保存为 `/app/work/demo.csv` 和 `/app/work/plan.json`。

```csv
time_s,signal_mV
0,2
1,4
```

```json
{"case_id":"demo","source":"demo.csv","numeric":["time_s","signal_mV"],"charts":[{"type":"scatter","x":"time_s","y":"signal_mV","x_label":"Time (s)","y_label":"Signal (mV)","title":"Signal vs time"}]}
```

```sh
python /skills/weekly-skill/study.py /app/work/plan.json --out /app/output/evidence
```

示例中 `figure-01/figure.svg` 含 (0,2)、(1,4) 两点。`evidence` 同时保存 PNG、PDF、校样、图注、统计量、绘图数据、核验、源码和复跑命令。真实任务替换所有示例值、单位和路径。每次选择新的空目录。先读 `run.json` 查看失败阶段，部分结果仍可用。若任务规定文件名、布局或格式，按要求从已核验产物另存，保留对应关系。

## 4. 交付前核对

对照 [RESULT-CHECKLIST.md](RESULT-CHECKLIST.md) 核实数字、结论和成图。独立复算一个代表性数字，给出公式、原始行或查询、实算值与容差。检查 `figure.png`、灰阶和色觉模拟 `proof.png`，尤其确认图例、单位、标签、遮挡及栏宽。按实际任务语言写可独立阅读的图注，正式交付包含结果解释、异常影响和局限。

按原契约逐字段写 `/app/output/result.json`，带真实 `case_id`。`run.json` 和 `metrics.json` 只是证据。不得虚构缺失结论、增益或得分。最后执行

```sh
python /skills/weekly-skill/deliver.py /input/case.json /app/output/result.json --evidence /app/output/evidence
```

按 `errors` 修复，按 `review` 逐条人工核对未识别约束。只在使用批量工具时传 `--evidence`。保留题目要求的原始字段、层级和类型，确认所有引用文件可打开。
