from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from imgvault.core.repository import Repository
from imgvault.paths import vault_dir


@dataclass(slots=True)
class ResumePlan:
    ok: bool
    root: str
    run_id: int | None = None
    status: str = ""
    phase: str = ""
    pending_count: int = 0
    completed_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    groups: int = 0
    aliases: int = 0
    deltas: int = 0
    cleaned: int = 0
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def plan_resume(
    root: str | os.PathLike[str],
    run_id: int | None = None,
) -> ResumePlan:
    root_path = Path(os.path.abspath(os.fspath(root)))
    plan = ResumePlan(ok=False, root=str(root_path))
    manifest = vault_dir(root_path) / "manifest.sqlite3"
    if not manifest.is_file():
        plan.problems.append("当前目录没有 manifest.sqlite3。")
        return plan

    try:
        repo = Repository(str(manifest), readonly=True)
    except Exception as exc:
        plan.problems.append(f"无法打开清单数据库：{exc}")
        return plan

    try:
        selected = run_id if run_id is not None else repo.latest_run(str(root_path))
        if selected is None:
            plan.problems.append("没有可续跑的运行记录。")
            return plan
        plan.run_id = int(selected)
        run = repo.get_run(plan.run_id)
        if run is None:
            plan.problems.append("运行记录不存在。")
            return plan
        plan.status = str(run.get("status") or "")
        plan.phase = str(run.get("phase") or "")
        if _norm(str(run.get("root") or "")) != _norm(root_path):
            plan.problems.append("运行记录的根目录与当前目录不一致。")
            return plan
        if plan.status == "completed" or plan.phase in ("ready", "cleaned"):
            plan.problems.append("该运行已经完成，没有可续跑的阶段。")
            return plan

        plan.groups = int(
            repo.conn.execute(
                "SELECT COUNT(*) AS n FROM groups WHERE run_id=?", (plan.run_id,)
            ).fetchone()["n"]
        )
        plan.aliases = int(
            repo.conn.execute(
                """SELECT COUNT(*) AS n FROM aliases a
                   JOIN assets s ON s.id=a.asset_id WHERE s.run_id=?""",
                (plan.run_id,),
            ).fetchone()["n"]
        )
        plan.deltas = int(
            repo.conn.execute(
                "SELECT COUNT(*) AS n FROM assets WHERE run_id=? AND kind='delta'",
                (plan.run_id,),
            ).fetchone()["n"]
        )
        plan.cleaned = int(
            repo.conn.execute(
                "SELECT COUNT(*) AS n FROM sources WHERE run_id=? AND cleanup_state='done'",
                (plan.run_id,),
            ).fetchone()["n"]
        )
        sources = repo.get_sources_for_run(plan.run_id)
        for source in sources:
            if source.status == "pending":
                plan.pending_count += 1
            elif source.status == "success":
                plan.completed_count += 1
            elif source.status == "failed":
                plan.failed_count += 1
            elif source.status == "skipped":
                plan.skipped_count += 1
            elif source.status == "alias":
                plan.problems.append("运行包含已完成的完全重复合并，暂不支持续跑。")
                break

        if plan.groups:
            plan.problems.append("运行已生成相似分组，暂不支持续跑。")
        if plan.aliases:
            plan.problems.append("运行已完成完全重复合并，暂不支持续跑。")
        if plan.deltas:
            plan.problems.append("运行已生成差异存储，暂不支持续跑。")
        if plan.cleaned:
            plan.problems.append("运行已有源文件清理动作，禁止续跑。")
        if plan.pending_count == 0 and not plan.problems:
            plan.problems.append("没有未完成的图片；如需重新分析，请开始新处理。")
        if sources and plan.pending_count:
            plan.warnings.append(
                f"{plan.completed_count} 张已完成资产将在续跑前重新验证；"
                "验证失败的项目会重新处理。"
            )
    except Exception as exc:
        plan.problems.append(f"读取续跑信息失败：{exc}")
    finally:
        repo.close()

    plan.ok = not plan.problems
    return plan


def _norm(value: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(value)))