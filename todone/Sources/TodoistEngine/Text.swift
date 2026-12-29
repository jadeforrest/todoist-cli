// Reading typed text word by word. Everything here works on Unicode scalars, not Characters, so a
// combining mark or a carriage return never hides the letter or space next to it.

/// The number `text` spells if it is only digits, and as many of them as `digits` allows.
func number(_ text: String, digits: ClosedRange<Int>) -> Int? {
    guard digits.contains(text.unicodeScalars.count) else { return nil }
    var value = 0
    for scalar in text.unicodeScalars {
        guard scalar.properties.numericType == .decimal, let digit = scalar.properties.numericValue else { return nil }
        value = value * 10 + Int(digit)
    }
    return value
}

/// Lowercased words, split at spaces and commas.
func lowercasedWords(_ text: String) -> [String] {
    text.lowercased().unicodeScalars.split { isSpace($0) || $0 == "," }.map { String($0) }
}

func trimmed(_ text: String) -> String {
    let rest = text.unicodeScalars.drop(while: isSpace)
    return String(String.UnicodeScalarView(rest.reversed().drop(while: isSpace).reversed()))
}

/// `text` in quotes, for a message.
func quoted(_ text: String) -> String {
    let mark = text.contains("'") && !text.contains("\"") ? "\"" : "'"
    return mark + text + mark
}

/// A run of letters, digits and underscores, and whatever separates it from the next one.
struct Run: Equatable {
    var word = ""
    var gap = ""
}

/// The runs in `text`, lowercased. Unlike `lowercasedWords`, punctuation ends a run: "every!" is "every".
func runs(_ text: String) -> [Run] {
    var found: [Run] = []
    for scalar in text.lowercased().unicodeScalars {
        if !isWordScalar(scalar) {
            if !found.isEmpty { found[found.count - 1].gap.unicodeScalars.append(scalar) }
        } else if let last = found.last, last.gap.isEmpty {
            found[found.count - 1].word.unicodeScalars.append(scalar)
        } else {
            found.append(Run(word: String(scalar)))
        }
    }
    return found
}

private func isWordScalar(_ scalar: Unicode.Scalar) -> Bool {
    switch scalar.properties.generalCategory {
    case .uppercaseLetter, .lowercaseLetter, .titlecaseLetter, .modifierLetter, .otherLetter: return true
    default: return scalar == "_" || scalar.properties.numericType != nil
    }
}

private func isSpace(_ scalar: Unicode.Scalar) -> Bool {
    // The separators U+001C to U+001F count as spaces too, as they do in Python.
    scalar.properties.isWhitespace || ("\u{1C}"..."\u{1F}").contains(scalar)
}
