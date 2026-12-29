/// A calendar day with no time or time zone, in the Gregorian calendar, years 1 to 9999.
public struct Day: Equatable, Comparable {
    public let year: Int
    public let month: Int
    public let day: Int

    /// Nil when there is no such day, such as February 30.
    public init?(year: Int, month: Int, day: Int) {
        guard (1...9999).contains(year), (1...12).contains(month),
              day >= 1, day <= Self.length(ofMonth: month, in: year)
        else { return nil }
        (self.year, self.month, self.day) = (year, month, day)
    }

    /// Reads exactly YYYY-MM-DD.
    public init?(iso text: String) {
        let parts = text.split(separator: "-", omittingEmptySubsequences: false).map(String.init)
        guard parts.count == 3,
              let year = number(parts[0], digits: 4...4),
              let month = number(parts[1], digits: 2...2),
              let day = number(parts[2], digits: 2...2)
        else { return nil }
        self.init(year: year, month: month, day: day)
    }

    public var iso: String {
        func padded(_ value: Int, _ width: Int) -> String {
            String(repeating: "0", count: width - String(value).count) + String(value)
        }
        return "\(padded(year, 4))-\(padded(month, 2))-\(padded(day, 2))"
    }

    /// Monday is 0, Sunday is 6.
    public var weekday: Int { (daysSinceYearOne + 6) % 7 }

    /// Nil past the year 9999.
    public func adding(days: Int) -> Day? {
        var (year, month, day) = (year, month, day + days)
        while day > Self.length(ofMonth: month, in: year) {
            day -= Self.length(ofMonth: month, in: year)
            (year, month) = month == 12 ? (year + 1, 1) : (year, month + 1)
        }
        return Day(year: year, month: month, day: day)
    }

    public static func < (a: Day, b: Day) -> Bool {
        (a.year, a.month, a.day) < (b.year, b.month, b.day)
    }

    /// January 1 of year 1, a Monday, is day 1.
    private var daysSinceYearOne: Int {
        let past = year - 1
        let earlierMonths = (1..<month).reduce(0) { $0 + Self.length(ofMonth: $1, in: year) }
        return past * 365 + past / 4 - past / 100 + past / 400 + earlierMonths + day
    }

    private static func length(ofMonth month: Int, in year: Int) -> Int {
        switch month {
        case 2: return isLeap(year) ? 29 : 28
        case 4, 6, 9, 11: return 30
        default: return 31
        }
    }

    private static func isLeap(_ year: Int) -> Bool {
        year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)
    }
}
