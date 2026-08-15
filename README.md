# figma-comment-writeback — 包说明

把 Figma 文案评论写回界面的 Codex skill：解析评论线程 → 定位文本节点 → 写入 → 批量 resolve。

## 结构

```
figma-comment-writeback/
├── SKILL.md                     # 主文档：目标 / Happy Path / 类型分流 / 边界 / 字体协议 / Fallback
├── references/
│   ├── strategy-direct.md       # 直接文案型策略（A/B 类）
│   ├── strategy-same-as.md      # 引用型策略（same as X，编号卡片映射）
│   └── strategy-defer.md        # 无法执行型策略（无挂载点 / 无目标 / 非文案 / no-op / 跨页）
└── scripts/
    ├── resolve_comments.py      # 批量 resolve（Figma 网页内部 API + 本机 Chrome 会话）
    ├── restore_fonts.js         # Figma Plugin API 字体恢复核心与插件入口
    ├── restore_fonts_ui.html    # Desktop 插件 UI（读取清单并显示批量结果）
    └── manifest.json                # 可导入 Figma Desktop 的开发插件 manifest
```

## 安装（目标机器）

```bash
cp -R figma-comment-writeback ~/.codex/skills/
```

## 验证

```bash
uv run --with pyyaml python ~/.codex/skills/.system/skill-creator/scripts/quick_validate.py figma-comment-writeback
```

## 运行时依赖

- Python 3 + playwright（`pip install --user playwright`）+ pycryptodome；macOS 上 pip 若报 SSL 证书错，加 `--trusted-host pypi.org --trusted-host files.pythonhosted.org`。
- resolve 脚本仅限 macOS + 本机 Chrome：复用 Chrome 的 figma.com 登录态（keychain「Chrome Safe Storage」解密 cookie）。
- `restore_fonts.js` 的恢复核心需要在可加载原字体的 Figma Plugin API 环境中执行；REST API 不能替代字体写回。
- 字体恢复默认由 agent 驱动 Figma Desktop：首次把名为 `manifest.json` 的 `scripts/manifest.json` 导入 Development Plugins，之后 agent 直接粘贴运行清单 JSON，插件自动批量执行；选择文件是备用入口。当前 agent client 无法控制 Desktop 时，才需要一次任务级交接，不按评论逐条询问。
- REST 拉取评论需要 Figma PAT：首次运行 `resolve_comments.py ... --setup-token` 交互录入，存 `~/.codex/API_Tokens/tokens.csv`（0600）。

## 凭据与隐私

- 包内不含任何凭据、文件 key、评论 ID 或个人名单；作者/范围由每次任务显式给出。
- 脚本不打印 token/cookie 值；临时凭据文件自动清理。
