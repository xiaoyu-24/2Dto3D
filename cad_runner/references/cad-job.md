# 从同一份实体交付 STEP 和离线 HTML

使用装有 `cadquery==2.8.0` 的 Python。本机可使用 `D:\projects\3D\.venv-cad\Scripts\python.exe`；其他环境在自己的虚拟环境中执行 `python -m pip install cadquery==2.8.0`。查看生成的 HTML 只需支持 WebGL 的浏览器。

下面是完整的 `plate.py`。`build()` 按图纸尺寸生成装配。`checks(parts)` 接收从成品 STEP 重新读入、已放在装配坐标系中的形体，返回项目名、标注值、几何测量值和数值比较阈值。阈值用于验证导出，制造公差以图纸标注为准。

```python
import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Surface

PRODUCT = "Plate-40x24"
TITLE = "单孔安装板"
SOURCE = "安装板图 · 第 1 页 · mm"
EXPECTED_SOLIDS = 1
LABELS = {"Plate": "安装板"}


def build():
    plate = (cq.Workplane("XY").box(40, 24, 6, centered=(True, True, False))
             .faces(">Z").workplane().hole(8))
    assembly = cq.Assembly(name=PRODUCT)
    assembly.add(plate, name="Plate", color=cq.Color(0.52, 0.61, 0.62))
    return assembly


def checks(parts):
    plate = parts["Plate"]
    box = plate.BoundingBox()
    yield "长度 (mm)", 40, box.xlen, 0.001
    yield "宽度 (mm)", 24, box.ylen, 0.001
    yield "厚度 (mm)", 6, box.zlen, 0.001
    (wall,) = [face for face in plate.Faces() if face.geomType() == "CYLINDER"]
    yield "中心孔直径 (mm)", 8, 2 * BRepAdaptor_Surface(wall.wrapped).Cylinder().Radius(), 0.001
```

```powershell
$cadPython = 'D:\projects\3D\.venv-cad\Scripts\python.exe'
$builder = Join-Path $env:USERPROFILE '.codex\skills\drawing-to-html\scripts\build_cad.py'
& $cadPython -X utf8 $builder .\jobs\plate.py .\output\plate-v1
```

该命令在新的目录中生成 `Plate-40x24.step`、`Plate-40x24.html` 和 `validation.json`。修改模型后可选新的版本目录，保留原交付。网页内嵌部件网格、查看器、尺寸和试建说明，可以单独分享。

装配中每个部件使用有意义且唯一的 ASCII 标识，例如 `Shell`、`Pin1`。中文标题和部件名称写进 `TITLE` 和 `LABELS`。嵌套装配用相对根节点的路径如 `Drive/Gear` 匹配 `checks` 和 `LABELS`。每个部件的装配位置用 `cq.Location` 指定。已有 STEP 装配可用 `cq.Assembly.load` 读取并复用部件及其位置，单件可用 `cq.importers.importStep` 读取后加入装配。

`EXPECTED_SOLIDS` 来自图纸或已确认的零件清单。选择能够识别错误型号和主要几何的尺寸，例如孔径、齿数、轴距或相对位置，并从回读形体上实际测量。未标注的尺寸、简化牙型或螺母移开展示等约定写进可选的 `NOTES` 字符串列表。需要让某一端面朝向读者时，用不平行的方向向量 `EYE`、`UP` 指定初始视角。

可选 `MATERIALS` 字典为各部件显式指定 PBR 材质预设（`metal_nickel` / `metal_gold` / `metal_copper` / `metal_tin` / `metal_dark` / `plastic_dark` / `plastic_color` / `cable_jacket` / `rubber`）；未指定时查看器将自动按部件名称与颜色区分材质质感。对于超长线束，须始终按图纸 1:1 真实全长连续建模（严禁在建模阶段截短或断开），并通过 `HARNESS` 字典声明 `omit` 省略区间、`break_style`（默认 `"continuous"` 连续不断开；仅图纸本身画了断线符号时设为 `"broken"`）、`cable_parts`、`length_check`、`diameter_check` 与端面特写 `views`，使 HTML 界面默认提供中段省略总览并通过底部「省略」按钮一键切换 1:1 真实全长与端部特写；线缆的外被（须掏空成环形管）、屏蔽层、填充与各色芯线须全长同轴贯通并全部列入 `cable_parts`（`HARNESS` 模式允许最多 48 个部件），严禁只做单端贴片。同时构建脚本将执行物理合理性校验，拦截悬空孤立部件及未掏空内腔导致的严重实体互穿。
