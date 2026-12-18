import CoreGraphics

/// Window widths for the today view alone and for the full planner.
/// The numbers mirror the view sizes in the app; text-sized parts (the panels
/// and the today column) grow with the text size `scale`, padding does not.
public enum WindowLayout {
    /// A day column, the tray or the inbox at the default text size.
    public static let panelWidth: CGFloat = 250
    /// The today column's width range at the default text size.
    public static let todayMinWidth: CGFloat = 380
    public static let todayMaxWidth: CGFloat = 460

    /// The normal (portrait) window's width at the default text size.
    public static let defaultWidth: CGFloat = 580
    /// The normal window's default height; it doesn't scale with text size.
    public static let defaultHeight: CGFloat = 800

    /// The normal window: just the today column.
    public static func narrowWidth(scale: CGFloat = 1) -> CGFloat { defaultWidth * scale }

    /// Bump when the default size changes again and should be applied once more.
    public static let migrationVersion = 1

    /// The one-time move of an existing install to the default size. nil when
    /// already done; otherwise the default-size frame (clamped to `visible`),
    /// keeping `current`'s top-left corner and pulled back onto the screen.
    public static func defaultMigrationFrame(migrated: Bool, current: CGRect, visible: CGRect,
                                             scale: CGFloat = 1) -> CGRect? {
        if migrated { return nil }
        let w = min(narrowWidth(scale: scale), visible.width)
        let h = min(defaultHeight, visible.height)
        let x = max(visible.minX, min(current.minX, visible.maxX - w))
        // AppKit's origin is bottom-left: keep the top edge where it was.
        let top = min(visible.maxY, max(visible.minY + h, current.maxY))
        return CGRect(x: x, y: top - h, width: w, height: h)
    }

    private static let padding: CGFloat = 16
    private static let gap: CGFloat = 10

    /// Inbox panel, today column, every day column and the tray, side by side.
    public static func wideWidth(dayColumns: Int, scale: CGFloat = 1) -> CGFloat {
        let panel = panelWidth * scale + padding
        let inbox = panel + 2 * gap + 1
        let today = todayMaxWidth * scale + 1
        let board = 2 * gap + CGFloat(dayColumns + 1) * panel + CGFloat(dayColumns) * gap
        return inbox + today + board
    }

    public static func width(planner: Bool, dayColumns: Int, scale: CGFloat = 1) -> CGFloat {
        planner ? wideWidth(dayColumns: dayColumns, scale: scale) : narrowWidth(scale: scale)
    }

    /// The window frame at `width`: same top-left corner and height, but pulled
    /// left (and no wider than the screen) so it stays fully visible.
    public static func frame(current: CGRect, screen: CGRect, width: CGFloat) -> CGRect {
        let w = min(width, screen.width)
        let x = max(screen.minX, min(current.minX, screen.maxX - w))
        return CGRect(x: x, y: current.minY, width: w, height: current.height)
    }
}
