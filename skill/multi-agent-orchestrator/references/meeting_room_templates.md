# 会议室协作模板与白板规范 (`references/meeting_room_templates.md`)

当需要开启多 Agent 协同、复杂设计对齐或记录已否决方案时，按以下模板维护工作区内的 `.agent/BOARD.md` 与 `.agent/rejected.md`（均采用**单写者归档**：Team Lead 压缩写入，各 Worker 只读并汇报增量）。

---

## 1. 共享白板模板（`.agent/BOARD.md`）

```markdown
# 协作白板 (BOARD)

## 用户原话（逐字引用，只读禁改）
> <一字不改粘贴用户的原始要求或反馈>

## Team Lead 假设（待验证，Worker 须先证伪/证实）
- [H1] <主控对根因或方案的推测，禁止写成既定事实>

## 冻结契约与目录所有权
- **目标契约**（可选，来自 `/define-goal`；目标明确时可省略）：`成果 | 验证证据与阈值（含是否需用户确认） | Non-goals | 止损触发`
- **阶段**：`scaffold`（搭架子） / `converge`（收敛微调）
- **核心接口/不变量**：<关键数据结构、帧率/协议/约束>
- **所有权边界**：
  - `codex`：`<允许修改的目录/文件>`
  - `claude`：`<审阅/负责范围>`
  - `deepseek`：`<审阅/测试范围>`
- **客观验收命令**：`<如 pytest / npm test / scripts/magent.py diff-summary>`

## 会议室对齐记录（≤5 条/轮，`[角色][时间]`）
- [TeamLead][MMDD HH:MM] ...
```

---

## 2. 否决方案账本模板（`.agent/rejected.md`）

每次方案被用户或实测否决后，**立即追加**一条，Worker 开工必读，严禁重复踩坑：

```markdown
# 已否决方案账本 (Rejected Ledger)

### [R-01] <被否决的方案简述>
- recorded: <MMDD HH:MM>
- location: `<文件路径 / 关键参数>`
- reason: <实测问题 / 用户反馈原话>
- reopen: <仅当何种前提改变时才允许重议，否则禁止再试>
```

---

## 3. 指针化派单 Prompt 模板

派单时**只传路径与增量约束，不粘贴大段原文**（优先通过 `context_files` 或 `read_only_dirs` 挂载）：

```markdown
1. **必读现场**：请先通过 `context_files` / `read_only_dirs` 挂载的主仓库绝对路径读取 `.agent/BOARD.md` 与 `.agent/rejected.md`（若 worktree 内不存在，切勿读相对路径），对齐「用户原话」与已否决项；区分「用户原话」与「Team Lead 假设」，动手前先核验假设。
2. **任务目标（阶段：`scaffold` | `converge`）**：<一句话交付物>
3. **修改边界**：仅允许修改 `<目录/文件>`，禁止越界；严禁在 `.pytest_tmp/` 编写一次性截图/媒体管线。
4. **验收标准**：<客观命令>；若涉及动态手感/主观视觉体验，静态截图仅作位姿辅助，未做动态回放/实机试玩时须显式声明「动态体验待用户确认」。
```
