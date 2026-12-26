# Ifwood · 若木作者手册

若木采用 Proof-Carrying Worldbuilding（PCW）的方法。下文的命令均使用 `pcw`。

若木当前处理静态的部分知识世界，以及布尔状态、行动和有限历史。自然语言原文供人核对，程序只检查明确提交的形式内容。
先在项目目录运行 `uv sync --locked --python 3.12`。无需模型密钥。开发与测试另加 `--extra dev`。
定义、引用与动态检查使用已锁定的 IDP-Z3，需要 Linux cgroup v2 和可用的 systemd 用户服务；环境不可用时
返回计算未完成，不会改用一个无资源限制的进程。普通静态继承人预设不需要这些系统服务。

## 首次体验

以下继承人练习使用一份预设。每次提交后，你可以先检查候选，再决定是否接纳。
先只做前两段：感受“有继承人，但身份未定”，再看“新增人物没有自动定下身份”。
任何一步都可以停下；数据库已经保存正式世界、候选、检查和查询。

### 先提出“有继承人，身份未知”

```bash
uv run pcw preset my-first-world existence --output .pcw/try/01.json
```

这会创建空世界并准备输入文件。打开 `.pcw/try/01.json`，先读 `source` 与 `changes`：
声明人物类型、阿岚、静态继承关系，并要求至少存在一个不同于阿岚的继承人。
没有规定唯一继承，也没有全局禁止自继承。原文是说明，表达式才是实际检查内容。

```bash
uv run pcw submit my-first-world .pcw/try/01.json
```

你应看到：相容；一种可行解释用了阿岚和一个未命名人物；在最多三人的范围内，继承人不必唯一。
未命名人物只属于这份证据，身份还没有成为设定。

若愿意在这个练习世界采用这组条件：

```bash
uv run pcw accept my-first-world --latest
uv run pcw show my-first-world
```

正式条目是四项，其中只有阿岚是登记对象。你接受的是存在性条件，程序没有替你选定继承人。
`--latest` 明确选择本世界最近提交的候选；多人或多个 agent 同时操作时应使用机器返回的精确候选引用。

### 加入贝拉，仍不决定她的身份

```bash
uv run pcw preset my-first-world add-bella --output .pcw/try/02.json
uv run pcw submit my-first-world .pcw/try/02.json
uv run pcw accept my-first-world --latest
```

本步只声明贝拉。三道问题应分别回答：可能继承＝是、必然继承＝否、可能不继承＝是。
一个解释由贝拉继承；另一个解释由第三人继承。它们共同说明身份尚未确定，计算已经取得两边的证据。

用同一组问题，只调整检查上限：

```bash
uv run pcw questions --cap 3 --output .pcw/try/query-three.json
uv run pcw questions --cap 2 --output .pcw/try/query-two.json
uv run pcw query my-first-world .pcw/try/query-three.json
uv run pcw query my-first-world .pcw/try/query-two.json
```

| 问题 | 最多三人 | 最多两人 |
|---|---|---|
| 贝拉可能继承吗 | 是 | 是 |
| 贝拉必然继承吗 | 否 | 是 |
| 贝拉可能不继承吗 | 是 | 否 |

两人范围被阿岚和贝拉占满，存在要求只能由贝拉满足；这不是“世界总共只有两人”的设定。
重新问三人范围，原来的未知仍在。查询不修改正式世界。

### 再体验一次决定、冲突和替换

先明确选择贝拉继承：

```bash
uv run pcw preset my-first-world choose-bella --output .pcw/try/03.json
uv run pcw submit my-first-world .pcw/try/03.json
uv run pcw accept my-first-world --latest
```

此时三人范围也必然由贝拉继承。仍未排除其他继承人。
这是此次练习中的创作选择，不是程序从之前的未知身份中替你推出的事实。

保留这个肯定事实，再新增相反事实：

```bash
uv run pcw preset my-first-world conflict --output .pcw/try/04.json
uv run pcw submit my-first-world .pcw/try/04.json
```

候选没有合法解释，不能接纳。可以运行 `accept my-first-world --latest` 查看明确拒绝；正式版本不变。
想改主意，需要**替换**原事实：

```bash
uv run pcw preset my-first-world replace-bella --output .pcw/try/05.json
uv run pcw submit my-first-world .pcw/try/05.json
uv run pcw accept my-first-world --latest
uv run pcw query my-first-world .pcw/try/query-three.json
```

现在贝拉不能继承，第三人可以满足存在要求。生成器按“贝拉继承”这个条目名找到引用；
替换后该条目名保留作定位名称，其正文变为 `not 继承人(贝拉, 阿岚)`，判断以正文为准。
如果希望同时改显示名称，可以先编辑生成文件中的 `name`。

### 想看“创作要求”如何保留

这一段是分支练习：在“加入贝拉，仍不决定她的身份”之后、“明确选择贝拉”之前执行。
如果已经做了后面的选择，请换一个世界名和输出目录，从前两段得到身份未定的版本。

```bash
uv run pcw preset my-first-world require-open --output .pcw/try/require-open.json
uv run pcw submit my-first-world .pcw/try/require-open.json
uv run pcw accept my-first-world --latest
```

本段应在“明确选择贝拉”之前做。它要求：在最多三人的范围内，始终保留贝拉不继承的可能。
之后提出“贝拉继承”，世界本身仍相容，但必需要求失败，候选不能接纳。
这项要求独立保存，不会因为下次没问这个问题就消失；撤销它必须显式删除对应条目。

### 随时离开，再回来

```bash
uv run pcw worlds
uv run pcw show my-first-world
uv run pcw candidate my-first-world
uv run pcw history my-first-world
```

预设输入绑定生成时的正式版本。若该世界已经接受其他修改，旧文件会报基准过期；
重新运行 `preset` 并使用新的输出文件名，核对后再提交。生成器不会覆盖现有文件。
同一世界重复新增同名条目会报重复名称；从头体验时换世界名与输出路径即可。

你可以观察自己能否分清：原本想表达什么、文件实际写了什么、程序找到了什么证据、
哪些内容是后来明确选择的。无需先理解内部编号。

## 动态体验：钥匙与关联分支

以下预设演示行动的后果，建议先完成钥匙的前后对照。
预设明确提供每题 30 秒、2048 MiB、100 次子检查和 4096 个展开位置；它们不是内核隐含默认值。
动态求解与接纳时的见证复核各使用独立受限进程，CPU 配额为一核，禁用交换空间。

### 开门后，钥匙还能保留吗

```bash
uv run pcw preset my-keys keys-start --output .pcw/try-keys/01.json
uv run pcw submit my-keys .pcw/try-keys/01.json
```

先读文件中的 `source`：阿岚初始持钥匙、铜门关闭；开门消耗钥匙，也可以等待。
你应看到开门记录可补全，但同一记录再要求“开门后仍持钥匙”就不合法。
证据逐步列出行动和状态；它描述一种合法过程，没有写成已经发生的剧情。

```bash
uv run pcw accept my-keys --latest
uv run pcw questions --preset keys --output .pcw/try-keys/questions.json
uv run pcw query my-keys .pcw/try-keys/questions.json
uv run pcw preset my-keys keys-preserve --output .pcw/try-keys/02.json
uv run pcw submit my-keys .pcw/try-keys/02.json
```

第二份输入只替换开门后果，使钥匙保留。**同一个“开门后仍持钥匙”问题应从否变为是。**
“连续开门两次”仍然为否，因为第二次还要求门关闭；不能用它来单独判断钥匙消耗效果。
核对后若采用修改：

```bash
uv run pcw accept my-keys --latest
uv run pcw query my-keys .pcw/try-keys/questions.json
```

这里重复使用原问题文件，不重新翻译问题。关掉程序后，仍可用 `show`、`candidate`、`history`
读取规则、候选和接纳记录；世界版本与历史中的第几步是两件不同的事。

另外三种修改可按需生成，每次从当前正式版本准备，先看 `source` 再提交：

| 预设步骤 | 改动与观察点 |
|---|---|
| `keys-release` | 允许钥匙位置变化，但后果不决定它；开门后仍有／没有钥匙都应有补全 |
| `keys-unknown` | 初始只确定门关闭；可行的开门记录反推出该记录初始持钥匙，不保证所有初态都能开门 |
| `keys-terminal` | 场景只启用开门；三步以内可开门，但没有第三步历史，第三步必然问题返回无合法情形 |

例如 `uv run pcw preset my-keys keys-terminal --output .pcw/try-keys/terminal.json`。
它们是对当前版本的修改，并非自动重置整个预设；从头比较时使用新的世界名。

### 世界仍然相容，也可能不能接纳

```bash
uv run pcw preset my-branches branches-start --output .pcw/try-branches/01.json
uv run pcw submit my-branches .pcw/try-branches/01.json
uv run pcw accept my-branches --latest
uv run pcw preset my-branches branches-gold --output .pcw/try-branches/02.json
uv run pcw submit my-branches .pcw/try-branches/02.json
```

起初进入后只允许“红室且金签”或“蓝室且银签”，不能拼成红室配银签；同时保存“蓝室仍可达”
为必需要求。第二份输入新增“进入后只能持金签”，世界本身仍有红室分支，但蓝室不再可达，
所以候选不能接纳。`accept my-branches --latest` 应明确拒绝，正式世界保持原样。
系统没有替作者悄悄删除要求，也没有把“世界相容”误当成“所有创作要求都满足”。

## 派生体验：道路变化与连通结论

定义描述一个关系怎样由基础设定决定。下面的预设由 AI 助手编写。道路、地点与定义都是明确
选择的世界内容。静态版先体验闭包和未知，再在另一个世界体验行动，避免把未接纳的补全带进初态。
这组预设也使用显式的 30 秒、2048 MiB、100 次子检查、4096 个位置预算及受限 IDP 进程。

### 完整道路与尚未知道的道路

```bash
uv run pcw preset my-roads roads-start --output .pcw/try-roads/01.json
uv run pcw submit my-roads .pcw/try-roads/01.json
uv run pcw accept my-roads --latest
uv run pcw questions --preset roads --output .pcw/try-roads/questions.json
uv run pcw query my-roads .pcw/try-roads/questions.json
```

全部地点为甲、乙、丙、丁；全部有向道路为甲→乙、乙→丙。连通定义为沿道路走一次或多次。
预期甲必然连通丙，丁不可能连通丙，丙也不可能反向连通甲。结果中的“派生（只读）”表是由
这份解释的道路推导出来的，接纳只保存定义与基础设定。

```bash
uv run pcw preset my-roads roads-partial --output .pcw/try-roads/02.json
uv run pcw submit my-roads .pcw/try-roads/02.json
```

这次只把道路表改为“已知部分”，问题与范围不变。丁连通丙和不连通丙都应成为可能，反向连通
也可能出现；甲仍必然连通丙。是否接纳这份开放设定由你决定。这里没有把未知道路补全成正式道路。
另可生成 `roads-cut`：明确全部道路只剩甲→乙，甲连通丙的结论应撤销。它也从当前正式版本生成。

### 关闭与恢复后重新推导

```bash
uv run pcw preset changing-roads roads-dynamic --output .pcw/try-roads/dynamic.json
uv run pcw submit changing-roads .pcw/try-roads/dynamic.json
```

这是另一个世界，完整初态重新明确为甲→乙、乙→丙。关闭乙→丙后，甲不再连通丙；恢复后重新连通。
证据应逐步展示这三个状态。关闭／恢复只修改道路，没有直接写入连通表；“通行”行动读取当前
连通关系作为前提，因此关闭后不能通行。这里的连通是一个状态内的关系，不等于执行若干行动后的可达。

### 世界相容但违反连通要求

甲到丙有两条路：一条直达，一条经乙。作者另存了一项创作要求：**至少存在一条执行“关闭乙→丙”后，甲仍连通丙的合法历史**。可以用固定五问比较换路前后的结果。

在已按本手册安装依赖的仓库根目录打开 Bash。练习命令单独指定数据库。记下打印的路径，留待重开。

```bash
mkdir -p .pcw
practice=$(mktemp -d "$PWD/.pcw/roads-practice.XXXXXX")
road_db="$practice/world.sqlite3"
printf '练习数据库 %s\n' "$road_db"
pcw_road_example() { uv run --no-sync pcw --database "$road_db" --actor "${PCW_AUTHOR:-cli-local}" "$@"; }
pcw_road_candidate_id() { pcw_road_example --json candidate backup-roads | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'; }

pcw_road_example preset backup-roads roads-backup --output "$practice/start.json"
pcw_road_example submit backup-roads "$practice/start.json"
start=$(pcw_road_candidate_id)
```

先看候选中的道路名单、连通定义和要求。愿意采用这个起点，再执行接纳。随后只删除直达边，观察同一要求。

```bash
pcw_road_example accept backup-roads --candidate "$start"
pcw_road_example questions --preset roads-dynamic --output "$practice/questions.json"
pcw_road_example preset backup-roads roads-remove-backup --output "$practice/cut.json"
pcw_road_example submit backup-roads "$practice/cut.json"
cut=$(pcw_road_candidate_id)
```

删边候选仍有合法初态，但关闭乙→丙后只剩甲→乙，要求失败。下面尝试接纳，预期退出码 2、诊断 `not_eligible`。用 `show` 核对正式道路名单中仍有甲→丙。

```bash
pcw_road_example accept backup-roads --candidate "$cut"
pcw_road_example show backup-roads
```

**选一种修复。** 想保留删边决定，可以在失败的输入上补甲→丁、丁→丙。把选择写进 `source`，把实际道路写进 `changes`：

```bash
python3 - "$practice/cut.json" "$practice/repair.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as f:
    draft = json.load(f)
draft["changes"][0]["item"]["rows"] += [["甲", "丁"], ["丁", "丙"]]
draft["source"] = "取消甲到丙的直达道路，改经丁绕行，保留关路后的连通要求。"
with open(sys.argv[2], "x", encoding="utf-8") as f:
    json.dump(draft, f, ensure_ascii=False, indent=2)
PY
```

若选择恢复原直达方案，跳过上面的 Python，改用这一条准备新的输入：

```bash
pcw_road_example preset backup-roads roads-restore-backup --output "$practice/repair.json"
```

两种方案都保留原承诺。作者也可以替换关闭规则或修改承诺本身；那需要在新候选的 `changes` 中显式替换相应条目，在 `source` 中说明取舍。失败候选可重读，正式地图仍保留直达边。提交所选方案，读完它的原文、形式变更和检查结果再决定。

```bash
pcw_road_example submit backup-roads "$practice/repair.json"
repair=$(pcw_road_candidate_id)
```

若采用这份候选：

```bash
pcw_road_example accept backup-roads --candidate "$repair"
pcw_road_example query backup-roads "$practice/questions.json"
```

看“关闭后仍连通”的一步见证。绕丁版中，基础道路有甲→丁和丁→丙，派生的连通表中有甲→丙；直达版的基础道路就有甲→丙。两个版本都能满足同一承诺。关路动作只出现在查询证据里，接纳记录对应作者采纳的设定版本。

重开 Bash，回到仓库根目录。粘贴开头打印的数据库路径，即可重查原问题和实际接纳记录：

```bash
read -r -p '练习数据库路径：' road_db
uv run --no-sync pcw --database "$road_db" show backup-roads
uv run --no-sync pcw --database "$road_db" query backup-roads "$(dirname "$road_db")/questions.json"
uv run --no-sync pcw --database "$road_db" history backup-roads
```

另有短对照 `titles-start` 可在新世界使用：完成试炼后，“入门者”按等价定义变真，独立记录的“荣誉导师”继续保持。

## 信念体验：现实变化与明确改信

这组预设明确区分陈述内容、相信关系与现实，使用每问 30 秒、2048 MiB、100 次子检查、4096 个位置
的显式预算。这些值可在输入中修改，不是内核默认值。预设由 AI 助手编写，仍需你明确采纳。

```bash
uv run pcw preset my-beliefs beliefs-start --output .pcw/try-beliefs/01.json
uv run pcw submit my-beliefs .pcw/try-beliefs/01.json
uv run pcw accept my-beliefs --latest
uv run pcw questions --preset beliefs --output .pcw/try-beliefs/questions.json
uv run pcw query my-beliefs .pcw/try-beliefs/questions.json
uv run pcw preset my-beliefs beliefs-reality --output .pcw/try-beliefs/02.json
uv run pcw submit my-beliefs .pcw/try-beliefs/02.json
```

起初桥实际不通，诺拉相信桥可通，伊沃相信桥不可通，地图声称桥可通。第二份候选只改现实为可通，
固定八问只改变“桥实际可通”的答案。未声明诺拉相信负命题，并不表示她明确不相信：两种补全都可能。
接纳第二份候选后，可重复查询同一个问题文件。`show`、`candidate` 和保存的 JSON 分别保留版本与证据。

```bash
uv run pcw accept my-beliefs --latest
uv run pcw preset my-beliefs beliefs-require --output .pcw/try-beliefs/03.json
uv run pcw submit my-beliefs .pcw/try-beliefs/03.json
uv run pcw accept my-beliefs --latest
uv run pcw preset my-beliefs beliefs-deny --output .pcw/try-beliefs/04.json
uv run pcw submit my-beliefs .pcw/try-beliefs/04.json
```

必需要求是“诺拉相信桥可通”，不是“桥真的可通”。否定这一信念后世界仍相容，但要求失败；
`accept my-beliefs --latest` 会拒绝，正式版本不变。生成并提交 `beliefs-restore` 可重新明确原信念，
再接纳这份候选。失败候选从未改变正式版本。

```bash
uv run pcw preset changing-beliefs beliefs-dynamic --output .pcw/try-beliefs/dynamic.json
uv run pcw submit changing-beliefs .pcw/try-beliefs/dynamic.json
```

这是独立世界：初态诺拉相信桥可通且不相信桥不可通。“等待”保持原信念；“改信桥不通”明确撤回
原信念并加入新信念。引用正文仍是历史内固定的静态命题；没有自动学习规则，见证也不成为已发生剧情。

## 读取程序结果

| 结果 | 含义 |
|---|---|
| `answered` | 已取得该问题所需依据；`answer` 为是或否 |
| `no_models` | 已检查完请求范围，世界条件与本题临时假设无合法情形；不冒充任意规模无解 |
| `incomplete` | 计算预算耗尽；`answer` 未定，可保留已找到的部分证据 |
| `invalid_range` | 具名独立对象已经超过本次对象上限；不认定世界矛盾 |

`consistent` 检查原条件有无解释；`witness` 寻找解释，可指定目标；`possible` 问有无满足目标的解释；
`necessary` 问在原条件相容的前提下，是否没有目标为假的解释。原条件无解时，必然问题不返回真。
“并非必然”不等于“必然为假”。要判定未知，可以同时问 `possible P` 和 `possible not P`。

每个结果保存范围、预算、原问题、临时假设、引擎版本和完整依据条目。
`base_witness` 满足原条件；`witness` 还满足目标；`counterexample` 满足原条件但使目标为假。
一份证据列出了完整对象域与全部为真的关系元组，其余元组只在**该份解释**中为假。
普通 CLI 用如 `【匿名·人物·1】` 的标签标出匿名对象，同一份见证的对象域、关系行和行动参数共用这个标签。它的身份只在该见证内成立，后续公式引用作者登记的名字。

动态证据还保存初态、每一步行动及绑定参数、完整后态。`trace_valid` 为是表示指定记录存在合法补全；
`reachable` 检查 0 至指定步数的前缀；有界 `necessary` 只讨论能实际走到所问步数的合法历史。
它不保证每种初态可执行，也不是策略合成。

`exhausted: true` 表示已完成该范围内所需的排除；记录可重跑，但不是外部证明器签发的证明证书。
定义、引用与动态结果的 `solver_evidence` 保存规范化输入、条目来源映射、后端条件、模型、排除及进程日志，
不是只有临时目录链接。正见证逐一按原公式复核，排除记录仍标为可重放而非通用证明证书。
`basis` 列出全部参与的世界条件，不声称是最小冲突集合。
引用绑定另存于 `quotation_bindings`，含对象身份、类型、关系、参数、极性、原文及来源区间；
它不是真值条件，不混入 `basis`。含引用的候选在接纳时还会独立重建引用绑定，核对每份已完成证据的来源映射。

## 写自己的输入

导出严格 JSON Schema：

```bash
out_dir=$(mktemp -d)
uv run pcw --json schema > "$out_dir/submission-schema.json"
uv run pcw --json schema query > "$out_dir/query-schema.json"
uv run pcw --json show my-first-world > "$out_dir/world.json"
```

完整提交包含 `base`（读取返回的版本）、`scope`（当前模块）、`source`（原文）、`changes` 和 `checks`。
不含定义或引用的静态检查设置明确 `profile: "static-v1"`、每个类型的对象上限，以及 `max_interpretations`、`max_operations`。
预设采用最多三人、10,000 份解释和 1,000,000 次操作；这些只是预设文件中的显式值，不是内核默认预算。
每个问题与每项要求各自使用其预算。解释计数包含已尝试但未通过世界条件的真假安排；
操作计数覆盖域与关系生成、公式求值，不是时间或内存的承诺。

`changes` 支持：

- `add` 加入一个 `item`。
- `replace` 指定基准条目的 `target` 引用并提供完整的新 `item`，种类保持一致。
- `remove` 指定基准条目的 `target`。同批不能反复修改同一引用。

同批先登记全部声明再检查引用，声明书写顺序不影响含义。删除或改名导致的失效引用必须一并修改。
世界和候选都完整读取，不分页截掉第 50 条之后的条件。

| `kind` | 核心字段和含义 |
|---|---|
| `type` | `name`；独立、不重叠的对象类型，可为空，无类型继承 |
| `object` | `name`, `type`；声明即存在，同类型不同声明是不同对象 |
| `quotation` | `name`, `object`, `expr`；给已声明对象绑定静态具体命题内容，不断言正文为真 |
| `relation` | `name`, `parameters: [{name,type}]`, `temporal: "static"` 或 `"base"`；返回真假，参数可以为空 |
| `definition` | `name`, `parameters`, `temporal`, `semantics` 及 `expr` 或 `rules`；只读派生关系，含义见下文 |
| `table` | `name`, `symbol`, `rows`, `complete`, `at`；表格只引用已声明对象，不创建对象；基础状态表须显式 `at: "initial"` |
| `fact` / `constraint` | `name`, `expr`, 可选 `at`；两者均为合法解释必须满足的条件；时间位置见下文 |
| `requirement` | `name`, `question`, `profile`, `limits`, `expect`, `required`；持久问题与期望，不是公理 |
| `action` | `name`, `parameters`, `requires`, `modifies`, `outcomes`；参数显式绑定，可变位置与备选后果分别填写 |
| `scene` | `name`, `step`, `frame`, `domain`, `actions`, `actions_complete`；一个动态世界恰有一个明确场景 |

完整类型表固定全部对象名单；完整关系表固定该关系全部真元组。二者互相独立。
`complete: false` 只声明列出的项，不把缺席当否定。多个事实和表共同生效，不按最后一项覆盖。
新增对象不能悄悄绕开已存在的完整名单。

类型、对象、关系、变量采用 NFC Unicode 标识符，可直接写中文；不靠大小写区分对象与变量。
整个模块的条目名称唯一。普通事实、约束、表和要求的标题可以是带空格的可读文本。

表达式示例：

```text
继承人(贝拉, 阿岚)
not 继承人(贝拉, 阿岚)
exists x: 人物 . (继承人(x, 阿岚) and x != 阿岚)
forall x: 人物 . (继承人(x, 阿岚) => x != 阿岚)
exists_one x: 人物 . (继承人(x, 阿岚) and x != 阿岚)
(继承人(贝拉, 阿岚) or 继承人(阿岚, 贝拉)) iff true
```

优先级由高到低为：原子式 / 量词、`not`、`and`、`or`、`=>`、`iff`。
量词体必须有括号；连续 `=>` 或 `iff` 必须显式分组。只允许同类型对象的 `=` 与 `!=`。
变量必须有显式量词、定义或行动参数绑定；静态参考检查拒绝遮蔽名字，定义／动态合同按词法作用域绑定。
作者入口不支持函数项、字符串对象、数值或隐式量化。
所有 profile 的作者公式都遵守这个边界。例如，`桥2 = 桥2` 可比较已声明对象，
`3 - 1 = 2` 会在相应的公式字段报错。对象上限、行动步数和检查预算仍使用整数。
每个表达式最多 8192 字符、嵌套计数 64 层；参考实现最多 1000 条目、32 个类型、16 元关系。

### 定义输入与范围

含定义的提交可用 `schema_version: "pcw-defined-1"`。无场景的静态定义使用
`profile: "defined-static-v1"`；含场景的定义继续使用 `history-v1`。检查和持久要求须对应世界的
profile；静态定义不会自动创建场景。两者都使用下节列出的受限求解预算，不使用枚举操作数冒充时限。

```json
{
  "kind": "definition", "name": "连通",
  "parameters": [{"name": "x", "type": "地点"}, {"name": "y", "type": "地点"}],
  "temporal": "static", "semantics": "least-positive-fixed-point",
  "rules": ["道路(x, y)", "exists z: 地点 . (道路(x, z) and 连通(z, y))"]
}
```

`temporal` 为 `static` 或 `derived-state`；后者要求显式场景，每状态重新求值。
`semantics: "equivalence"` 只提供 `expr`，表示完整等价，定义之间不得形成循环。
`least-positive-fixed-point` 只提供 `rules`，多条规则的正文是备选依据，空规则组产生空关系。
允许正向互递归，不允许无依据的循环自支持；真实基础环仍可生成有依据的闭包。
无循环依赖可使用否定；负递归、递归恰一量词及不能确认正性的递归明确拒绝。

静态定义不能读取可变状态。派生关系不能写入 `modifies`、不能作为表格的 `symbol`，也不能放进
`after(...)`。可在行动前提、当前状态约束、查询和持久要求中读取。断言派生性质是限制基础补全，
不是越过定义直接赋值。关系未列全时，各基础补全分别计算定义，再据此回答可能与必然。

证据的 `derived_relations` 标出只读派生关系名称；表值按原定义从基础内容重新核验，接纳时再复核。
编辑定义、删除引用或改变预算也走同一提交流程。向原静态世界加入定义时，须在同批更新已有要求
的 profile 与明确求解预算；系统不静默换算。静态 `witness` 仍支持目标及字符串形式的临时假设。

### 陈述引用与信念输入

提交可用 `schema_version: "pcw-quotation-1"`。无定义、无场景的引用世界使用 `quoted-static-v1`；
含定义时用 `defined-static-v1`，含场景时用 `history-v1`。三者都须明确提供 `SolverLimits`：
`objects`、`timeout_ms`、`memory_mib`、`max_subchecks`、`max_positions`，持久要求使用对应 profile 和预算。

```json
{"kind":"quotation","name":"桥可通的内容","object":"桥可通","expr":"通行(石桥)"}
```

这只是条目示例，需要先声明对象、类型和关系。`name` 是唯一条目标签，`object` 是已声明的陈述对象，
二者不要混用；同一对象只能绑定一次。`expr` 仅接受静态普通关系的具体调用或单层否定，参数都是
已声明且类型匹配的对象。拒绝自由变量、量词、复合式、派生关系和动态正文。被绑定对象的类型作为
本快照的陈述类型，引用正文的参数不能使用这些类型，因此也拒绝嵌套信念。

`相信`、`声称`是普通自定义关系，不触发真实性、信念一致性或逻辑全知。`not 相信(诺拉, 桥可通)`
与 `相信(诺拉, 桥不可通)` 不同。相同正文绑定给不同对象时，身份不合并、信念不复制；未绑定对象
仍可参加普通关系。显式真实性规则如 `相信(诺拉, 桥可通) => 通行(石桥)` 才会约束现实。

`replace` 绑定正文是在新版本重定义内容，展示旧／新正文；所有原有关系仍指向同一对象。
`remove` 绑定保留对象，不能再沿用旧正文解释它。删除依赖对象或关系须在同批处理相关绑定、事实与要求，
否则拒绝悬空引用。旧版本保存旧正文。向普通静态世界加入引用时，要显式更新已有要求的 profile 和预算。

### 动态输入与范围

动态提交使用 `schema_version: "pcw-history-1"`；检查和持久要求使用 `profile: "history-v1"`。
预算是 `objects`、`timeout_ms`、`memory_mib`、`max_subchecks`、`max_positions`，全部显式填写。
子检查按对象域、历史长度和目标／反例阶段计数；位置计数包含对象、时刻、关系位置和行动选择。
整题求解及原输入见证核验共用该题的受限进程。完整证据另有 16 MiB 保存上限，超过时返回未完成。
同一份提交报告中，名称、问题和全部限额完全相同的已完成检查可以共用一次结果；
`report.reused_checks` 将复用位置映射到原检查位置，例如
`{"requirements/0/result":"questions/3"}`。各处保留完整证据，统计实际执行次数或累计耗时时
不要把这些复用副本重复相加。未完成检查不复用；新提交和接纳复查重新取得证据。
预算不足、后端未知或受限环境失效都不会成为无解或不可达结论。

场景固定使用 `step: "one-ground-action"`、`frame: "unmodified-base-locations-persist"`、
`domain: "fixed-within-history"`，并显式列出 `actions` 与 `actions_complete: true`。
对象在历史内不增删；不自动补等待，不支持未列全的行动、并发、概率或策略。

事实／约束的 `at` 可为 `static`、`initial`、`all_states`、`each_transition`。
省略时间只允许读静态关系，不能自动当初态。`after(基础关系(...))` 只在行动后果或转移约束中
读取同一后态。`modifies` 列的是绑定后的具体位置，未列出的位置保持；`outcomes` 内各项是“或”，
每项公式内部共同成立。多项不是先后执行，也没有概率或优先级。

| 问题 | 所需时间字段 |
|---|---|
| `consistent` | 无；只检查初态与静态条件，不要求行动可执行 |
| `trace_valid` | `trace: [{action,args}]`；允许显式空数组，问记录能否补全 |
| `possible` / `necessary` | `expr` 与 `at_step`；只检查恰好走到该步的历史 |
| `reachable` | `expr` 与 `within_steps`；包含 0 步和提前终止的前缀 |

动态 `given` 使用 `[{at,expr}]`，时刻只支持 `static`、`initial`、`final`。
`consistent` 和 `reachable` 不接受 `final` 假设；当前不支持任意中间时刻或转移假设。
这些限制会被诊断，不会忽略不认识的时刻。需要长期生效的规则应写入带 `at` 的世界条目。
`witness` 是静态问题模式，动态问题本身会返回相应的完整历史见证。
若向已有静态世界添加场景，已有创作要求也须在同批明确其动态问题时间、`profile` 和预算；
系统不会替作者选择这些范围。

**怎样检查指定行动的末态？** 以「关闭道路」为例。在同一版本、同一预算下，先用
`trace_valid` 问这串行动在作者给定的前提下能否走完；再复制原题、换一个问题名称，
在 `given` 中追加 `{"at":"final","expr":"not 连通(甲, 丙)"}`。两题完整回答「是、否」，
才说明在这些前提和范围内至少有一条合法记录，而且每条走完的记录都保住连通。
如果第一题答否，这串行动没有合条件的记录；任一题未完成时，证据不足以得出上述结论。

可把第一题保存为 `required: true, expect: true` 的创作要求，持续检查后续候选是否保留这条可能。
第二题答否时，其「行动与坏末态同时成立」的上下文无解，存成期望假的必需要求也无法满足。
要在修改后复核指定串的末态保证，作者须对新候选重问这两题，再决定是否接纳。
单问 `necessary` 加 `at_step` 会检查所有走到该步的合条件历史，其中可能包含别的行动。

若旧版已接纳含数值公式的世界，可以读取原修订、候选及其依据。新查询和提交会检查目标快照中的公式。
可按条目引用显式替换或删除旧公式，再在修正后的候选或修订上查询。
旧候选首次接纳也会检查其快照和提交时的临时问题。已接纳候选重试时返回原修订。
模块导入仍属于独立实验。

原文可选。每个条目可有 `source: {start,end}`，用从零开始的 Unicode 字符位置指向原文，前闭后开。
程序保存原文、结构路径、来源片段与宿主声明的调用者；它不判断模型翻译是否忠于原文。
输入中不能自填 `submitted_by` 来冒充作者，宿主通过 CLI `--actor`、Python 参数或 API 请求头记录身份声明。
`cli-local` 和 `api-local` 是默认的操作来源标识，不提供身份认证。建议仅在本机运行服务。

### 持久要求与临时假设

例如保留一个可能性：

```json
{
  "kind": "requirement", "name": "保留贝拉不继承的可能",
  "question": {"name": "贝拉可能不继承吗", "mode": "possible", "expr": "not 继承人(贝拉, 阿岚)"},
  "profile": "static-v1",
  "limits": {"objects": {"人物": 3}, "max_interpretations": 10000, "max_operations": 1000000},
  "expect": true, "required": true
}
```

首次接纳候选时，服务从绑定的提交和基准重建快照。所有 profile 均按原提交限额重查整体相容性，
并按每条持久要求自己的原题、假设和限额复查。临时提问只在提交时运行。服务也会核验保存的整体相容性见证。
只有整体相容且必需要求全部满足，才会写入正式版本和接纳事件。已接纳候选重试时直接返回原接纳版本。

要求的范围随条目保存，不继承下次临时检查的范围。新增或删除类型时，须在同批显式更新相关要求的范围。
必需要求失败、范围不足或未完成都会阻止接纳；可选要求或临时问题未完成不会抹去其他已取得的依据。
要求的原条件无解时不算满足，即使期望值为假。要求不能使用只索取证据的 `witness` 模式。

例如，要检查“两名代持者不能一起开仓”，可以用 `trace_valid` 复问指定的托钥、离场和开仓行动。
回答为假说明这串行动连同假设没有合法补全。指定行动也是原条件的一部分，
因此把这道题存成 `expect: false` 的持久要求无法保护这条禁令。
可把希望保留的合法行动串设为必需要求，修改时另行复问被禁的行动串，并核对假设和前缀是否可行。

静态问题可附 `given: ["…"]`，动态问题用上文的 `given: [{at,expr}]`。假设只在该题求值时成立。
独立 `query` 不改正式设定；
要使临时假设成为世界条件，必须显式提出事实或约束并接纳。

## 存储、命令与 API

默认数据库为 `.pcw/worlds.sqlite3`。全局选项放在命令之前。下例另建一份临时练习库，可以独立运行。

```bash
example_db="$(mktemp -d)/my-worlds.sqlite3"
uv run pcw --database "$example_db" init-db
uv run pcw --database "$example_db" --actor local-author create-world another-world --name 另一个世界 --scope 大陆
uv run pcw --database "$example_db" --json show another-world
uv run pcw --help
```

`--json` 保留完整引用、证据和结构化错误。错误含 `code`、`path`；静态公式错误还提供字符区间，
动态诊断目前定位到提交条目／问题中的具体字段。
输入无效不会保存候选；语义无解或计算未完成会保存可重读的候选。默认 `candidate` 显示已接纳候选写入的具体修订；即使 head 又前进，也能读出当时采用的内容。接受时复核版本、内容摘要、
检查绑定与相容性见证；任何失败均不写入部分修改。重复接受同一候选返回它原来的版本，不产生新事件。
读取旧版本时，`revision` 是所选版本，`head` 仍表示世界当前最新版本。

`query` 默认检查当前正式修订，也可用 `--revision` 或 `--candidate` 指定修订或候选。
交接时保留数据库和输出里的“查询引用”。在同一数据库中，把下方的 `QUERY_REF` 换成那条引用。

```bash
uv run pcw record QUERY_REF
uv run pcw --json record QUERY_REF
```

`record` 只重读原查询，不重新计算。即使正式修订已前进或当时的候选已被接纳，
仍按原目标显示问题模式、正文、适用步数或指定行动串、临时假设、预算和结果。
核对历史时看见证里的逐步行动与状态。指定行动串是提问条件，求得的历史也不会自动成为剧情。
用 `--json` 查看完整原始记录，包括 `record.checks` 的原题与限额和 `record.results` 的逐题证据。

每个版本保留创建时的完整快照与提交者，接纳事件另记实际决策调用者。当前采用策略为 `checked-v1`。

`uv run pcw serve` 提供本地 API，默认 `127.0.0.1:8000`：

| 请求 | 用途 |
|---|---|
| `POST /worlds` | `{id,name,scope}` 创建空世界 |
| `GET /worlds` / `GET /worlds/{world}` | 列世界 / 读快照，可选 `?revision=…` |
| `POST /worlds/{world}/candidates` | 提交完整变更合同 |
| `GET /worlds/{world}/candidates/latest` 或 `/{ref}` | 读取候选与结果 |
| `POST /worlds/{world}/accept` | `{candidate: "…"}` 接纳 |
| `POST /worlds/{world}/queries` | 提交 `Checks` 合同，可选 `?revision=…` 或 `?candidate=…` |
| `GET /queries/{ref}` / `GET /worlds/{world}/history` | 查已存查询 / 接纳历史 |

API 请求体是 UTF-8 JSON；可用 `X-PCW-Actor` 声明调用者。程序化调用使用同一 `PCWService`。
当前不自动调用模型，不加载 `.env`；导出的 `PCW_DATABASE_PATH` 仍有效。

### 备份与复核

以下命令需要 Bash、SQLite 命令行程序和一份已创建的世界库。备份含世界正文和操作记录，请保留在私人目录。

```bash
backup=$(mktemp -d)
uv run python scripts/dump_world_db.py .pcw/worlds.sqlite3 "$backup/worlds.sql"
sqlite3 "$backup/restored.sqlite3" < "$backup/worlds.sql"
uv run pcw --database "$backup/restored.sqlite3" worlds
```

导出工具先验证完整往返，再写入 SQL 文件。恢复请使用不存在的新库文件。可以用同一条 `show` 命令分别读取原库和恢复库里的世界，比较修订和正文。

开发时可另运行 `uv run pcw audit-static` 检查内置样题。它不会检查你的备份。
