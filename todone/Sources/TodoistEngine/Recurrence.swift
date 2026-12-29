/// Reading Todoist recurrence rules such as "every! 7 days". See docs/recurring-tasks.md for how the
/// API was seen to behave.
public enum Recurrence {
    /// Whether one occurrence of `rule` can be moved in Todoist without shifting the ones after it.
    ///
    /// `every!` counts from completion, a daily rule has no cadence to shift, and an anchored rule ("every
    /// fri", "every 15th") snaps back to its pattern. Any other rule counts from the current due date, so
    /// moving it would drift the whole series. A rule that isn't recognised is treated the same way, since
    /// leaving the date alone is the move that can't do damage.
    public static func isWritable(_ rule: String) -> Bool {
        let text = trimmed(rule).lowercased()
        if text.hasPrefix("every!") || text == "every day" || text == "daily" { return true }
        let words = runs(text)
        let pairs = Array(zip(words, words.dropFirst()))
        if pairs.contains(where: isInterval) { return false }
        return words.contains { anchors.contains($0.word) || isOrdinal($0.word) }
            || pairs.contains { $0.word == "last" && $0.gap == " " && $1.word == "day" }
    }

    // Whole words: "mon" must not match "month".
    private static let anchors: Set<String> = Set(DueText.weekdays.keys).union(DueText.months.keys).union([
        "weekday", "weekdays", "workday", "workdays", "weekend", "weekends",
    ])

    /// "every 3 " or "every other ".
    private static func isInterval(_ every: Run, _ next: Run) -> Bool {
        every.word == "every" && every.gap == " " && next.gap.hasPrefix(" ")
            && (next.word == "other" || isNumber(next.word))
    }

    /// "15th", "2nd".
    private static func isOrdinal(_ word: String) -> Bool {
        ["st", "nd", "rd", "th"].contains { word.hasSuffix($0) } && isNumber(String(word.dropLast(2)))
    }

    private static func isNumber(_ word: String) -> Bool {
        !word.isEmpty && word.unicodeScalars.allSatisfy { $0.properties.numericType == .decimal }
    }
}
