"""Plain titles for tasks and benchmarks."""

from datetime import tzinfo


def format_task_label(
    task_label: str | None,
    *,
    prompt: str = "",
    created_at: float | int | None = None,
    sandbox_mode: str = "workspace-write",
    project_name: str | None = None,
    worker: str | None = None,
    tz: tzinfo | None = None,
) -> str:
    """Keep legacy keyword arguments for callers that still supply metadata."""
    title = " ".join((task_label or "").split())
    if not title:
        title = next((line.strip() for line in prompt.splitlines() if line.strip()), "")
    return title[:60].rstrip()
