# 可复核科研绘图 · 1.3

适用于可在内存中读取的 UTF-8 CSV 和静态 SQLite 快照。脚本可单机离线执行，采用 Matplotlib Agg。开始前读 [SKILL.md](SKILL.md) 中的最小示例。组内比较、数据库查询和多图组合可使用下列计划。

## 环境

Python 3.10+，读取数据库需 SQLite 3.37+。在本地新环境可运行 `python -m pip install "matplotlib>=3.6" "numpy>=1.23" "Pillow>=9.2"`。仅 `ci95` 需额外安装 `scipy>=1.9`。比赛环境优先检查预装库，无网时保留已完成的表和分析。中文标签需要覆盖所有符号的已安装字体，如 Noto Sans CJK SC。题意允许时可用准确的英文名与单位。缺字会报错。

## 批量计划

下例为合成格式示例。假设 `samples.csv` 含 `day,dose,signal,arm` 四列，同一批数据在 `samples.sqlite` 的 `measures` 表中。逐项替换为实际字段。没有副本、查询或拼图要求时删掉对应键。路径相对于计划文件或使用绝对路径。

```json
{
  "case_id": "sample-only",
  "source": "samples.csv",
  "numeric": ["day", "dose", "signal"],
  "mirror": {"source":"samples.sqlite","table":"measures"},
  "queries": [{
    "purpose":"Compare non-null measurements by day",
    "sql":"SELECT day, COUNT(signal) AS n, AVG(signal) AS mean_value FROM measures WHERE day >= ? GROUP BY day ORDER BY day",
    "params":[1]
  }],
  "charts": [
    {"type":"bar","x":"day","y":"signal","x_label":"Day","y_label":"Signal (mV)","title":"Daily response","error":"sd","width_mm":85},
    {"type":"scatter","x":"dose","y":"signal","group":"arm","x_label":"Dose (mg)","y_label":"Signal (mV)","title":"Response by arm","fit":"ols","width_mm":85}
  ],
  "panel_columns":2
}
```

从 Skill 所在目录执行 `python study.py plan.json --out evidence`。一张图对应 `figure-01`，后续按顺序编号。默认重复渲染并比对；指定 `--no-replay` 可保留数值和图元核验、跳过第二次渲染。每次用空目录，不改写原件。运行后在证据目录执行 `python code/study.py plan.json --out replay` 即可复跑。迁移环境需提供同字节源文件，在计划副本更新路径。

| 参数 | 约定 |
|---|---|
| `source` | 必填。CSV 可设单字符 `delimiter`。无表头时同时设 `"header":false` 及有序 `columns`。SQLite 多表时指定 `table`。`python audit.py file.sqlite` 查看实际表名 |
| `numeric` | 明确列出可按数值比较的字段。用于全表描述和双源比对，类别和 ID 保留文本。作图按图型另行确定所需数值列 |
| `mirror` | 可用同样的输入键，列名不同可加 `"map":{"主表字段":"副本字段"}`。完整行多重集对比，忽略行序、保留重复次数，数值按有限 binary64 精确相等，其他字段比较原文本。额外 ID、舍入差异、不同计量单位需先解释和对齐 |
| `queries` | 在 SQLite 主源上执行，主源为 CSV 时在 SQLite 副本上执行。每项一条由分析者编写的只读 SELECT 或 WITH，支持位置或命名参数。每次最多 10 万行、约 5000 万虚拟机指令。SQL 结果独立保存。要画查询子集，另建计划指向查询导出的 CSV，保留 SQL 及 JSON 中的 NULL |
| `charts` | 有序图表列表。仅需数据核对和 SQL 时可省略。单图用下表参数 |
| `panel_columns` | 2–10 张已通过的图可拼成 1–4 列、300 dpi 的 `panels.png`，按原物理尺寸排版，加面板字母和对应图注。总宽见 `run.json`，按目标栏宽倒推子图宽度。任一图失败则保留其他图，跳过拼图 |

## 单图参数

普通图指定 `type,x,y`，直方图仅设 `x`。可选 `group,x_label,y_label,title,width_mm,dpi`。建议在轴标题写单位。用 `group_label` 指定图例标题。标签含中文时自动生成中文图注，也可用 `language` 指定 `zh` 或 `en`。默认宽 90 mm，可选 55–330 mm。PNG 可选 300、450、600 dpi。SVG 保留活字，PDF 请求嵌入字体，程序检查字体流引用并排除 Type 3。正式投稿须按期刊要求复查实际字形和物理尺寸。

- `scatter` 记录各组 Pearson r 和同坐标重叠数。`"fit":"ols"` 拟合含截距的一元线性模型，输出斜率、截距和 R²，重复 x 可保留。常数 x 无直线，常数 y 的 R² 为空。
- `bar` 显示均值。`error` 默认 `sd`（样本标准差），也支持 `sem`（SD/√n）、`ci95`（t 分位数 × SEM）和 `none`。n=1 时不画误差。t 区间需有独立样本且均值的抽样分布假设合理。
- `boxplot` 使用第 7 型分位数，须按闭合的 1.5 IQR 界限，异常点保留。柱图与箱图的纯数值分类按数值排序，其他默认按文本。`"category_order":["control","low","high"]` 必须逐一包含有效类别。使用原标签字符串，保留有意义的前导零。
- `line` 按每组数值 x 排序，重复 x 先明确汇总规则。日期先转为有单位的经过时间并保留与原日期的映射。`histogram` 可设 `bins` 为 2–150 的整数，所有组共享箱界，左闭右开且末箱含最大值。
- `correlation` 使用 `{"type":"correlation","fields":["dose","signal"],"method":"spearman","labels":{"dose":"Dose","signal":"Signal"}}`。列出 2–14 个连续变量，可选 `pearson`（默认）或 `spearman`。逐对按完整记录计算，秩并列取均值，格内为系数和 n。NA 表示配对不足或至少一列为常数。色标固定为 −1 至 +1。可设 `title,width_mm,dpi`，不使用普通图的 x/y/group。

## 输出与排错

- `profile.json`、`issues.json`、`source.json` 保留列级样本量、零值、分位数、异常原值、重复计数、原始行范围或 SQL 排序。行号从 1 开始。空白和 SQL NULL 视为缺失。其他特殊码需按字典预处理。清洗过程应另存源行、原始值、规则和处理结果。
- `comparison.json` 列出两侧额外记录数和最多 5 个差异样本。`query-XX` 保存 SQL、参数、CSV 与保留 NULL 的 JSON。`figure-XX` 保存 `plot-data.csv`、`metrics.json`、图件、`report.md`、`manifest.json` 和 `verification.json`。普通图另有 `excluded.csv`。热图保留测量列与源序号，按每对列的非空交集复算。
- `run.json` 中 `partial` 表示阶段失败。先查 `errors` 再读对应阶段信息，修正后用新目录复跑。已有成功图仍可使用。`inventory.json` 记录证据哈希，补写正文请另存。`proof.png` 左侧为灰度，右侧为 [Machado 等的绿色盲模拟](https://www.inf.ufrgs.br/~oliveira/pubs_files/CVD_Simulation/CVD_Simulation.html)，用于目视检查。模拟不能保证所有读者均可辨识。
- `deliver.py CASE RESULT [--evidence DIR] [--file RELATIVE_PATH]` 只检查已有结果，支持字段列表、字段类型映射及常见 JSON Schema 的 required、properties、items、type、enum。退出码 0 代表已识别项通过，1 需另行复核，2 表示已识别项失败。部分文件字段会自动扫描，其他路径可重复传 `--file`。另查题面中的条件、嵌套引用和科学含义。
- 兼容单图模式，用 `chart` 对象替代 `charts` 列表，不含批处理键，运行 `python analyze.py spec.json --out single` 与 `python verify.py spec.json single --replay`。相关热图需用批量入口。重复渲染要求相同库、字体与环境。SVG 逐点误差上限 0.01 pt，普通刻度核对坐标，科学计数偏移轴另用复渲染比对。
