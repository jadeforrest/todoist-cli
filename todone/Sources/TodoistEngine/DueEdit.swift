/// Changing a task's due date from typed text without losing its recurrence.
///
/// Todoist's REST `due_string` replaces the whole due object, so typing "fri" on an `every! 7 days` task
/// silently turns it into a one-off task (see docs/recurring-tasks.md). Here a date typed for a recurring
/// task moves just this occurrence, through the same Sync call a drag uses, and keeps the rule. Text that is
/// itself a rule, or clears the date, still goes to Todoist as typed: replacing the rule is what was asked.
///
/// Only dates `DueText` can read are accepted for a recurring task. Anything else is refused rather than
/// handed to Todoist's parser, because the only way to get Todoist to read it would drop the rule.
public enum DueEdit: Equatable {
    case asTyped(String)
    case move(to: Day, rule: String)

    /// A task's due date as Todoist describes it.
    public struct Due {
        public let isRecurring: Bool
        public let rule: String
        public let hasTime: Bool

        public init(isRecurring: Bool, rule: String, hasTime: Bool) {
            (self.isRecurring, self.rule, self.hasTime) = (isRecurring, rule, hasTime)
        }
    }

    /// How to apply the typed `text` without dropping the task's rule. Refuses when the task is recurring and
    /// the text names a date that can't be written while keeping the rule.
    public static func plan(_ due: Due, text: String, today: Day) throws -> DueEdit {
        if !due.isRecurring || DueText.isRule(text) || DueText.isNoDate(text) { return .asTyped(text) }
        if due.hasTime {
            throw refusal("\(quoted(due.rule)) has a time of day, which moving it to another day would drop;"
                + " edit the rule instead (type one starting with 'every')")
        }
        if !Recurrence.isWritable(due.rule) {
            throw refusal("moving one occurrence of \(quoted(due.rule)) would shift the whole series")
        }
        guard let target = DueText.occurrence(text, today: today) else {
            throw refusal("can't tell which day \(quoted(trimmed(text))) means without dropping the rule"
                + " \(quoted(due.rule)); type a date like 'Dec 5', 'fri' or 2026-12-05,"
                + " or a new rule starting with 'every'")
        }
        if target < today { throw refusal("can't move a task into the past") }
        return .move(to: target, rule: due.rule)
    }

    private static func refusal(_ message: String) -> Refusal {
        Refusal(kind: "due_edit", message: message)
    }
}
