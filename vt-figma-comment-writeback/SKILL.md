---
name: vt-figma-comment-writeback
description: Resolve Figma copy-review comments from review through closure. Use when the user wants to review copy feedback in a Figma file, apply approved wording from comment threads to the design, or close comments whose requested copy changes have been verified.
disable-model-invocation: true
---

# Figma 文案评论处理

把 Figma 文案评论当作文案修改单：从评论线程中提取已经形成的定稿，定位对应的文本节点，写回并验证，最后 resolve 已完成的评论。只处理用户给定的文件、范围和评论，不扩大任务边界。

无法确认、无法定位或写入失败的评论不强行关闭，列入结果清单并说明原因。

## 检查必要信息

执行前确认以下信息：

- Figma 文件或文件链接；
- 目标 Page、Section、评论 ID，或用户明确授权的处理范围；
- 评论作者，除非用户明确要求处理范围内的全部相关评论。

如果这些信息可以从当前对话、Figma 链接或任务上下文中确定，直接使用；只有缺少且会影响范围或写入结果时，才向用户询问。

## Happy Path

1. **拉取并过滤评论**：拉取目标文件的完整评论，按用户给定的作者和范围过滤出目标线程根（`parent_id` 为空或 null）。范围外评论不处理、不 resolve。
2. **重建线程并提取结论**：沿 `parent_id` 展开每个线程，按 `created_at` 排序。单消息线程直接作为候选结论；多消息线程取讨论中已经明确形成的最终文案。结论未收敛时转入「例外场景处理」，不猜测。
3. **评论类型分流**：在范围过滤和线程重建后，为每条目标评论选择对应策略。分类不清晰时结合位置、对象和文本证据判断；仍无法形成可执行结果时集中记录并继续处理其他评论。
4. **定位目标文本**：优先使用评论的 `client_meta.node_id`；锚点位于 FRAME 时，结合框内 TEXT 的内容匹配、`node_offset` 坐标和 `absoluteBoundingBox` 判断目标。记录现文案、结论文案、节点 ID、置信度和评论类型。
5. **生成对照表并按用户意图继续**：展示将要处理的节点、现文案、结论文案和冲突。用户只要求核对时，在此汇报；用户授权写回或要求完成流程时继续。结论或目标不明确的项目单独列出，不与明确项目混写。
6. **写入并回读验证**：使用当前 agent client 可用的 Figma 编辑能力，逐批（每批 ≤10 个节点）替换 `characters`，遵守字体协议；写入后回读，确认新文案与结论文案一致。长文案同时检查容器高度和明显溢出。若使用临时替代字体，写入前记录原字体和恢复清单。
7. **恢复原字体**：所有文案写入完成后，agent 生成恢复清单，在可控制的 Figma Desktop 中启动内置插件 `scripts/manifest.json`，默认直接粘贴清单 JSON，插件会自动批量执行；读取插件返回结果并回读字体。只有返回 `ok: true` 且每个条目为 `restored`，字体恢复阶段才算完成。一次任务只运行一次批处理，不逐条询问用户。当前 client 无法控制 Figma Desktop 时，才请求一次任务级交接；原字体仍不可加载的项目不 resolve。
8. **检查视觉结果**：对发生长文案、容器变化、字体恢复或定位不确定的区域截图检查，确认没有明显溢出、错位或意外设计变化。
9. **批量 resolve**：只把写入成功、字体已恢复且已确认 no-op 的线程根 ID 写入清单，运行 `python3 scripts/resolve_comments.py <file_key> <ids_file>`。
10. **验证收尾**：确认脚本成功结果与目标 ID 一致，并在可用时用 REST 交叉验证 `resolved_at`。未处理、字体恢复失败、resolve 失败或待确认的评论保留在结果清单中。

## 例外场景处理

- **缺少必要信息**：向用户询问缺少的文件、范围、作者或处理意图；不要猜测任务边界。
- **线程未形成定稿**：标记为待确认，保留评论和冲突上下文，不写入、不 resolve。
- **评论分类或目标不明确**：先结合评论位置、对象层级和文本证据做最佳判断；不能形成可执行结果时集中记录并继续处理其他评论。只有缺少任务级必要信息，或判断会改变整个任务范围时，才询问用户。
- **没有文本挂载点**：检查截图、背景矩形、组件源和实例内部是否存在可写文本；确认没有目标后列入处置清单。
- **结论与现文案一致**：读取 `characters` 逐字比对，记录节点和现文案作为 no-op 证据；确认属于已完成项后可以 resolve。
- **引用型评论无法解析**：按 [strategy-same-as.md](references/strategy-same-as.md) 检查引用目标；无法定位、未定稿或无法消歧时保持未决。
- **当前 runtime 不可用字体**：把它视为 runtime 能力差异。若文本写入本身可执行，agent 选用字重相近的可用字体作为临时中间态，记录原字体和预期文案，随后交给内置 Desktop 插件恢复；插件仍无法加载原字体时保留失败，不 resolve。
- **部分写入或 resolve 失败**：继续保留成功结果，只 resolve 成功项；失败项列出具体原因和下一步。
- **当前 agent client 缺少所需 Figma 能力**：说明缺少读取、编辑、截图或 resolve 中的哪一项；能完成的部分先完成，不能完成的部分保持未决。

## 评论类型分流

在完成范围过滤和线程重建后分流。各策略只补充类型特有的判断，通用的定位、写入、验证和 resolve 规则以本文件为准。

| 类型 | 消息形态 | 策略 |
|---|---|---|
| 直接文案 | 消息本身就是文案 | [strategy-direct.md](references/strategy-direct.md) |
| 引用型文案 | 消息形如 `same as 2-1`、`same as Tethering` 或其他明确的模板引用 | [strategy-same-as.md](references/strategy-same-as.md) |
| 备注型消息 | 不是文案本身，而是对锚点文本或对象的简短说明、删除或修改指令 | 先按下方原则判断，再进入 direct 或 defer 策略 |
| 已完成 no-op | 结论与目标节点的 `characters` 逐字一致 | 记录核对证据后按完成项处理 |
| 无法执行或待确认 | 无挂载点、无目标节点、非文案、未收敛、无法消歧或超出范围 | [strategy-defer.md](references/strategy-defer.md) |

分流时注意：

- `same as`、编号引用和同类表达只有在文件中能找到对应模板或编号卡片时，才进入引用型策略；
- 备注型消息（如 `remove more`、`delete the`、`on` 或残句）先结合锚点对象和当前 `characters` 判断意图：能推导明确的文案变化时按直接文案策略处理；已经满足时按 no-op 处理；确认不涉及文案或仍无法形成可执行结果时，集中记录并继续处理其他评论。
- 已一致 no-op 只根据目标节点的 `characters` 判定，不根据截图中经过 `textCase` 渲染后的外观推断。

## 边界约束

- 只处理用户给定的 Figma 文件、范围和评论；只 resolve 本次成功处理或确认 no-op 的评论 ID。
- 只改文本内容，不擅自改变布局、组件结构或其他设计属性。临时字体只作为写入中间态，必须恢复；只有需要 clone-replace 等结构变化时才向用户说明并取得授权。
- 线程中的文案必须已经形成明确结论；skill 不替用户为未收敛的讨论定稿。
- 处理结果必须区分已 resolve、未处理、失败和待确认项目，不静默遗漏。
- skill 文件不写死作者名单、文件 key、评论 ID、凭据或个人环境信息。

## 凭据管理

- skill 本身不携带任何凭据、文件 key、评论 ID 或个人信息。
- REST 拉取评论和 `--verify-rest` 需要 Figma PAT。首次运行使用 `--setup-token` 交互录入并存储；无交互终端时提示用户提供可用凭据，不猜测或回显 token。
- resolve 主流程复用本机 Chrome 的 figma.com 登录态；临时 cookie 快照和浏览器 profile 默认清理。`--keep-profile` 仅用于排查问题。
- 凭据文件属于本机环境，不保存到 skill 目录或项目仓库。

## 字体协议（写入前必查）

1. 先枚举当前写入 runtime 的可用字体 `figma.listAvailableFontsAsync()`。
2. 目标字体在当前 runtime 不可用时，不把它判断为用户机器缺字体；选择字重相近的可用字体作为临时中间态，原字体不作为最终结果。
3. 写入前记录节点 ID、原文案和原字体分段，写入后补齐 `expectedCharacters`；恢复阶段由 `scripts/manifest.json` 在 Figma Desktop 中批量执行。
4. 混合字体段按分段记录；能用 `restoreRanges` 就按范围恢复，否则让插件按原文片段匹配并报告无法匹配的项目，不为此默认 clone-replace。

## 字体恢复

- 恢复清单记录每个节点的原字体分段，以及写入后的 `expectedCharacters`；单字体节点优先使用 `whole` 模式，混合字体使用 `ranges` 或 `matchText` 模式。
- 默认由 agent 在 Figma Desktop 运行内置插件：首次导入名为 `manifest.json` 的 `scripts/manifest.json`，之后直接把 agent 生成的运行清单 JSON 粘贴给插件；输入完成后自动执行。文件选择是备用入口，不作为主要路径。插件只访问当前文件，不联网，不需要用户逐条确认。
- 插件遇到不可用字体、节点不存在或文本已再次变化时，报告该项并跳过，不猜测替代字体；只有恢复并回读一致的项目进入 resolve 清单。

## 完成标准

- 每条目标评论都有明确结果：已写入并 resolve、确认 no-op 并 resolve，或列入未完成清单；
- 已写入的文本已回读验证，失败项有具体原因；
- 使用替代字体的项目已恢复原字体并回读一致；
- resolve 的评论 ID 与成功写入或确认 no-op 的评论一一对应，没有静默遗漏。

## 脚本用法

```bash
python3 scripts/resolve_comments.py <file_key> <ids_file> [--verify-rest] [--headless] [--keep-profile] [--setup-token]
```

脚本的依赖、退出码和本机运行限制见 [README.md](../README.md) 与 `scripts/resolve_comments.py` 文件头说明。
