# 可复核科研绘图 · 1.6.3

适用于可在内存中读取的 UTF-8 分隔表、矩形 Excel 工作表和 SQLite 静态快照。先按 [SKILL.md](SKILL.md) 的四行示例运行。原表、数据字典和问题共同决定分析口径。本版沿用 1.4.2 的单图接口，增加均值区间与原始观测同图显示、矢量拼版、统计映射和一条命令复跑交付目录。

## 快捷入口

quick.py 根据实际输入、选定列和出版规格生成 recipe.json，调用 run_case.py。参数与字段名见 SKILL.md。成品默认按任务入口复算一次，依赖 PyMuPDF 读取 PDF 字号，无法确认时标为待复核。完整计划模式保留全部既有接口。SQL 单独按原始表核对计数，在数值类型满足条件时核实分组均值；原始组、测量或散点横坐标为 NULL 时按绘图口径排除。无效数值或分组分母不一致时需复核。中文图注报告原始行数、排除行数及实际保留的零值。标签不是测量，不能据此改变样本单位。--stats 用逗号指定统计项（如 n,mean,sd），--language en 可改用英文，混合面板独立轴标以 | 分隔，--delimiter tab 读取制表符文件。

快捷计划的 `text_sources` 记录原表和副本的 SHA-256。更换任一输入的字节后，复跑自动重建图注和方法限制，停用原有 `--note` 与 `--limits` 文字，避免方向和数字沿用旧数据。`review.json` 中的 `commentary_scope` 标明本次状态。数据只是重新保存、统计内容没变时也会触发；核实后可重新运行快捷命令并传入适用的说明。该保护只适用于快捷计划的 caption 和 limitations，不能判断自定义文本的科学含义。单独更换字典、单位或研究问题时，应重新审题生成计划。

## 核对记录数

分组图中 n 是有效观测数。`profile.json` 中 `distinct_rows` 表示完整记录去重后的不同取值数量，`duplicate_groups` 是出现超过一次的组数，`rows_in_duplicate_groups` 是这些组的全部行数，`duplicate_rows_retained` 是超过每组第一行的额外行数。默认保留所有行。SQLite 主表与镜像分别将独立执行的全列分组 SQL、参数、结果及核对摘要保存在 `sql-primary`、`sql-mirror`。实际字段名用表别名限定，保留原始尾空格。程序检查手写 SQL 双引号中与表字段仅首尾空白不同的标识符。不要依赖自动检查识别所有拼写错误。SQL 比较原始值，主源读取时空白可能已归入缺失，数字文本、NULL 和空串的差异须结合字典解释。

## 需要完整交付时

`python run_case.py INPUT_DIR NEW_OUTPUT_DIR --recipe recipe.json` 读取输入目录下的 case.json 以及配方指定的材料。配方使用下述批量计划的字段，另加 `result` 对象。源文件路径相对 INPUT_DIR，目标目录须为空。成品目录内保存同名入口及配方。复跑命令 `python run_case.py INPUT_DIR NEW_OUTPUT_DIR` 使用新的原始材料，重新执行 SQL、分析和绘图，生成新的 result.json 和复核记录。`python run_case.py INPUT_DIR . --check` 在原成品目录运行，检查输入指纹、证据清单、已声明映射、文件引用与可识别的字段限制。退出码 0 表示已识别项目通过，1 表示需人工复核，2 表示失败。

- `result` 的键由题目决定。除自动写入的 `case_id` 外，自行逐项对照原合同。`{"$ref":["query-01/result-set.json","/records/0/1"]}` 引用第一条 SQL 返回的首行第二列。`{"$ref":["figure-01/metrics.json","/pooled/pearson_r"]}` 读取带分组散点图的全样本相关。JSON 指针中字段名的斜线写为 `~1`，波浪号写为 `~0`。
- `{"$groups":2,"fields":{"n":"n","q1":"box/q1","median":"median","q3":"box/q3"}}` 按第二张箱线图各类别取值。原始分组键默认保留。仅当任务要求整数形式时可设 `{"$groups":2,"keys":"integer","fields":{"n":"n","median":"median","q1":"box/q1","q3":"box/q3"}}`，将 `28.0` 映射为 `28`。非整数、前导零编号和键冲突均拒绝，原始指标与 SQL 字段不改写。点估计图、柱图可用 `n,mean,sd_sample,low,high,error_half_width`，后两端是所选误差定义下的端点，只有 `ci95` 是 t 置信区间。`{"$groups":1,"fields":{"n":"n","r":"pearson_r","slope":"ols/slope"}}` 读取第一张散点图各组指标，图须指定 `fit`。若量无法定义或缺少完整分组，不可填零，按实际题意报告。
- 图注可以用 `{"$text":["有效样本共 ",{"$ref":["figure-01/metrics.json","/included_rows"]}," 条。",{"$caption":1}]}` 插入标量，复跑时更新数值。浮点数展示七位有效数字，完整值保留在证据中。直接引用 `{"$caption":1}` 或 `{"$caption":"panels"}`，既可独立用也可置于数组。生成的图注说明画法，结论、不可推断的内容、口径假设和数据来源还需按实际问题提供。程序不更新写死的文本、文字中的数字或外部修改。若需复杂推导、过滤、连接或动态结论，建议在最终交付的自有入口中导入本套模块，保留专用处理并随输入复算。
- 若阶段失败，先看 `evidence/run.json` 中具体异常。无法生成所选字段时保存部分结果，不可把该次标为全部完成。自动生成的证据文件在 `evidence`，另附文字和额外代码请放在其外。`--check` 不重新执行绘图，发布前应从新目录再跑一次。保留相同环境可以比较字节，跨环境至少复核统计量、语义与坐标。
- `interval` 按类别展示点、菱形均值和误差线。相同 y 值会左右铺开，纵坐标不变，极密数据仍需检查重叠。`category_labels` 一一映射类别显示名，例如 `{"long-A":"A","long-B":"B"}`，指标和来源表继续使用原始键。分组颜色、点形和线型见 analyze.py。
- 拼版按最终成图宽度计算各图栏宽。计划顶层设 `panel_columns`、`panel_width_mm`，可设 `panel_dpi`。外侧和栏间各留 2 mm，单格宽 55–330 mm，子图宽度和 dpi 由拼版接管。各图先逐项验证，再通过原 PDF 页面和带独立 ID 的 SVG 图元拼版。PNG 从最终 PDF 渲染。PDF 文字小于 7 pt 会停止拼版。宽度不足时减少列数或缩短标签，保留单位和必要含义。热图连续色标可能含位图，不能仅凭扩展名承诺纯矢量。单图和指定宽度的拼版均保留原分辨率灰度图及色觉模拟校样。
- 依赖增补为 `PyMuPDF>=1.23`，仅指定总宽的多面板输出需要它。字体、Python 和绘图库版本变更后应复跑最小示例与真实材料。

## 环境

Python 3.10+，读取数据库需 SQLite 3.37+。在本地新环境可运行 `python -m pip install "matplotlib>=3.6" "numpy>=1.23" "Pillow>=9.2"`。读取 XLS 需 `xlrd>=2.0.1`，XLSX 需 `openpyxl>=3.0`。`ci95` 需额外安装 `scipy>=1.9`。比赛环境优先检查预装库，无网时保留已完成的表和分析。中文标签需要覆盖所有符号的已安装字体，如 Noto Sans CJK SC。题意允许时可用准确的英文名与单位。缺字会报错。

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

从 Skill 所在目录执行 `python study.py plan.json --out evidence`。一张图对应 `figure-01`，后续按顺序编号。默认重复渲染并比对；指定 `--no-replay` 可保留数值和图元核验、跳过第二次渲染。每次用空目录，不改写原件。运行后在证据目录执行 `python code/study.py plan.json --out replay` 即可复跑。默认复制原始输入至 `inputs`，保存相对路径，整个目录可搬移。原始数据不允许随结果交付时设置 `"snapshot":false`，复跑需自行提供同字节原件。

| 参数 | 约定 |
|---|---|
| `source` | 必填。CSV 可设单字符 `delimiter`。无表头时同时设 `"header":false` 及有序 `columns`。Excel 用 `table` 指定工作表，第一行默认是表头。旧 XLS 读取文件已保存的值，不重算公式。XLSX 公式、日期及错误单元格先按字典核实和转存。SQLite 多表时指定 `table`。`python audit.py file.sqlite` 查看实际表名 |
| `numeric` | 明确列出可按数值比较的字段。用于全表描述和双源比对，类别和 ID 保留文本。作图按图型另行确定所需数值列 |
| `mirror` | 可用同样的输入键，列名不同可加 `"map":{"主表字段":"副本字段"}`。完整行多重集对比，忽略行序、保留重复次数，数值按有限 binary64 精确相等，其他字段比较原文本。额外 ID、舍入差异、不同计量单位需先解释和对齐 |
| `queries` | 在 SQLite 主源上执行，主源为 CSV 时在 SQLite 副本上执行。每项一条由分析者编写的只读 SELECT 或 WITH，支持位置或命名参数。每次最多 10 万行、约 5000 万虚拟机指令。SQL 结果独立保存。用单图 `"query":1` 选择第一条 SQL 结果作为数据源。SQL 需显式排序。空字符串和 NULL 无法在 CSV 中区分，先显式编码。若画已聚合的数值，图中 n 指汇总行数，图注需另报原始观察数，且不得重复估算误差 |
| `charts` | 有序图表列表。仅需数据核对和 SQL 时可省略。单图用下表参数 |
| `panel_columns` | 2–10 张已通过的图可拼成 1–4 列、300 dpi 的 `panels.png`，按原物理尺寸排版，加面板字母和对应图注。总宽见 `run.json`，按目标栏宽倒推子图宽度。任一图失败则保留其他图，跳过拼图 |

## 单图参数

普通图指定 `type,x,y`，直方图仅设 `x`。可选 `group,x_label,y_label,title,width_mm,dpi`。建议在轴标题写单位。用 `group_label` 指定图例标题。标签含中文时自动生成中文图注，也可用 `language` 指定 `zh` 或 `en`。默认宽 90 mm，可选 55–330 mm。PNG 可选 300、450、600 dpi。SVG 保留活字，PDF 请求嵌入字体，程序检查字体流引用并排除 Type 3。正式投稿须按期刊要求复查实际字形和物理尺寸。

- `scatter` 记录各组 Pearson r 和同坐标重叠数。`"fit":"ols"` 拟合含截距的一元线性模型，输出斜率、截距和 R²，重复 x 可保留。常数 x 无直线，常数 y 的 R² 为空。
- `bar` 显示均值。`error` 默认 `sd`（样本标准差），也支持 `sem`（SD/√n）、`ci95`（t 分位数 × SEM）和 `none`。n=1 时不画误差。t 区间需有独立样本且均值的抽样分布假设合理。
- `boxplot` 使用第 7 型分位数，须按闭合的 1.5 IQR 界限，异常点保留。柱图与箱图的纯数值分类按数值排序，其他默认按文本。`"category_order":["control","low","high"]` 必须逐一包含有效类别。使用原标签字符串，保留有意义的前导零。
- `line` 按数值 x 排序。默认每组每个 x 只接收一个有效 y。重复测量经确认可设 `"aggregate":"mean","error":"sd"`，也可选 `sem`、`ci95` 或 `none`（默认）。`x_grid` 可列出所有计划横坐标，缺整行也会断线。未指定时只对当前组原表中 x 存在而 y 全缺的位置断线。均值和误差在原始尺度上算，`pearson_r` 是所有有效原始行的描述性相关。日期先转为有单位的经过时间并保留与原日期的映射。`histogram` 可设 `bins` 为 2–150 的整数，所有组共享箱界，左闭右开且末箱含最大值。
- `correlation` 使用 `{"type":"correlation","fields":["dose","signal"],"method":"spearman","labels":{"dose":"Dose","signal":"Signal"}}`。列出 2–14 个连续变量，可选 `pearson`（默认）或 `spearman`。逐对按完整记录计算，秩并列取均值，格内为系数和 n。NA 表示配对不足或至少一列为常数。色标固定为 −1 至 +1。可设 `title,width_mm,dpi`，不使用普通图的 x/y/group。

- `group_order` 可指定完整的有效系列顺序。全为数值的组名默认按数值排，其他按文本排。散点和折线的图例标记与点在 SVG 中逐组核对。`xscale` 和 `yscale` 可设为 `linear` 或 `log`，后者限散点和折线。拒绝非正观测、跨零区间以及未指定变换模型的对数轴拟合。

## 数值核对

在 `links.json` 中给出结果 JSON 指针和来源。以 SKILL.md 的示例为例，假如要核对有效读数数目及保留两位小数的首点标准差，映射可写为

```json
{"/n":["figure-01/metrics.json","/included_rows"],"/first_sd":["figure-01/metrics.json","/groups/All/points/0/sd",2]}
```

来源若为字符串数组，可在完整计划中指定 `{"$sources":true}`。自动清单从实际输入和生成文件建立。`deliver.py` 还检查正文中形如 `evidence/query-01/` 的本地引用。支持标准生成路径，不解析任意自然语言、外部网页或含空格的文件名。

使用 `deliver.py CASE RESULT --evidence DIR --links links.json`，相对路径以证据目录为根，列表索引从 0 开始。可引用 `profile.json`、图件指标、`query-01/result-set.json` 等清单内的 JSON。第三项可省，提供时按 Python round 保留 0 至 15 位小数。整数计数精确比较，浮点参考值用 1e-12 相对容差。链接仅核对所列字段，来源是否对应问题、未列出的数字和结论需另读原始资料复算。

## 输出与排错

- `profile.json`、`issues.json`、`source.json` 保留列级样本量、零值、分位数、异常原值、重复计数、原始行范围或 SQL 排序。行号从 1 开始。空白和 SQL NULL 视为缺失。其他特殊码需按字典预处理。清洗过程应另存源行、原始值、规则和处理结果。
- `comparison.json` 列出两侧额外记录数和最多 5 个差异样本。`query-XX` 保存 SQL、参数、CSV 与保留 NULL 的 JSON。`figure-XX` 保存 `plot-data.csv`、`metrics.json`、图件、`report.md`、`manifest.json` 和 `verification.json`。普通图另有 `excluded.csv`。热图保留测量列与源序号，按每对列的非空交集复算。
- `run.json` 中 `partial` 表示阶段失败。先查 `errors` 再读对应阶段信息，修正后用新目录复跑。已有成功图仍可使用。`inventory.json` 记录证据哈希，补写正文请另存。`proof.png` 左侧为灰度，右侧为 [Machado 等的绿色盲模拟](https://www.inf.ufrgs.br/~oliveira/pubs_files/CVD_Simulation/CVD_Simulation.html)，用于目视检查。模拟不能保证所有读者均可辨识。
- `deliver.py CASE RESULT [--evidence DIR] [--file RELATIVE_PATH] [--save REVIEW.json]` 只检查已有结果，支持字段列表、字段类型映射及常见 JSON Schema 的 required、properties、items、type、enum。退出码 0 代表已识别项通过，1 需另行复核，2 表示已识别项失败。部分文件字段会自动扫描，其他路径可重复传 `--file`。另查题面中的条件、嵌套引用和科学含义。
- 兼容单图模式，用 `chart` 对象替代 `charts` 列表，不含批处理键，运行 `python analyze.py spec.json --out single` 与 `python verify.py spec.json single --replay`。相关热图需用批量入口。重复渲染要求相同库、字体与环境。SVG 逐点误差上限 0.01 pt，普通刻度核对坐标，科学计数偏移轴另用复渲染比对。
