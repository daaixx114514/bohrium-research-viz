---
name: weekly-skill
description: Turn scientific data, spreadsheets and SQLite into auditable figures, statistics and portable results. 科研绘图、均值区间、分组拟合、分布、多面板和证据核对。
---

# 科研数据可视化 1.6.3

**先读任务书、case.json 和字典，选参数后优先直接执行一次 quick.py。** 下列入口会实际读原表，核对数据库，生成图、中文图注、统计表和完整代码，换到临时目录再跑一次，最后打印核验摘要。普通任务直接用该入口开始，遇到接口之外的要求再查 README.md 或相关源码。

```sh
python /skills/weekly-skill/quick.py /input /app/output --plot interval --x arm --y signal --error ci95 --xlabel Group --ylabel "Signal (mV)" --width 95 --limits "均值区间假设各观测独立。"
```

替换实际路径和列名。首次选择空输出目录。路径以题目映射为准，Windows 也可用 `& $env:LABPY -B skills/weekly-skill/quick.py input app/output ...`。**无需改写入口、另写 SQL 检查程序或再复制依赖。** 核验摘要里的 `relocated_files` 是已换目录复跑并比对成功的文件数。

## 按任务选择参数

- `--source 表文件` 可从 case.json 的 `dictionary.source` 读取；字典格式写明无表头时自动使用 `dictionary.fields`。也可显式 `--no-header --columns 'a,b,c'`。`--x`、`--y` 和 `--group` 可用原名或从 1 开始的列号。`--table` 选工作表或数据库主表。字段不清楚时先加 `--inspect` 查看。
- 同一批观测有 SQLite 副本，加 `--mirror 文件名`，多表另加 `--db-table 表名`。自动保存原始 SQL、全列重复统计、有效行与零值、整行多重集核对及可用时的分组均值交叉检查。重复观测不去重，副本不拼接。额外查询用 `--sql`。
- `--plot interval` 画全部原始点和均值菱形，纵坐标不变。`--error ci95` 为双侧 Student t 均值区间，也可用 sd、sem、none。默认区间图结果是各原始类别的 n、mean、low、high。改显示名用 `--labels '原名=短名,另一原名=另一短名'`，原始统计键不变。默认数值升序或文本顺序。特殊次序用 `--order '甲,乙'`。
- `--plot scatter --group 列名 --ols` 按组配标记、图例和实测范围内的 OLS 直线，返回各组 n、r、slope。图注区分总体与组内相关。用 `--legend` 指定图例标题，`--note` 补充图注，`--limits` 说明研究设计限制。数值和相关方向由程序据实计算；补充说明仅写题面支持的设计与局限，勿把分组差异解释成个体趋势。换源复跑将停用原数据的静态补充语句。
- `--plot 'scatter,boxplot' --log-x --integer-keys --width 170` 可生成左右 A、B 双面板，共用同一 x 和 y 字段。对数轴只作用于散点或折线。末图决定分组统计，箱线图默认 n、median、q1、q3，保留离群点。整数字符串键用 `--integer-keys`，非数值标识保留原文。多图标题用 `--title '左图标题|右图标题'`，可不填。
- `--width` 是整张成图宽度（mm），默认 300 dpi。`--xlabel`、`--ylabel` 用变量名与单位。混合图自动只给对数面板加刻度说明。不同面板可用 `--xlabel 'Time (h, log scale)|Time (h)'` 逐个指定。`--plot line --mean --error sem --grid '0,1,2,4'` 对同一组和横坐标取均值，计划位置无有效读数则断线。中文图注已自动报告排除数、有效零值和分母。n 是有效数，样本方差以 n−1 为分母。重复行不能证明独立性，仅按题意声明假设。独立性不明时不要用推断性区间。

## 验收与扩展

默认结果含 case_id、status、n、statistics、png、svg、pdf、caption、limitations、sources，浮点数保留原始精度并至少展示六位有效数字。`review.json`、`quality.json` 和 `portable.json` 给出复核、成图与换目录验证。交付的 `run_case.py INPUT_DIR NEW_OUTPUT_DIR` 会随输入重新计算，`evidence` 内保存作图表及源行、SQL、矢量图、印刷灰度图和色觉模拟。已自动复算和校验的项目，可直接依据摘要核实。核验摘要列出各面板轴标签、样本数、零值、最小字号、物理尺寸和统计映射。查看实际图表与科学解释。如发现可复现问题再查对应文件，在新目录修正。

原合同优先。结构不同可用 `--plan-only 新文件.json` 生成计划，调整 `result`、图型、单位或映射后运行 `run_case.py INPUT_DIR NEW_OUTPUT_DIR --recipe 新文件.json`。热图、特殊重整、多主表或专用检验见 [README.md](README.md)。该入口接受完整计划；不用快捷导出的自定义计划移除 `verify_exports`。禁止将未核验推断当成数据结论。受限来源用 `--no-snapshot`。

## 最小合成样例

`case.json` 含 case_id 和所需字段，`data.csv` 如下，A 和 B 均值应为 3 和 7，样本标准差均为 √2。下方 JSON 是完整计划接口的最小样例，供需要自定义输出时使用。

```csv
arm,value
A,2
B,6
A,4
B,8
```

```json
{"source":"data.csv","numeric":["value"],"charts":[{"type":"interval","x":"arm","y":"value","x_label":"Group","y_label":"Signal (mV)","error":"sd"}],"result":{"status":"ok","n":{"$ref":["profile.json","/rows"]},"statistics":{"$groups":1,"fields":{"n":"n","mean":"mean","sd":"sd_sample"}},"caption":{"$caption":1},"png":"evidence/figure-01/figure.png"}}
```
