import XCTest
import CoreGraphics
@testable import TodoneCore

final class PlannerWindowTests: XCTestCase {
    private let screen = CGRect(x: 0, y: 25, width: 2560, height: 1400)
    private let original = CGRect(x: 300, y: 200, width: 480, height: 700)

    func testEnteringFillsTheScreensVisibleFrame() {
        var state = PlannerWindow()
        XCTAssertEqual(state.enter(current: original, screen: screen), screen)
        XCTAssertEqual(state.saved, original)
    }

    func testLeavingRestoresSizeAndPosition() {
        var state = PlannerWindow()
        _ = state.enter(current: original, screen: screen)
        XCTAssertEqual(state.leave(screens: [screen], fallback: screen), original)
        XCTAssertNil(state.saved)
    }

    func testEnteringAgainKeepsTheFirstSavedFrame() {
        var state = PlannerWindow()
        _ = state.enter(current: original, screen: screen)
        // A refresh while open sees the filled window as "current".
        XCTAssertEqual(state.enter(current: screen, screen: screen), screen)
        XCTAssertEqual(state.saved, original)
        XCTAssertEqual(state.leave(screens: [screen], fallback: screen), original)
    }

    func testLeavingWithNothingSavedDoesNotResize() {
        var state = PlannerWindow()
        XCTAssertNil(state.leave(screens: [screen], fallback: screen))
    }

    func testSecondLeaveDoesNothing() {
        var state = PlannerWindow()
        _ = state.enter(current: original, screen: screen)
        _ = state.leave(screens: [screen], fallback: screen)
        XCTAssertNil(state.leave(screens: [screen], fallback: screen))
    }

    func testCanEnterAgainAfterLeaving() {
        var state = PlannerWindow()
        _ = state.enter(current: original, screen: screen)
        _ = state.leave(screens: [screen], fallback: screen)
        let moved = CGRect(x: 10, y: 50, width: 600, height: 500)
        _ = state.enter(current: moved, screen: screen)
        XCTAssertEqual(state.leave(screens: [screen], fallback: screen), moved)
    }

    func testRestoreOnASecondDisplayStaysThere() {
        let second = CGRect(x: 2560, y: 0, width: 1920, height: 1080)
        let frame = CGRect(x: 3000, y: 100, width: 480, height: 700)
        XCTAssertEqual(PlannerWindow.reachableFrame(frame, screens: [screen, second], fallback: screen), frame)
    }

    func testFrameOnADisconnectedDisplayMovesToTheFallback() {
        let frame = CGRect(x: 3000, y: 100, width: 480, height: 700)
        XCTAssertEqual(PlannerWindow.reachableFrame(frame, screens: [screen], fallback: screen),
                       CGRect(x: 2080, y: 100, width: 480, height: 700))
    }

    func testDisconnectedFrameAboveAndBelowIsClampedVertically() {
        let above = CGRect(x: 100, y: 5000, width: 480, height: 700)
        XCTAssertEqual(PlannerWindow.reachableFrame(above, screens: [screen], fallback: screen).maxY, screen.maxY)
        let below = CGRect(x: 100, y: -3000, width: 480, height: 700)
        XCTAssertEqual(PlannerWindow.reachableFrame(below, screens: [screen], fallback: screen).minY, screen.minY)
    }

    func testOversizedFrameShrinksToTheFallback() {
        let frame = CGRect(x: 5000, y: 0, width: 4000, height: 3000)
        XCTAssertEqual(PlannerWindow.reachableFrame(frame, screens: [screen], fallback: screen), screen)
    }

    func testSliverOnScreenCountsAsUnreachable() {
        // 50 points showing at the right edge: not enough to grab.
        let frame = CGRect(x: 2510, y: 100, width: 480, height: 700)
        XCTAssertNotEqual(PlannerWindow.reachableFrame(frame, screens: [screen], fallback: screen), frame)
        // Exactly 100 wide and 100 tall is enough.
        let edge = CGRect(x: 2460, y: 1325, width: 480, height: 700)
        XCTAssertEqual(PlannerWindow.reachableFrame(edge, screens: [screen], fallback: screen), edge)
    }

    func testOnlyTheAppsOwnWindowClosingClosesThePlanner() {
        final class Window {}
        let main = Window()
        XCTAssertTrue(PlannerWindow.closesPlanner(closing: main, main: main))
        // The text-input panel, a popover, a sheet: the planner stays open.
        XCTAssertFalse(PlannerWindow.closesPlanner(closing: Window(), main: main))
        XCTAssertFalse(PlannerWindow.closesPlanner(closing: nil, main: main))
        // The app's window not known yet (or already gone): nothing is it.
        XCTAssertFalse(PlannerWindow.closesPlanner(closing: Window(), main: nil))
        XCTAssertFalse(PlannerWindow.closesPlanner(closing: nil, main: nil))
    }
}
