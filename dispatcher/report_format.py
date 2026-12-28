"""Compact worker instructions shared by dispatch and same-session revision."""

from .i18n import get_report_locale, normalize_locale

REPORT_FORMAT = """仅输出以下七项，按序≤25行，空项填无，脱敏，以「结论:」开头。仅全部实测通过且无遗留可✅，未执行或部分通过用⚠️。
结论: 结果及能否签收
状态: ✅完成 | ⚠️部分/待核验 | ❌受阻    任务:<id> 轮次:<首轮|返工> 基线:<sha7|无>
做了什么: ≤3条
  仅可写任务有未指定的架构/设计/UX选择时追加≤3个子项「- 自主决策: <选择> | <理由> | <弃用备选>」，升级或范围变更放待裁决。
改动文件: ≤5条路径或无（只读）
验收证据: 实跑命令、exit码、关键结果及git status --porcelain范围核对，逐项引用所给[AC-n]并写exit码或未执行及原因
遗留问题: 风险及下一步
待裁决: 选项、推荐、理由及决策人"""


_FORMATS = {
    "zh": REPORT_FORMAT,
    "en": """Return only these seven fields in order, ≤25 lines. Start with Conclusion: and use None for empty fields. Redact secrets. Use ✅ only if all checks ran and passed with no open issues, ⚠️ for skipped or partial checks.
Conclusion: outcome and readiness for sign-off
Status: ✅Complete | ⚠️Partial/unverified | ❌Blocked    Task:<id> Round:<initial|revision> Baseline:<sha7|None>
Changes: ≤3 items
  Only for writable tasks with unspecified architecture/design/UX choices, add ≤3 sub-bullets "- Autonomous decision: <choice> | <reason> | <rejected alternative>". Put escalations and scope changes in Pending.
Files: ≤5 paths or None (read-only)
Verification: actual commands, exit codes, key results and git status --porcelain scope check. Cite each supplied [AC-n] with exit code or Not run and reason.
Open issues: risks and next steps
Pending: options, recommendation, rationale and decision maker""",
    "ja": """次の7項目のみを順に25行以内で記載。「結論:」で始め、空欄は「なし」とし、機密情報は伏せる。全項目を実行して合格し、残課題がない場合のみ✅、未実行や一部合格は⚠️。
結論: 結果と承認の可否
状態: ✅完了 | ⚠️一部完了・要確認 | ❌進行不可    タスク:<id> 回次:<初回|再作業> 基準:<sha7|なし>
実施内容: 3件以内
  書き込み可能な作業で、指示のない構成・設計・UXの判断をした場合のみ「- 自主判断: <選択> | <理由> | <見送った案>」を3件まで追加。上位者への相談や範囲変更は「要判断」に記載。
変更ファイル: パス5件以内、または「なし（読み取り専用）」
検証結果: 実行コマンド、exitコード、主な結果とgit status --porcelainによる範囲確認。指定された各[AC-n]にexitコードまたは未実行の理由を記載。
残課題: リスクと次の対応
要判断: 選択肢、推奨案、理由と決定者""",
}


def get_report_format(locale: str | None = None) -> str:
    return _FORMATS[normalize_locale(locale) or get_report_locale()]


def revision_reminder(locale: str | None = None) -> str:
    language = normalize_locale(locale) or get_report_locale()
    if language == "en":
        return ("Keep the original seven fields (≤25 lines), starting with Conclusion: "
                "Address each issue ID with retest evidence and cite every supplied [AC-n] with exit code or Not run and reason.")
    if language == "ja":
        return "再作業も初回と同じ7項目（25行以内）で「結論:」から始め、各問題IDへの対応と再検証結果、各[AC-n]のexitコードまたは未実行の理由を記載。"
    return "返工仍按首轮七项格式（≤25行），结论: 开头，逐项回应问题ID并附复验证据，所给[AC-n]逐项写exit码或未执行及原因。"
