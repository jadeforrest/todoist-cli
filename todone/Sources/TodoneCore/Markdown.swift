import Foundation

/// One block of a Markdown description or comment. Inline syntax (bold, links,
/// code spans) inside `text` is left for `Markdown.inline` to render.
public enum MarkdownBlock: Equatable {
    case paragraph(String)
    case heading(level: Int, text: String)
    /// A bullet, numbered or checkbox item. `marker` is what to draw: "•", "3.", "☐" or "☑".
    case listItem(depth: Int, marker: String, text: String)
    case quote(String)
    case code(String)
    case rule
}

/// The Markdown Todoist titles, descriptions and comments use. SwiftUI's `Text`
/// only renders inline Markdown, so blocks (lists, headings, quotes, code) are
/// split out here and each is drawn on its own.
public enum Markdown {
    /// Inline Markdown as an attributed string; text that doesn't parse stays as typed.
    public static func inline(_ text: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        return (try? AttributedString(markdown: text, options: options)) ?? AttributedString(text)
    }

    /// What the Copy action puts on the clipboard for a comment: its Markdown
    /// source exactly as stored, so line breaks and blank lines survive a paste.
    public static func copyText(for source: String) -> String { source }

    public static func blocks(_ text: String) -> [MarkdownBlock] {
        var parser = BlockParser()
        for line in text.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n") {
            parser.add(line)
        }
        return parser.finish()
    }
}

private struct BlockParser {
    private var blocks: [MarkdownBlock] = []
    private var paragraph: [String] = []
    private var quote: [String] = []
    /// Lines of an open ``` fence, or nil outside one.
    private var code: [String]?

    mutating func add(_ line: String) {
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        if code != nil {
            if trimmed.hasPrefix("```") { flushCode() } else { code!.append(line) }
            return
        }
        if trimmed.hasPrefix("```") {
            flushText()
            code = []
        } else if trimmed.isEmpty {
            flushText()
        } else if let quoted = Self.quoted(trimmed) {
            flushParagraph()
            quote.append(quoted)
        } else if let block = Self.lineBlock(line, trimmed: trimmed) {
            flushText()
            blocks.append(block)
        } else {
            flushQuote()
            paragraph.append(trimmed)
        }
    }

    mutating func finish() -> [MarkdownBlock] {
        flushText()
        if code != nil { flushCode() }  // an unclosed fence runs to the end
        return blocks
    }

    private mutating func flushText() {
        flushParagraph()
        flushQuote()
    }

    private mutating func flushParagraph() {
        if !paragraph.isEmpty { blocks.append(.paragraph(paragraph.joined(separator: "\n"))) }
        paragraph = []
    }

    private mutating func flushQuote() {
        let text = quote.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.isEmpty { blocks.append(.quote(text)) }
        quote = []
    }

    private mutating func flushCode() {
        blocks.append(.code((code ?? []).joined(separator: "\n")))
        code = nil
    }

    private static func quoted(_ trimmed: String) -> String? {
        guard trimmed.hasPrefix(">") else { return nil }
        return String(trimmed.dropFirst()).trimmingCharacters(in: .whitespaces)
    }

    /// A heading, rule or list item: blocks that are always one line.
    private static func lineBlock(_ line: String, trimmed: String) -> MarkdownBlock? {
        if let heading = heading(trimmed) { return heading }
        if isRule(trimmed) { return .rule }
        return listItem(line, trimmed: trimmed)
    }

    private static func heading(_ trimmed: String) -> MarkdownBlock? {
        let hashes = trimmed.prefix { $0 == "#" }.count
        guard (1...6).contains(hashes) else { return nil }
        let rest = trimmed.dropFirst(hashes)
        guard rest.isEmpty || rest.first == " " else { return nil }
        return .heading(level: hashes, text: rest.trimmingCharacters(in: .whitespaces))
    }

    private static func isRule(_ trimmed: String) -> Bool {
        let chars = trimmed.filter { $0 != " " }
        guard chars.count >= 3, let first = chars.first, "-*_".contains(first) else { return false }
        return chars.allSatisfy { $0 == first }
    }

    private static func listItem(_ line: String, trimmed: String) -> MarkdownBlock? {
        guard let (marker, rest) = bullet(trimmed) ?? numbered(trimmed) else { return nil }
        let indent = line.prefix { $0 == " " || $0 == "\t" }
            .reduce(0) { $0 + ($1 == "\t" ? 4 : 1) }
        let (box, text) = checkbox(rest, marker: marker)
        return .listItem(depth: indent / 2, marker: box, text: text)
    }

    private static func bullet(_ trimmed: String) -> (String, String)? {
        guard let first = trimmed.first, "-*+".contains(first), trimmed.dropFirst().first == " " else { return nil }
        return ("•", String(trimmed.dropFirst(2)))
    }

    private static func numbered(_ trimmed: String) -> (String, String)? {
        let digits = trimmed.prefix { $0.isASCII && $0.isNumber }
        guard (1...9).contains(digits.count) else { return nil }
        let after = trimmed.dropFirst(digits.count)
        guard let dot = after.first, ".)".contains(dot), after.dropFirst().first == " " else { return nil }
        return ("\(digits).", String(after.dropFirst(2)))
    }

    /// `- [ ] x` and `- [x] x` become checkbox items; numbered items keep their number.
    private static func checkbox(_ rest: String, marker: String) -> (String, String) {
        guard marker == "•" else { return (marker, rest) }
        for (box, glyph) in [("[ ] ", "☐"), ("[x] ", "☑"), ("[X] ", "☑")] where rest.hasPrefix(box) {
            return (glyph, String(rest.dropFirst(box.count)))
        }
        return (marker, rest)
    }
}
