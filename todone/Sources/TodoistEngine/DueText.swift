/// Reading what someone typed as a due date.
public enum DueText {
    static let weekdays = [
        "mon": 0, "monday": 0,
        "tue": 1, "tues": 1, "tuesday": 1,
        "wed": 2, "weds": 2, "wednesday": 2,
        "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
        "fri": 4, "friday": 4,
        "sat": 5, "saturday": 5,
        "sun": 6, "sunday": 6,
    ]
    static let months = [
        "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
        "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
        "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11,
        "dec": 12, "december": 12,
    ]
    private static let relative = ["today": 0, "tod": 0, "tomorrow": 1, "tom": 1]
    private static let ruleWords: Set<String> = [
        "every", "each", "daily", "weekly", "monthly", "yearly", "annually", "biweekly", "quarterly",
    ]

    /// Whether Todoist would read `text` as a recurrence ("every fri", "daily"), not a single date.
    public static func isRule(_ text: String) -> Bool {
        runs(text).contains { ruleWords.contains($0.word) }
    }

    /// "no date" or "no due date".
    public static func isNoDate(_ text: String) -> Bool {
        let words = lowercasedWords(text)
        return !text.contains(",") && (words == ["no", "date"] || words == ["no", "due", "date"])
    }

    /// The single day `text` names, or nil if it isn't one of the forms read here.
    ///
    /// Read: today/tod, tomorrow/tom, a weekday name (the next one after today), "in N days|weeks",
    /// 2026-12-05, "Dec 5", "5 Dec", either with a year. A month and day without a year is the next one on
    /// or after today. Not read (nil): "next fri", 12/5 (its order depends on a Todoist setting), times,
    /// and a weekday that is today (Todoist and people disagree on which day that means).
    public static func occurrence(_ text: String, today: Day) -> Day? {
        let words = lowercasedWords(text)
        switch words.count {
        case 1: return oneWord(words[0], today: today)
        case 2: return monthAndDay(words[0], words[1], year: nil, today: today)
        case 3 where words[0] == "in": return ahead(words[1], unit: words[2], today: today)
        case 3: return monthAndDay(words[0], words[1], year: words[2], today: today)
        default: return nil
        }
    }

    private static func oneWord(_ word: String, today: Day) -> Day? {
        if let days = relative[word] { return today.adding(days: days) }
        if let weekday = weekdays[word] {
            let ahead = (weekday - today.weekday + 7) % 7
            return ahead == 0 ? nil : today.adding(days: ahead)
        }
        return Day(iso: word)
    }

    /// "in 3 days", "in 2 weeks".
    private static func ahead(_ count: String, unit: String, today: Day) -> Day? {
        guard let perUnit = ["day": 1, "days": 1, "week": 7, "weeks": 7][unit],
              let count = number(count, digits: 1...3)
        else { return nil }
        return today.adding(days: count * perUnit)
    }

    /// "dec 5", "5th dec." and so on, in either order.
    private static func monthAndDay(_ a: String, _ b: String, year: String?, today: Day) -> Day? {
        guard let (month, day) = pair(month: a, day: b) ?? pair(month: b, day: a) else { return nil }
        if let year {
            return number(year, digits: 4...4).flatMap { Day(year: $0, month: month, day: day) }
        }
        if let thisYear = Day(year: today.year, month: month, day: day), thisYear >= today { return thisYear }
        return Day(year: today.year + 1, month: month, day: day)
    }

    private static func pair(month: String, day: String) -> (month: Int, day: Int)? {
        let name = month.hasSuffix(".") ? String(month.dropLast()) : month
        let bare = ["st", "nd", "rd", "th"].contains { day.hasSuffix($0) } ? String(day.dropLast(2)) : day
        guard let month = months[name], let day = number(bare, digits: 1...2) else { return nil }
        return (month, day)
    }
}
