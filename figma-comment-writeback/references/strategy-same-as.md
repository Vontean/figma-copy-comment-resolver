# 策略：引用型评论（same as X）

评论不直接给文案，而是引用另一张编号卡片或模板（如 `same as 2-1`、`same as Tethering`）。核心是**把编号解析到具体卡片，再把锚点文案同步为被引用卡的定稿文案**；若锚点与模板已一致则为确认型引用（no-op）。

## 触发条件

消息形如 `same as X-Y` / `same as <名称>`（如 `same as Tethering`）/ 明确的编号引用；且目标文件存在编号卡片体系（annotation 组件带 `X-Y. 标题` 编号）。

## 步骤

1. **建立编号 → 卡片映射**：枚举目标 Section 内的 annotation 实例（`UX Annotation 交互描述` 等），逐个直接读取其内部文本（`inst.findAll`），提取 `X-Y. 标题` 形式的编号标题。
   - ⚠️ 已验证的坑：`section.findAll(TEXT)` 可能漏掉部分实例内部文本；必须遍历 `section.findAll(INSTANCE)` 后对每个实例单独 `findAll`。
   - 同一编号可能对应多个卡片（如 3-2 有多个候选），结合锚点上下文（弹窗类型、相邻内容）消歧。
2. **判定锚点类型**，决定引用目标：
   - 弹窗（PopUp）：说明占位（`Function explain balabala...`）或旧说明文本 → 写入同类型弹窗的定稿说明（"Enable this network type to connect to the internet via X." 系列；X=Ethernet/hotspot/Cellular/USB Tethering or USB Modem 等）。
   - 用户教育引导卡：标题/说明/链接 → 同步已定稿的模板文案（如 `Connect Your Phone/Tablet`、`Connect Your USB Modem`、`How to connect to a mobile device`）。
   - 整屏（Portable Desktop）：先核查全屏文本有无占位；无占位且与模板一致 → 确认型引用，不写入。
3. **写入或确认**：有占位/旧文案 → 写入（遵守字体协议）；无占位且逐字核对一致 → 判定 no-op，记录核对证据（节点清单）。
4. **resolve**：写入成功与确认型 no-op 的评论都 resolve；无法解析编号的保持未决。

## 完成标准

- 每个被引用编号都解析到具体卡片（或明确标注无法解析的原因）；
- 锚点文案已与引用目标同步，或逐字核对一致（no-op）；
- 处置结果写入对照表，评论 resolve 与处置一一对应。

## Fallback

- 编号无法在 annotation 中定位 → 列入「待人工确认」清单（附锚点与编号），不写不 resolve。
- 引用目标本身未定稿（被引卡也是占位）→ 挂起整条，不猜测文案。
- 多个同名编号无法消歧 → 暂停该条，向用户确认引用指向。
