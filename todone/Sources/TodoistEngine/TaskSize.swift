/// The size written in a task's title: "30m", "[3h]", "1h30m", "1.5h".
public enum TaskSize {
    /// Minutes from the last contiguous run of size tokens in the title, or nil.
    ///
    /// "1h30m" is one contiguous run (90m): the second token is accepted even though it's glued to the
    /// first, specifically because it's glued to a *previously accepted* token rather than to arbitrary word
    /// characters. "5m walk, 2h drive" has two separate tokens with a gap between them; only the last ("2h")
    /// is used, so an incidental number earlier in the title can't corrupt the estimate. "Q3h1" matches
    /// nothing: "3h" is glued to the leading "Q" and isn't preceded by an accepted token, so it's dropped.
    /// Decimals are read whole ("1.5h" is 90m), rounded to the nearest minute, halves to the even one.
    ///
    /// A Double, because a title can hold a number no Int can. One too large even for that is refused.
    public static func inTitle(_ title: String) throws -> Double? {
        guard let run = lastRun(in: Array(title.unicodeScalars)) else { return nil }
        let total = compensatedSum(run.map(\.minutes))
        guard total.isFinite else {
            throw Refusal(kind: "overflow", message: "cannot convert float infinity to integer")
        }
        return total.rounded(.toNearestOrEven)
    }

    /// `title` with its size set to `minutes`: the last run of size tokens is replaced, or " [1h30m]" is
    /// appended when the title has none. The result always reads back as `minutes` through `inTitle`.
    public static func settingHint(in title: String, to minutes: Int) -> String {
        let hint = Minutes.text(minutes)
        let scalars = Array(title.unicodeScalars)
        guard let run = lastRun(in: scalars), let first = run.first, let last = run.last else {
            return trimmedStart("\(trimmedEnd(title)) [\(hint)]")
        }
        return string(scalars[..<first.start]) + hint + string(scalars[last.end...])
    }

    /// A number and its unit, at `start..<end` in the title's scalars.
    private struct Token {
        let start: Int
        let end: Int
        let number: ArraySlice<Unicode.Scalar>
        let isHours: Bool

        /// Read only when it's needed: a number too large to read is still a token to replace.
        var minutes: Double {
            let ascii = number.map { digit($0).map(String.init) ?? "." }.joined()
            let value = Double(ascii) ?? .infinity
            return isHours ? value * 60 : value
        }
    }

    /// The last run of tokens with nothing between them.
    private static func lastRun(in title: [Unicode.Scalar]) -> [Token]? {
        var run: [Token] = []
        var position = title.startIndex
        while position < title.endIndex {
            guard digit(title[position]) != nil else {
                position += 1
                continue
            }
            let isGlued = run.last?.end == position
            guard let token = token(in: title, at: position), isGlued || isWordStart(position, in: title) else {
                // No later digit of the same number can start a token either.
                position = endOfDigits(in: title, from: position)
                continue
            }
            if !isGlued { run = [] }
            run.append(token)
            position = token.end
        }
        return run.isEmpty ? nil : run
    }

    /// Whether a number at `position` is glued neither to a word ("Q3h") nor to a point (".5h").
    private static func isWordStart(_ position: Int, in title: [Unicode.Scalar]) -> Bool {
        guard let before = title[..<position].last else { return true }
        return !isAlphanumeric(before) && before != "."
    }

    /// The token whose number starts at `start`. No space before the unit, and no letter after it ("v2house").
    private static func token(in title: [Unicode.Scalar], at start: Int) -> Token? {
        var end = endOfDigits(in: title, from: start)
        if title[end...].first == "." {
            let fraction = endOfDigits(in: title, from: end + 1)
            if fraction > end + 1 { end = fraction }
        }
        let rest = title[end...]
        guard let unit = rest.first, "hHmM".unicodeScalars.contains(unit) else { return nil }
        if let after = rest.dropFirst().first, isLatinLetter(after) { return nil }
        return Token(start: start, end: end + 1, number: title[start..<end], isHours: unit == "h" || unit == "H")
    }

    private static func endOfDigits(in title: [Unicode.Scalar], from start: Int) -> Int {
        title[start...].firstIndex { digit($0) == nil } ?? title.endIndex
    }

    /// A to Z in either case, and the four other letters that equal one of them when case is ignored:
    /// dotted capital I, dotless i, long s and the Kelvin sign.
    private static func isLatinLetter(_ scalar: Unicode.Scalar) -> Bool {
        switch scalar {
        case "a"..."z", "A"..."Z", "\u{130}", "\u{131}", "\u{17F}", "\u{212A}": return true
        default: return false
        }
    }

    /// Neumaier's sum, which adds back what each addition rounds off. A plain sum can land on the other side
    /// of a half: 0.1 + 2.2 + 0.2 comes to 2.5000000000000004. No value may be negative.
    private static func compensatedSum(_ values: [Double]) -> Double {
        var sum = 0.0
        var lost = 0.0
        for value in values {
            let next = sum + value
            lost += (max(sum, value) - next) + min(sum, value)
            sum = next
        }
        // Once the sum is infinite, what was lost is not a number.
        return lost.isFinite ? sum + lost : sum
    }

    private static func string(_ scalars: ArraySlice<Unicode.Scalar>) -> String {
        String(String.UnicodeScalarView(scalars))
    }
}
