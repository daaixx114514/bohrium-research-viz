# 可复核科研绘图 | Research Data Visualization

[**进入作品目录**](submission) · [使用指南](submission/SKILL.md) · [接口与依赖](submission/README.md) · [作品说明与版本对比](submission/SUBMISSION.md)

对科研 CSV 和静态 SQLite 快照完成数据核对、查询、统计、绘图和复核。先从源记录重算每组数值，再检查 SVG 中的实际位置。支持散点、折线、柱形、箱线、直方图及带有效样本量的相关热图。

## 五分钟复跑

需要 Python 3.10+，静态数据库需 SQLite 3.37+。在项目根目录运行以下命令。SciPy 用于均值的 t 置信区间。

```sh
python -m pip install "matplotlib>=3.6" "numpy>=1.23" "Pillow>=9.2" "scipy>=1.9"
python -m unittest discover -s tests -p "test*.py" -v
```

将以下合成数据保存为 `data.csv`。

```csv
day,signal
1,1
3,2
3,3
3,3
7,4
14,6
100,10
```

将以下计划保存为 `plan.json`。

```json
{
  "case_id": "synthetic-order",
  "source": "data.csv",
  "numeric": ["day","signal"],
  "charts": [
    {"type":"bar","x":"day","y":"signal","error":"sd","x_label":"Day","y_label":"Signal (mV)","title":"Signal by day"}
  ]
}
```

```sh
python submission/study.py plan.json --out evidence
```

查看 `evidence/figure-01/figure.png` 及 `verification.json`。示例横轴从 1 到 100 天递增，第 3 天的三条记录都保留，均值为 8/3 mV。若需改用其他数据，请同时调整计划里的字段、单位、分组与统计定义。使用新的输出目录即可重复运行。

## 离线复测

- [绘图接口与异常处理](tests/test_edges.py)
- [原始数据、SVG 坐标与统计量校验](tests/test_ultra.py)
- [双源比对、SQL、误差线、热图和交付检查](tests/test_workflow.py)

所有公开测试均以合成数据在临时目录运行。比赛作品位于 `submission/`。
