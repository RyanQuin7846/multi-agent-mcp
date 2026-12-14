# P0 Hardening Contract (`fix/p0-hardening`)

本契约冻结本轮 P0 止血修复（**P0-A / P0-B / P0-C + `server.py:641-642` 破坏性布尔防护**）的接口、文件所有权边界与客观验收标准。

---

## 一、并行目录与文件所有权边界（严禁越界修改）

### Worktree 1：`agent/codex/p0-worker-exec`（执行器与取消链路：P0-A + P0-C 核心）
- **允许修改**：
  - `dispatcher/workers/deepseek_worker.py`
  - `dispatcher/manager.py`
  - `dispatcher/worktree.py`
  - `tests/test_p0_security_and_cancel.py`（新建）
- **禁止修改**：`dispatcher/store.py`、`dispatcher/benchmark.py`、`server.py`、`ui/*`、`tests/test_dispatcher.py`（除非仅读参照）。

### Worktree 2：`agent/claude/p0-state-server`（状态隔离、服务端与盲测取消：P0-B + P0-C 盲测侧 + `server.py:641-642`）
- **允许修改**：
  - `dispatcher/store.py`
  - `dispatcher/benchmark.py`
  - `server.py`
  - `tests/test_p0_state_and_server.py`（新建）
- **禁止修改**：`dispatcher/workers/*`、`dispatcher/manager.py`、`dispatcher/worktree.py`、`ui/*`。

---

## 二、核心契约与实现要求

### 1. P0-A：禁止 Worker 写入 Git 元数据 + 宿主 Git 加固（Worktree 1）
- **`dispatcher/workers/deepseek_worker.py`**：
  - 新增统一写守卫 `_assert_writable(root: Path, target: Path) -> Path`（由 `write_file` 与 `edit_file` 共同调用；只读工具路径不受影响）。
  - 在 `resolve(strict=False)` 归一后检查：
    1. 目标必须严格位于 `root.resolve()` 内；
    2. 相对路径任意分量 `.lower()` 不得为 `.git`（同时拦目录 `.git/...` 与 linked worktree 的 `.git` 指针文件）；
    3. 禁止写入 `.gitmodules`、尾随空格/点伪装的 `.git`（如 `.git.`、`.git `）、以及通过符号链接/junction 解析后落入任意 `.git` 目录的路径。
  - 违反时返回明确错误文本，不创建/不修改目标文件。
- **`dispatcher/worktree.py` & `dispatcher/manager.py`**：
  - 宿主执行所有只读/状态 `git` 子进程（`worktree.py` 中 `_run_git`，`manager.py` 中 `_git_status_files`）统一附加安全配置参数：
    `-c core.fsmonitor= -c core.hooksPath= -c core.attributesFile=`，并在子进程环境变量中设置 `GIT_CONFIG_NOSYSTEM=1`。

### 2. P0-B：多实例 `.state` 隔离与租约保护（Worktree 2）
- **`dispatcher/store.py`**：
  - 保持现有 `TaskStore` 公共方法签名完全向后兼容（`__init__(state_dir: Path)`, `create_task`, `update_task`, `append_log`, `get_task`, `list_tasks`, `save_session_messages`, `load_session_messages`）。
  - 为每条新任务自动记录 `owner_pid`（`os.getpid()`）、`owner_instance_id`（进程级唯一 ID）及 `heartbeat_at`（时间戳，`update_task`/`append_log` 自动刷新）；新增可选方法 `touch_heartbeat(task_id: str) -> None` 供心跳更新。
  - **跨进程安全写**：`_save_locked()` 使用唯一临时文件名（含 `pid` 与 `uuid4().hex`）原子替换，并在落盘前通过跨进程文件锁（Windows `msvcrt.locking` / POSIX `fcntl.flock`）执行 **read-merge-write**（合并磁盘上其他实例新增/更新的任务，不覆盖他实例数据）。
  - **禁止误杀存活实例**：`_load()` 仅在任务 `status == "running"` 且满足“非存活进程（`_is_pid_alive(owner_pid)` 为 False）或无 `owner_pid` 且 `updated_at` 超过租约阈值（默认 600s）”时，才将其标记为 `interrupted`；绝不标记其他存活实例正在运行的任务。
  - **损坏文件隔离**：`tasks.json` 解析失败时，将其原子重命名备份为 `tasks.json.corrupt.<timestamp>` 后再初始化空表，禁止静默覆盖抹除现场。
- **`dispatcher/benchmark.py`**：
  - 持久化 `benchmarks.json` 使用唯一临时文件名 + 跨进程文件锁做 read-merge-write，避免多实例互删盲测记录；损坏文件同样备份 `.corrupt.<timestamp>`。
- **`server.py`**：
  - 保持 `TaskStore` 初始化兼容；当环境变量 `MULTI_AGENT_STATE_DIR` 未设置时保持现有默认目录但依赖上述跨进程安全合并与 PID 租约保护（确保同机多实例不互删、Agent Monitor 仍能看到本机任务）。
  - **`server.py:641-642`（破坏性布尔防护）**：`worktree_cleanup` 的 `delete_branch` 与 `force` 参数改为严格 `is True` 判定（如 `args.get("delete_branch") is True`、`args.get("force") is True`；若传入非 `bool` 且非 `None` 值如 `"false"` 则直接返回/抛出 `ValueError` 或严格按 `False` 绝不触发强制删除，优先采用显式 `ValueError` 提示必须传布尔值）。

### 3. P0-C：DeepSeek 取消/超时真实生效与状态语义拆分（Worktree 1 + Worktree 2）
- **`dispatcher/workers/deepseek_worker.py`（Worktree 1）**：
  - 接受 `timeout_seconds: int | float | None = None` 参数，内部维护单调时钟 `deadline = time.monotonic() + timeout_seconds`（若提供）。
  - 每次 API 请求超时取 `min(per_request_timeout, max(1.0, deadline - time.monotonic()))`；超时后立即中止并返回超时错误。
  - HTTP 返回后、**每次工具调用执行前**均检查 `cancel_event.is_set()` 与 `deadline`，一旦置位立即中止循环，不再执行任何工具调用。
  - `run_command` 改走可取消子进程执行（复用 `dispatcher/workers/base.py` 中的 `run_subprocess_cancellable` 或等价可中断 `Popen` 轮询 + 进程树清理），不再阻塞在不可中断的 `subprocess.run`。
- **`dispatcher/manager.py`（Worktree 1）**：
  - 派发 DeepSeek 任务时向 `deepseek_worker` 透传 `timeout_seconds`。
  - `cancel_task(task_id)` 保持向后兼容字段 `task_id`、`status`、`cancelled`，并新增 `cancel_state`（`"none"` | `"requested"` | `"done"`）：
    - 非运行中任务：`{"task_id": ..., "cancelled": False, "cancel_state": "none", "status": ..., "note": ...}`；
    - 发出取消后在等待窗口（5s）内完成终止：`{"task_id": ..., "cancelled": True, "cancel_state": "done", "status": updated.get("status")}`；
    - 超过 5s 仍未结束：`{"task_id": ..., "cancelled": False, "cancel_state": "requested", "status": "running", "note": "Cancellation requested; worker is still winding down."}`（绝不谎报 `cancelled=True`）。
- **`dispatcher/benchmark.py`（Worktree 2）**：
  - 盲测等待循环触发 deadline 超时时，对所有仍在运行的候选 `task_id` 显式调用 `manager.cancel_task(tid)`，避免孤儿候选继续消耗额度。

---

## 三、客观验收标准

1. **全量既有测试通过**：`python -m unittest discover -s tests -v`（全部通过，0 error / 0 failure）。
2. **Worktree 1 必须覆盖的新增单测（`tests/test_p0_security_and_cancel.py`）**：
   - `write_file` / `edit_file` 尝试写 `.git/config`、`.GIT/config`、`sub/.git/HEAD`、`./.git/./config`、`a/../../.git/config`、linked worktree 的 `.git` 文件、`.gitmodules` 全部被拒绝且文件未修改；
   - 宿主 `_git_status_files` 与 `_run_git` 命令参数中包含 `-c core.fsmonitor=`、`-c core.hooksPath=` 及 `GIT_CONFIG_NOSYSTEM=1`；
   - DeepSeek 置位 `cancel_event` 后 HTTP 返回不再触发任何 `write_file`/`run_command`（调用次数为 0）；
   - DeepSeek `timeout_seconds` 到达后在 `deadline + 5s` 内终止；
   - `manager.cancel_task` 在任务未于等待窗口内退出时返回 `cancelled=False, cancel_state="requested"`，退出后返回 `cancelled=True, cancel_state="done"`。
3. **Worktree 2 必须覆盖的新增单测（`tests/test_p0_state_and_server.py`）**：
   - 两个 `TaskStore` 实例交错 `create_task` / `update_task`（模拟跨进程合并），双方任务 0 丢失；
   - 实例 A（存活 PID）的 `running` 任务在实例 B 启动加载时不会被误标为 `interrupted`；死亡 PID 的 `running` 任务会被正确标为 `interrupted`；
   - 损坏的 `tasks.json` 触发 `.corrupt.*` 备份而不静默丢失；
   - `server.py` 中 `worktree_cleanup` 传入 `force="false"` / `delete_branch="false"` 绝不触发强制删除（拒绝或保留未提交修改）；
   - `benchmark.py` deadline 超时后对未完成候选调用 `cancel_task`。
