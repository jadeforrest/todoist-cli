import Foundation
import XCTest
@testable import TodoneCore

final class MarkdownTests: XCTestCase {
    func testPlainLinesStayOneParagraphWithTheirBreaks() {
        XCTAssertEqual(Markdown.blocks("one\ntwo\n\nthree"), [.paragraph("one\ntwo"), .paragraph("three")])
    }

    func testCopyTextIsTheCommentSourceUnchanged() {
        let text = "first line\nsecond line\n\n- one\n- two\n\n```\nlet x = 1\n\nlet y = 2\n```\nlast\n"
        XCTAssertEqual(Markdown.copyText(for: text), text)
        XCTAssertEqual(Markdown.copyText(for: "a\r\nb"), "a\r\nb")
        XCTAssertEqual(Markdown.copyText(for: ""), "")
    }

    func testEveryBlockKind() {
        let text = """
        # Title
        ### Small
        Intro with **bold**
        - a
          - nested
        * star
        + plus
        - [ ] open
        - [x] done
        1. first
        12) twelfth
        > quoted
        > more
        ---
        ```
        let x = 1
          indented
        ```
        """
        XCTAssertEqual(Markdown.blocks(text), [
            .heading(level: 1, text: "Title"),
            .heading(level: 3, text: "Small"),
            .paragraph("Intro with **bold**"),
            .listItem(depth: 0, marker: "•", text: "a"),
            .listItem(depth: 1, marker: "•", text: "nested"),
            .listItem(depth: 0, marker: "•", text: "star"),
            .listItem(depth: 0, marker: "•", text: "plus"),
            .listItem(depth: 0, marker: "☐", text: "open"),
            .listItem(depth: 0, marker: "☑", text: "done"),
            .listItem(depth: 0, marker: "1.", text: "first"),
            .listItem(depth: 0, marker: "12.", text: "twelfth"),
            .quote("quoted\nmore"),
            .rule,
            .code("let x = 1\n  indented"),
        ])
    }

    func testLookalikesStayText() {
        for line in ["#hashtag", "*emphasis* here", "**bold** start", "-dash", "3.14 is pi", "1234567890. too long", "--"] {
            XCTAssertEqual(Markdown.blocks(line), [.paragraph(line)], line)
        }
    }

    func testUnclosedFenceRunsToTheEnd() {
        XCTAssertEqual(Markdown.blocks("before\n```\n# not a heading\n- not a list"),
                       [.paragraph("before"), .code("# not a heading\n- not a list")])
    }

    func testEmptyQuoteLinesVanish() {
        XCTAssertEqual(Markdown.blocks(">\n> a\n>"), [.quote("a")])
        XCTAssertEqual(Markdown.blocks(">"), [])
    }

    func testCRLFIsOneBreak() {
        XCTAssertEqual(Markdown.blocks("a\r\nb"), [.paragraph("a\nb")])
    }

    func testInlineRendersAndFallsBack() {
        XCTAssertEqual(String(Markdown.inline("**Call** [Ana](https://x.com)").characters), "Call Ana")
        XCTAssertEqual(String(Markdown.inline("plain *").characters), "plain *")
        XCTAssertEqual(String(Markdown.inline("").characters), "")
    }

    // MARK: Properties over generated input

    /// Lines built from the pieces Markdown cares about, so generated text hits every branch.
    private static let fragments = [
        "", " ", "  ", "\t", "#", "## ", "####### ", "- ", "* ", "+ ", "1. ", "10) ", "99999999999. ",
        "> ", ">", "```", "---", "***", "_ _ _", "[ ] ", "[x] ", "word", "**b**", "`c`", "[l](u)", "é", "😀",
    ]

    private func randomText(_ rng: inout SeededRandom) -> String {
        (0..<Int.random(in: 0...12, using: &rng)).map { _ in
            (0..<Int.random(in: 0...4, using: &rng)).map { _ in Self.fragments.randomElement(using: &rng)! }.joined()
        }.joined(separator: Bool.random(using: &rng) ? "\n" : "\r\n")
    }

    /// Outside code fences no block is empty-handed: paragraphs and quotes always hold
    /// text, depths are never negative, and no typed word is lost.
    func testGeneratedTextKeepsEveryWordAndNeverMakesEmptyBlocks() {
        var rng = SeededRandom(seed: 20261120)
        for _ in 0..<3000 {
            let text = randomText(&rng)
            let blocks = Markdown.blocks(text)
            var rendered = ""
            for block in blocks {
                switch block {
                case .paragraph(let t), .quote(let t):
                    XCTAssertFalse(t.isEmpty, text)
                    rendered += t
                case .heading(let level, let t):
                    XCTAssertTrue((1...6).contains(level), text)
                    rendered += t
                case .listItem(let depth, _, let t):
                    XCTAssertGreaterThanOrEqual(depth, 0, text)
                    rendered += t
                case .code(let t): rendered += t
                case .rule: break
                }
            }
            // A fence line's info string (```swift) is a language tag, not text.
            let typed = text.components(separatedBy: .newlines)
                .filter { !$0.trimmingCharacters(in: .whitespaces).hasPrefix("```") }.joined(separator: "\n")
            XCTAssertEqual(typed.components(separatedBy: "word").count, rendered.components(separatedBy: "word").count,
                           "lost a word in \(text.debugDescription)")
        }
    }

    /// Text with no Markdown at all comes back as paragraphs of exactly its lines.
    func testGeneratedPlainTextIsJustParagraphs() {
        var rng = SeededRandom(seed: 7)
        let words = ["Call", "Ana", "about", "the", "Q3", "plan", "3.14", "#tag", "a-b"]
        for _ in 0..<1000 {
            let lines = (0..<Int.random(in: 1...6, using: &rng)).map { _ in
                (1...Int.random(in: 1...5, using: &rng)).map { _ in words.randomElement(using: &rng)! }.joined(separator: " ")
            }
            XCTAssertEqual(Markdown.blocks(lines.joined(separator: "\n")), [.paragraph(lines.joined(separator: "\n"))])
        }
    }
}

/// SplitMix64, so generated cases are the same on every run.
struct SeededRandom: RandomNumberGenerator {
    private var state: UInt64
    init(seed: UInt64) { state = seed }
    mutating func next() -> UInt64 {
        state &+= 0x9E37_79B9_7F4A_7C15
        var z = state
        z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
        z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
        return z ^ (z >> 31)
    }
}
