/// Lengths of time in whole minutes, and the way they are written: "45m", "2h", "1h05m".
public enum Minutes {
    /// Anything below 1 is "0m".
    public static func text(_ minutes: Int) -> String {
        let (hours, rest) = max(minutes, 0).quotientAndRemainder(dividingBy: 60)
        if hours == 0 { return "\(rest)m" }
        if rest == 0 { return "\(hours)h" }
        return "\(hours)h\(rest < 10 ? "0" : "")\(rest)m"
    }

    /// The minutes in "1h30m", "2h", "45m" or "0". Refuses anything else, and a length no Int can hold; the
    /// refusal carries just the text, without its outer spaces, for the caller to quote.
    public static func reading(_ text: String) throws -> Int {
        let text = trimmed(text)
        if text == "0" { return 0 }
        guard let minutes = read(text) else { throw Refusal(kind: "duration", message: text) }
        return minutes
    }

    /// A Todoist duration, whose unit is "day" or else minutes. Nil if no Int can hold it.
    public static func of(amount: Int, unit: String?) -> Int? {
        guard unit == "day" else { return amount }
        let (minutes, isTooLarge) = amount.multipliedReportingOverflow(by: 24 * 60)
        return isTooLarge ? nil : minutes
    }

    private static func read(_ text: String) -> Int? {
        var rest = Substring(text).unicodeScalars
        let hours = takePart("h", "H", from: &rest)
        let minutes = takePart("m", "M", from: &rest)
        guard rest.isEmpty, hours != nil || minutes != nil else { return nil }
        // Python reads no more digits than this, whatever they come to.
        let digits = 1...4300
        guard let hours = number(hours ?? "0", digits: digits), let minutes = number(minutes ?? "0", digits: digits)
        else { return nil }
        let (whole, isTooLarge) = hours.multipliedReportingOverflow(by: 60)
        let (total, isTooLargeWithMinutes) = whole.addingReportingOverflow(minutes)
        return isTooLarge || isTooLargeWithMinutes ? nil : total
    }

    /// The digits before `unit`, taken off the front of `rest` with it; nil, taking nothing, if they aren't there.
    private static func takePart(_ unit: Unicode.Scalar, _ capital: Unicode.Scalar,
                                 from rest: inout Substring.UnicodeScalarView) -> String? {
        let digits = rest.prefix { digit($0) != nil }
        let after = rest[digits.endIndex...]
        guard !digits.isEmpty, let found = after.first, found == unit || found == capital else { return nil }
        rest = after.dropFirst()
        return String(Substring(digits))
    }
}
