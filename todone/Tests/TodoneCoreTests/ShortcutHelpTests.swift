import XCTest
@testable import TodoneCore

final class ShortcutHelpTests: XCTestCase {
    private let order = ["a", "b", "c"]

    // MARK: ? opens the help

    func testQuestionMarkIsTheHelpKey() {
        XCTAssertEqual(KeyCommand.from(keyCode: 44, characters: "?", modified: false), .help)
        XCTAssertEqual(Press.char("?").command, .help)
    }

    func testQuestionMarkOpensHelpAndLeavesTheBoardAlone() {
        var state = BoardState(selected: "b", expanded: ["a"])
        let outcome = state.press(.help, order: order)
        XCTAssertTrue(state.help)
        XCTAssertEqual(outcome, .handled)
        XCTAssertEqual(state.selected, "b")
        XCTAssertEqual(state.expanded, ["a"])
    }

    func testHelpOpensWithNothingSelected() {
        var state = BoardState()
        XCTAssertEqual(state.press(.help, order: order), .handled)
        XCTAssertTrue(state.help)
        XCTAssertNil(state.selected)
    }

    // MARK: the table lists every binding

    func testEveryBoundKeyIsInTheTable() {
        var found = Set<String>()
        let characters = (Array("abcdefghijklmnopqrstuvwxyz0123456789") + Array("?/.,;'[]-=`\\")).map(String.init)
        for modified in [false, true] {
            for code in UInt16(0)...127 {
                for chars in [nil] + characters.map { Optional($0) } {
                    let press = Press(keyCode: code, characters: chars, modified: modified, optionOnly: modified)
                    if let command = press.command { found.insert(String(describing: command)) }
                }
            }
        }
        let listed = Set(Shortcuts.all.flatMap(\.bindings).map { String(describing: $0.command) })
        XCTAssertFalse(found.isEmpty)
        XCTAssertEqual(found.subtracting(listed), [], "bound but missing from Shortcuts.all")
        XCTAssertEqual(listed.subtracting(found), [], "listed but not bound")
    }

    func testEveryTableBindingProducesItsCommand() {
        for shortcut in Shortcuts.all {
            for binding in shortcut.bindings {
                XCTAssertEqual(binding.press.command, binding.command, shortcut.title)
            }
        }
    }

    func testEveryCommandIsListed() {
        let commands: [KeyCommand] = [.next, .previous, .toggle, .edit, .collapse, .moveUp, .moveDown, .help]
            + (1...4).map { .priority($0) }
        let listed = Shortcuts.all.flatMap(\.bindings).map(\.command)
        for command in commands { XCTAssertTrue(listed.contains(command), "\(command)") }
    }

    func testMenuShortcutsAreListed() {
        let keys = Shortcuts.all.map(\.keys)
        for menu in ["⌘N", "⌘L", "⌘R", "⌘P", "⇧⌘P", "⌘↩"] { XCTAssertTrue(keys.contains(menu), menu) }
    }

    func testGroupsCoverTheTableInOrderWithoutEmptyOnes() {
        let grouped = Shortcuts.grouped
        XCTAssertEqual(grouped.flatMap(\.rows).count, Shortcuts.all.count)
        XCTAssertTrue(grouped.allSatisfy { !$0.rows.isEmpty })
        XCTAssertEqual(grouped.map(\.group), ShortcutGroup.allCases.filter { g in Shortcuts.all.contains { $0.group == g } })
    }

    // MARK: dismissal restores state, nothing acts meanwhile

    func testAnyKeyDismissesWithoutActing() {
        let commands: [KeyCommand?] = [.next, .previous, .toggle, .edit, .collapse, .moveUp, .moveDown,
                                       .priority(1), .help, nil]
        for command in commands {
            var state = BoardState(selected: "b", expanded: ["a"], editing: "a", help: true)
            let before = state
            let outcome = state.press(command, order: order)
            XCTAssertEqual(outcome, .handled, "\(String(describing: command))")
            XCTAssertNil(outcome.priority)
            XCTAssertNil(outcome.reorder)
            XCTAssertNil(outcome.unfolded)
            var expected = before
            expected.help = false
            XCTAssertEqual(state, expected, "\(String(describing: command))")
        }
    }

    func testOpenThenCloseRestoresTheBoard() {
        var state = BoardState(selected: "c", expanded: ["a", "c"], editing: nil)
        let before = state
        _ = state.press(.help, order: order)
        _ = state.press(.help, order: order)  // ? again closes
        XCTAssertEqual(state, before)
    }

    func testKeysActNormallyOnceClosed() {
        var state = BoardState(selected: "a", help: true)
        _ = state.press(nil, order: order)
        XCTAssertEqual(state.press(.priority(2), order: order).priority, .init(id: "a", priority: 2))
    }

    func testUnboundKeyIsIgnoredWhenHelpIsClosed() {
        var state = BoardState(selected: "a")
        XCTAssertEqual(state.press(nil, order: order), .ignored)
        XCTAssertEqual(state, BoardState(selected: "a"))
    }

    // MARK: ? while typing is a character

    func testTypingBlocksTheBoardKeys() {
        XCTAssertFalse(KeyGate.accepts(isMainWindow: true, sheetOpen: false, typing: true))
        XCTAssertFalse(KeyGate.accepts(isMainWindow: true, sheetOpen: true, typing: false))
        XCTAssertFalse(KeyGate.accepts(isMainWindow: false, sheetOpen: false, typing: false))
        XCTAssertTrue(KeyGate.accepts(isMainWindow: true, sheetOpen: false, typing: false))
    }
}
