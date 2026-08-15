<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="Figma copy comments flowing through an agent into verified design writeback and resolution" />
</p>

# figma-copy-comment-resolver

把 Figma 里的文案评论交给 Agent：理解评论线程，判断实际修改意图，写回设计稿，验证结果，然后批量 resolve 已完成的评论。

它适合设计师、产品经理或内容团队在 Figma 中积累了几十到几百条文案反馈，需要一次性合并、核对并收尾的场景。

## 使用场景

- 将直接文案、`same as ...` 引用和备注型指令统一处理。
- 处理 `remove more`、`delete the` 这类需要结合锚点对象和现有文案理解的评论。
- 批量写回文案，并保留无法定位、未定稿或执行失败的评论，不静默遗漏。
- 当写入环境暂时缺少 SF Pro、Arial、Alibaba PuHuiTi 2.0 等设计稿字体时，先用临时字体完成写入，再由 Figma Desktop 插件批量恢复原字体。

把类似下面的任务交给 Agent 即可开始：

```text
处理这个 Figma 文件中指定作者的文案评论，完成文案写回、验证，并 resolve 已完成的评论。
```

## 安装

### 推荐：让 Agent 直接安装

把下面的地址交给支持 GitHub skill 安装的 Agent：

```text
安装并启用这个 skill：
https://github.com/Vontean/figma-copy-comment-resolver/tree/main/figma-comment-writeback
```

在 Codex 中，Agent 使用 skill installer 的等价命令是：

```bash
python3 ~/.codex/skills/.system/skill-installer/scripts/install-skill-from-github.py \
  --url https://github.com/Vontean/figma-copy-comment-resolver/tree/main/figma-comment-writeback
```

### 手动安装

将 `figma-comment-writeback/` 放入 Agent client 的 skills 目录。Codex 的默认目录是 `~/.codex/skills/`：

```bash
git clone https://github.com/Vontean/figma-copy-comment-resolver.git
mkdir -p ~/.codex/skills
cp -R figma-copy-comment-resolver/figma-comment-writeback ~/.codex/skills/
```

执行评论 resolve 还需要目标机器具备：

- macOS、Chrome，以及已登录 Figma 的本机浏览器会话；
- Python 3、Playwright 和 PyCryptodome：

  ```bash
  python3 -m pip install --user playwright pycryptodome
  ```

字体恢复需要 Figma Desktop。首次使用时，在 `Plugins → Development → Import plugin from manifest...` 导入 `figma-comment-writeback/scripts/manifest.json`；这个入口文件必须保持名为 `manifest.json`。之后由 Agent 直接把运行清单 JSON 交给插件，插件会自动批量执行。

## 工作链路

```mermaid
flowchart TD
    A["用户提出 Figma 文案处理任务"] --> B{"必要信息齐全？"}

    B -- "否" --> B1["只询问缺少的任务级信息"]
    B1 --> B

    B -- "是" --> C["拉取并过滤目标评论"]
    C --> D["重建评论线程并提取最终结论"]
    D --> E{"结论已明确？"}

    E -- "否" --> X["记录为未完成，不写入、不 resolve"]
    E -- "是" --> F["评论类型分流"]

    F --> F1["直接文案 / 引用型 / 备注型 / no-op / defer"]
    F1 --> G["定位目标文本节点"]
    G --> H{"目标可执行？"}

    H -- "否" --> X
    H -- "是" --> I{"现文案已与结论一致？"}

    I -- "是" --> J["记录 no-op 证据"]
    I -- "否" --> K["批量写入新文案并回读"]

    K --> L{"原字体在当前 runtime 可用？"}
    L -- "是" --> M["继续文案和视觉验证"]
    L -- "否" --> N["临时字体写入 + 记录恢复清单"]
    N --> M

    M --> O{"文案回读一致？"}
    O -- "否" --> X
    O -- "是" --> P{"是否使用过临时字体？"}

    P -- "否" --> R["视觉检查"]
    P -- "是" --> Q["Agent 启动 Figma Desktop 插件"]
    Q --> Q1["粘贴 manifest，自动批量恢复原字体"]
    Q1 --> Q2{"ok: true 且每项 restored？"}

    Q2 -- "否" --> X
    Q2 -- "是" --> R

    J --> R
    R --> S{"满足 resolve 条件？"}
    S -- "是" --> T["批量 resolve 成功评论"]
    S -- "否" --> X
    T --> U["验证 resolve 结果并输出收尾报告"]
```

只有文案写回成功、字体恢复并回读一致，或已经确认是 no-op 的评论，才会进入 resolve 清单。
