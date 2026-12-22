import CoreGraphics

/// The window frame decisions for the planner: fill the screen on entering,
/// put the window back on leaving. Pure; the AppKit calls live in the app target.
public struct PlannerWindow: Equatable {
    /// The frame from just before the planner filled the window; nil when the
    /// planner isn't open (or nothing was saved).
    public private(set) var saved: CGRect?

    public init(saved: CGRect? = nil) { self.saved = saved }

    /// Smallest overlap with a display (each way) for a restored window to count as reachable.
    static let reachable: CGFloat = 100

    /// Whether a window that is closing is the app's own, so the planner closes
    /// with it. Every window posts the close notification, including the system's
    /// text-input panel, which comes and goes while the planner stays open.
    public static func closesPlanner(closing: AnyObject?, main: AnyObject?) -> Bool {
        closing != nil && closing === main
    }

    /// The planner opened (or was refreshed while open): remember `current`
    /// unless a frame is already saved, and return the frame to fill `screen`
    /// (the window's screen, menu bar and Dock excluded).
    public mutating func enter(current: CGRect, screen: CGRect) -> CGRect {
        if saved == nil { saved = current }
        return screen
    }

    /// The planner closed, by any route. The frame to restore, or nil when none
    /// was saved (the window is left alone). A saved frame that no longer
    /// overlaps any of `screens` is moved onto `fallback`, the window's current screen.
    public mutating func leave(screens: [CGRect], fallback: CGRect) -> CGRect? {
        guard let frame = saved else { return nil }
        saved = nil
        return PlannerWindow.reachableFrame(frame, screens: screens, fallback: fallback)
    }

    /// `frame` if enough of it is on a display; else the same size (shrunk to fit) inside `fallback`.
    public static func reachableFrame(_ frame: CGRect, screens: [CGRect], fallback: CGRect) -> CGRect {
        let onScreen = screens.contains { screen in
            let overlap = screen.intersection(frame)
            return !overlap.isNull && overlap.width >= reachable && overlap.height >= reachable
        }
        if onScreen { return frame }
        let w = min(frame.width, fallback.width)
        let h = min(frame.height, fallback.height)
        let x = max(fallback.minX, min(frame.minX, fallback.maxX - w))
        let y = max(fallback.minY, min(frame.minY, fallback.maxY - h))
        return CGRect(x: x, y: y, width: w, height: h)
    }
}
