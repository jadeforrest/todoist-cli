import Foundation

/// One physical key press as `KeyCommand.from` sees it.
public struct Press: Equatable, Sendable {
    public var keyCode: UInt16
    public var characters: String?
    public var modified: Bool
    public var optionOnly: Bool

    /// A character key with no ⌘/⌃/⌥ held.
    public static func char(_ c: String) -> Press { Press(keyCode: 0xFFFF, characters: c, modified: false, optionOnly: false) }
    /// A special key by key code, nothing held.
    public static func code(_ code: UInt16) -> Press { Press(keyCode: code, characters: nil, modified: false, optionOnly: false) }
    /// A special key with ⌥ alone held.
    public static func option(_ code: UInt16) -> Press { Press(keyCode: code, characters: nil, modified: true, optionOnly: true) }

    public var command: KeyCommand? {
        KeyCommand.from(keyCode: keyCode, characters: characters, modified: modified, optionOnly: optionOnly)
    }
}

public enum ShortcutGroup: String, CaseIterable, Sendable {
    case navigate = "Move around"
    case card = "Selected card"
    case tasks = "Tasks and time"
    case planner = "Planner"
    case view = "View"
}

/// One row of the help overlay. `bindings` are the board keys behind it (each must
/// produce its command); menu shortcuts (⌘…) have none, because SwiftUI's menu in
/// `TodoneApp` owns them.
public struct Shortcut: Equatable, Sendable {
    public var keys: String
    public var title: String
    public var group: ShortcutGroup
    public var bindings: [(press: Press, command: KeyCommand)]

    public static func == (a: Shortcut, b: Shortcut) -> Bool {
        a.keys == b.keys && a.title == b.title && a.group == b.group
    }
}

/// The single list of shortcuts: the help overlay shows it, and tests check that it
/// covers every key `KeyCommand.from` recognises.
public enum Shortcuts {
    private static func board(_ keys: String, _ title: String, _ group: ShortcutGroup,
                              _ bindings: [(Press, KeyCommand)]) -> Shortcut {
        Shortcut(keys: keys, title: title, group: group, bindings: bindings.map { (press: $0.0, command: $0.1) })
    }

    private static func menu(_ keys: String, _ title: String, _ group: ShortcutGroup) -> Shortcut {
        Shortcut(keys: keys, title: title, group: group, bindings: [])
    }

    public static let all: [Shortcut] = [
        board("j  ↓", "Next card", .navigate, [(.char("j"), .next), (.code(KeyCommand.downKey), .next)]),
        board("k  ↑", "Previous card", .navigate, [(.char("k"), .previous), (.code(KeyCommand.upKey), .previous)]),
        board("Return", "Unfold or fold the card", .card, [(.code(KeyCommand.returnKey), .toggle), (.code(KeyCommand.enterKey), .toggle)]),
        board("e", "Edit the title (unfolds the card)", .card, [(.char("e"), .edit)]),
        board("1 – 4", "Set priority P1–P4", .card, (1...4).map { (.char(String($0)), .priority($0)) }),
        board("⌥↑  ⌥↓", "Move the card up or down its list", .card,
              [(.option(KeyCommand.upKey), .moveUp), (.option(KeyCommand.downKey), .moveDown)]),
        board("Esc", "Fold the card, or drop the selection", .card, [(.code(KeyCommand.escapeKey), .collapse)]),
        board("?", "Show this help", .navigate, [(.char("?"), .help)]),
        menu("⌘N", "New task", .tasks),
        menu("⌘L", "Log time", .tasks),
        menu("⌘R", "Refresh tasks and calendar", .view),
        menu("⌘P", "Show or hide the planner", .planner),
        menu("⇧⌘P", "Propose a plan", .planner),
        menu("⌘↩", "Confirm the plan", .planner),
        menu("⌘+  ⌘-  ⌘0", "Bigger, smaller, default text", .view),
    ]

    /// The rows of each group, groups in display order, empty groups left out.
    public static var grouped: [(group: ShortcutGroup, rows: [Shortcut])] {
        ShortcutGroup.allCases.compactMap { group in
            let rows = all.filter { $0.group == group }
            return rows.isEmpty ? nil : (group, rows)
        }
    }
}

/// Whether the board's key handling applies at all right now.
public enum KeyGate {
    /// False while typing in a text field (a `?` there is just a character), while
    /// a sheet is up, or when the main window isn't the one receiving the key.
    public static func accepts(isMainWindow: Bool, sheetOpen: Bool, typing: Bool) -> Bool {
        isMainWindow && !sheetOpen && !typing
    }
}
