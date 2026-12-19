import Foundation
import XCTest
@testable import TodoneCore

final class OptimisticMoveTests: XCTestCase {
    /// Planning, today 2026-11-16: a on today, b and pinned d on the 17th, c on the 18th.
    private func planning() -> Snapshot {
        var snap = makeSnapshot(today: [makeTask("a")], columns: [[makeTask("b"), makeTask("d")], [makeTask("c")]])
        snap.planning = true
        snap.todayTasks[0].dueDate = "2026-11-16"
        snap.columns[0].tasks![0].dueDate = "2026-11-17"
        snap.columns[0].tasks![1].dueDate = "2026-11-17"
        snap.columns[0].tasks![1].pinned = true
        snap.columns[1].tasks![0].dueDate = "2026-11-18"
        return snap
    }

    func testMoveAppliesAtOnce() {
        var pending = PendingEdits()
        pending.moves["b"] = "2026-11-18"
        let shown = pending.apply(to: planning())
        XCTAssertEqual(shown.columns[0].tasks?.map(\.id), ["d"])
        XCTAssertEqual(shown.columns[1].tasks?.map(\.id), ["c", "b"])
        XCTAssertEqual(shown.columns[0].taskCount, 1)
        XCTAssertEqual(shown.columns[1].taskCount, 2)
        XCTAssertEqual(shown.columns[1].tasks?.last?.dueDate, "2026-11-18")
        XCTAssertEqual(shown.columns[1].tasks?.last?.moved, true)
    }

    func testMoveToTodayAndOffBoard() {
        var pending = PendingEdits()
        pending.moves["b"] = "2026-11-16"
        XCTAssertEqual(pending.apply(to: planning()).todayTasks.map(\.id), ["a", "b"])
        pending.moves["b"] = "2027-01-01"
        let shown = pending.apply(to: planning())
        XCTAssertNil(shown.card("b"))
        XCTAssertEqual(shown.todayTasks.map(\.id), ["a"])
    }

    func testRollbackOnFailureRestoresSnapshot() {
        let snap = planning()
        var pending = PendingEdits()
        pending.moves["b"] = "2026-11-18"
        pending.syncing.insert("b")
        XCTAssertNotEqual(pending.apply(to: snap), snap)
        pending.settle("b")
        XCTAssertTrue(pending.isEmpty)
        XCTAssertEqual(pending.apply(to: snap), snap)
    }

    func testReconcileReplacesWithHelperSnapshot() {
        var pending = PendingEdits()
        pending.moves["b"] = "2026-11-18"
        var answer = planning().placing("b", on: "2026-11-18")
        answer.columns[1].tasks = [makeTask("b"), makeTask("c")]  // the helper's own order wins
        pending.settle("b")
        XCTAssertEqual(pending.apply(to: answer), answer)
    }

    func testOnlyUnpinnedPlanningDropsMoveOptimistically() {
        let snap = planning()
        XCTAssertTrue(snap.movesOptimistically("b", to: "2026-11-18"))
        XCTAssertFalse(snap.movesOptimistically("b", to: "2026-11-17"), "same day")
        XCTAssertFalse(snap.movesOptimistically("b", to: "2026-11-15"), "past")
        XCTAssertFalse(snap.movesOptimistically("d", to: "2026-11-18"), "pinned writes")
        XCTAssertFalse(snap.movesOptimistically("zz", to: "2026-11-18"), "unknown")
        var locked = snap
        locked.columns[0].tasks![0].movable = false
        XCTAssertFalse(locked.movesOptimistically("b", to: "2026-11-18"))
        var notPlanning = snap
        notPlanning.planning = false
        XCTAssertFalse(notPlanning.movesOptimistically("b", to: "2026-11-18"))
    }
}
