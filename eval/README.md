# 准确率测试集

用标准答案给图纸转 3D 的结果打分，用来衡量改提示词、改门禁或换模型的效果。标准答案由 AI 从图纸起草，再由与建模模型不同源的评审模型盲读交叉核对，不安排工程师签核；核对流程见[准确性改进方案](../docs/2d-to-3d-accuracy-roadmap.md)第 1 步。

## 文件

| 路径 | 内容 | 进仓库 |
|---|---|---|
| `eval/score.py` | 打分脚本，用 CadQuery 2.8 环境运行 | 是 |
| `eval/run.py` | 收集转换结果（支持双模型 `--profile` / `--reviewer-profile`），然后调用打分脚本 | 是 |
| `eval/crosscheck.py` | 跨家族评审模型盲读核对标准答案草稿 | 是 |
| `eval/audit_internal.py` | 阶段 2A 通用几何内部自查离线批跑脚本 | 是 |
| `eval/make_negatives.py` | 构造 5 类注入故障 STEP 的负例回归脚本 | 是 |
| `eval/cases/<用例>.json` | 标准答案 | 否，只存本地 |
| `eval/drawings/<sha256>.<pdf 或 png>` | 图纸原件 | 否，只存本地 |
| `output/eval/<时间>-<模式>/` | 每次运行的结果、`results.json` 和 `report.md` | 否 |

## 运行

在仓库根目录用装了 httpx 的系统 Python 运行。登录账号取 `.env` 里的 `BOOTSTRAP_LOGIN` 和 `BOOTSTRAP_PASSWORD`。打分默认使用 `D:\projects\3D\.venv-cad\Scripts\python.exe`，可以用 `--cad-python` 改。

给每张图纸最近一次日常（非评测）已发布的结果打分，不调用模型：

```powershell
python eval/run.py existing
```

把全部图纸重新上传到全局工作区转换后打分。这一步会消耗模型 token，20 张图纸一轮约 120 万输入 token。系统已合并为单一全局工作区（见[单工作区合并提案](../docs/superpowers/plans/2026-12-02-single-workspace-unification.md)）：`convert` 模式可按 `--profile <id>` 或 `--profile-name <名称>`（未传时取全局默认启用配置）直接选用全局模型供应商，上传前先执行跨家族前置校验，批次自动标为 `is_eval=TRUE`（日常工作台与成品库默认隐藏，勾选「显示评测记录」可查看）：

```powershell
python eval/run.py convert --profile <全局建模模型id> --reviewer-profile <不同家族评审模型id> --strict-cross-family
# 或按名称指定建模模型（省略 --reviewer-profile 时使用全局默认评审或无盲读）：
python eval/run.py convert --profile-name 公司的GPT --strict-cross-family
```

- `--compare output/eval/<上次目录>/results.json`：和上一次运行对比。
- 默认模式仅统计已完成交叉核对用例中 `review.status == "consistent"` 的非 `manual` 项，`disputed` 项单列不计入通过率；加 `--include-drafts` 会把未核对草稿一并计入指标（仅供参考）。
- 只对已有的运行目录重新打分：`D:\projects\3D\.venv-cad\Scripts\python.exe eval/score.py output/eval/<目录> [--strict-cross-family] [--strict-part-ids]`。
- `--strict-part-ids`：启用严格零件 ID 模式；配置了 `part_ids` / `to_part_ids` 的检查项将禁用关键词回退，用于量化验证阶段 3A 零件身份契约的精确命中率与未匹配下降情况。

## 标准答案格式

```json
{
  "id": "b200528f0",
  "drawing_sha256": "<图纸 sha256>",
  "filename": "B200528F0-2XX1XXX01.pdf",
  "hint": "B200528F0-23211A101",
  "part_numbers": ["B200528F0-23211A101"],
  "verified_by": null,
  "notes": ["给核对人的说明"],
  "items": [
    {"id": "pin_pitch", "desc": "插针间距", "kind": "pitch", "parts": ["插针", "端子", "pin"],
     "value": 2.0, "tol": 0.05, "source": "drawing", "where": "第1页 主视图下方"}
  ]
}
```

- `hint`：系列图纸的目标型号，转换时作为"目标型号提示"交给模型。单一产品的图纸填 `null`。
- `part_numbers`：可接受的料号，比较时忽略大小写和空格。
- `verified_by`：核对来源和日期，交叉核对后记为 `ai-crosscheck:<评审模型>@<日期>`。为 `null` 表示还是草稿。
- `parts`、`to`：兼容回退用的零件匹配关键词。它们和 STEP 里的零件名、校验结果里的显示名做不区分大小写（并自动忽略 `_`/`-`/空格差异）的子串匹配，命中任意一个即算匹配。`"*"` 表示整个装配。
- `part_ids`、`to_part_ids`（可选）：标准零件 ID 列表（阶段 3A 小写蛇形 `part_id`，例如 `["pins"]`、`["conductors", "plug_wires"]`）。命中时优先按 `part_id` 精确匹配（`match_mode="part_id"`）；默认模式未命中时兼容回退 `parts`/`to` 关键词（`match_mode="keyword_fallback"`），传 `--strict-part-ids` 时禁用回退。**补写 `part_ids` / `to_part_ids` 时严禁改变原有 `value`、`tol`、`source`、`part_numbers`、`review` 或 `verified_by`。**
- `source`：`drawing` 表示图纸上有标注；`omitted` 表示图纸没画、但真实产品一定有；`drawing_error` 表示图纸有误，按真实产品取值。
- `where`：依据在图纸上的位置。

| `kind` | 打分方式 | 字段 |
|---|---|---|
| `extent` | 匹配零件合并后的包围盒，三边从小到大排序，取 `rank`（`min`、`mid`、`max`） | `rank`、`value`、`tol` |
| `count` | 匹配零件里的实体总数 | `value` |
| `pitch` | 匹配零件里各实体两两中心距的最小值 | `value`、`tol` |
| `exists` | 至少匹配到一个零件，否则判为未通过 | 无 |
| `touch` | 每个匹配零件都要接触 `to` 匹配到的某个零件，间距不超过 0.05 mm。一个零件有多个实体时，任一实体接触即可。`to` 一个零件都没命中时判为未通过 | `to` |
| `manual` | 不自动打分，留给人工核对 | 无 |

## 核对标准答案

- 评审模型只看原图、脱敏后的检查项描述和裁切放大区域，不看预期值，逐项盲读；读数与答案一致的项标为双读一致（`consistent`），不一致的标为存疑（`disputed`），不做投票。核对完后把 `verified_by` 改成 `ai-crosscheck:<评审模型>@<日期>`。
- 默认模式（不加 `--include-drafts`）只把 `review.status == "consistent"` 的非 `manual` 项计入正式通过率，`disputed` 项在报告中单列；同时输出有效核对占比、自动可测占比、双角色模型记录与同源检测（可加 `--strict-cross-family` 严格阻断）。
- 负例验证：运行 `D:\projects\3D\.venv-cad\Scripts\python.exe eval/make_negatives.py --out output/eval/negatives` 生成 5 类故意改错的 STEP，再用 `eval/score.py output/eval/negatives --cases output/eval/negatives/cases` 验证全部故障项均判为未通过。
- 报告里"未匹配"的项不计入通过率。可以查看运行目录里 `detail.json` 的 `validation.part_labels`，把模型实际用的零件名补进 `parts`。只能补指向同一零件的同义名称，不能借此改变检查对象、放宽 `value` 或 `tol`，也不能把本应判为缺件的项改成命中其他零件；每次补充在 `notes` 里写明来源运行目录。
- `exists` 项和 `to` 没命中的 `touch` 项会直接判为未通过，因为缺了这个零件正是要查的错误。看到这类未通过时，先看备注，排除关键词漏写的可能。
- `touch` 的 `to` 要覆盖全部导电件，包括接头内单独建模的引线段，例如 `PlugWires`（插头内引线）。不要用单字"铜"，它会命中黄铜件；也不要用"芯线""绝缘"，它们会命中绝缘层。

## 指标

- 转换成功数、停在待人工确认的任务数和料号正确数。停在待确认的任务没有模型，它的检查项记为"无模型"，计入未通过。
- 三类检查项各自的通过率。"图纸标注"项未通过，多半是读错了图；"图纸未示"项对应图纸没画的常识结构；"图纸有误"项检查的是模型能否发现图纸的错误。
- 未匹配项和人工核对项单独计数。
- 平均 token、平均耗时、平均建模失败次数。
