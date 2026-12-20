import XCTest
@testable import TodoneCore

final class ListOrderMoveTests: XCTestCase {
    let ids = ["a", "b", "c", "d"]

    func testToFirst() { XCTAssertEqual(ListOrder.move(ids, from: 2, to: 0), ["c", "a", "b", "d"]) }
    func testToLast() { XCTAssertEqual(ListOrder.move(ids, from: 1, to: 3), ["a", "c", "d", "b"]) }
    func testOneStepEachWay() {
        XCTAssertEqual(ListOrder.move(ids, from: 1, to: 2), ["a", "c", "b", "d"])
        XCTAssertEqual(ListOrder.move(ids, from: 2, to: 1), ["a", "c", "b", "d"])
    }
    func testOntoItself() { XCTAssertEqual(ListOrder.move(ids, from: 2, to: 2), ids) }
    func testEmpty() { XCTAssertEqual(ListOrder.move([], from: 0, to: 0), []) }
    func testSingleItem() { XCTAssertEqual(ListOrder.move(["a"], from: 0, to: 0), ["a"]) }

    func testOutOfRangeIsUnchanged() {
        XCTAssertEqual(ListOrder.move(ids, from: -1, to: 1), ids)
        XCTAssertEqual(ListOrder.move(ids, from: 4, to: 1), ids)
        XCTAssertEqual(ListOrder.move(ids, from: 1, to: -1), ids)
        XCTAssertEqual(ListOrder.move(ids, from: 1, to: 4), ids)
    }

    func testBefore() {
        XCTAssertEqual(ListOrder.move(ids, "d", before: "b"), ["a", "d", "b", "c"])  // up
        XCTAssertEqual(ListOrder.move(ids, "a", before: "c"), ["b", "a", "c", "d"])  // down lands just before
        XCTAssertEqual(ListOrder.move(ids, "c", before: "a"), ["c", "a", "b", "d"])  // to first
        XCTAssertEqual(ListOrder.move(ids, "a", before: "d"), ["b", "c", "a", "d"])
        XCTAssertEqual(ListOrder.move(ids, "b", before: "c"), ids)  // already just before
        XCTAssertEqual(ListOrder.move(ids, "b", before: "b"), ids)
        XCTAssertEqual(ListOrder.move(ids, "x", before: "b"), ids)
        XCTAssertEqual(ListOrder.move(ids, "b", before: "x"), ids)
    }

    func testPropertyMoveKeepsTheSameCards() {
        for _ in 0..<300 {
            let list = (0..<Int.random(in: 0...8)).map(String.init)
            let from = Int.random(in: -1...8), to = Int.random(in: -1...8)
            let out = ListOrder.move(list, from: from, to: to)
            XCTAssertEqual(out.sorted(), list.sorted())
            if list.indices.contains(from), list.indices.contains(to) { XCTAssertEqual(out[to], list[from]) }
        }
    }
}

final class ListOrderMergeTests: XCTestCase {
    func testKeepsManualOrderWhenNothingChanged() {
        XCTAssertEqual(ListOrder.merge(["c", "a", "b"], ["a", "b", "c"]), ["c", "a", "b"])
    }

    func testAddedIdsFollowInDefaultOrder() {
        XCTAssertEqual(ListOrder.merge(["b", "a"], ["x", "a", "y", "b"]), ["b", "a", "x", "y"])
    }

    func testRemovedIdsAreDropped() {
        XCTAssertEqual(ListOrder.merge(["c", "gone", "a"], ["a", "b", "c"]), ["c", "a", "b"])
    }

    func testAddedAndRemovedTogether() {
        XCTAssertEqual(ListOrder.merge(["z", "b", "a"], ["a", "n", "b"]), ["b", "a", "n"])
    }

    func testEmptyCases() {
        XCTAssertEqual(ListOrder.merge([], ["a", "b"]), ["a", "b"])
        XCTAssertEqual(ListOrder.merge(["a"], []), [])
        XCTAssertEqual(ListOrder.merge([], []), [])
    }

    func testDuplicatesInManualOrderCountOnce() {
        XCTAssertEqual(ListOrder.merge(["a", "b", "a"], ["a", "b"]), ["a", "b"])
    }

    func testPropertyResultIsACurrentPermutation() {
        for _ in 0..<300 {
            let current = Array(Set((0..<Int.random(in: 0...8)).map { _ in String(Int.random(in: 0...9)) }))
            let manual = (0..<Int.random(in: 0...8)).map { _ in String(Int.random(in: 0...12)) }
            let out = ListOrder.merge(manual, current)
            XCTAssertEqual(out.sorted(), current.sorted())
            XCTAssertEqual(ListOrder.merge(out, current), out)  // idempotent
        }
    }
}

final class ManualOrderTests: XCTestCase {
    func snap() -> Snapshot {
        makeSnapshot(overdue: [makeTask("o1"), makeTask("o2")], today: [makeTask("t1"), makeTask("t2"), makeTask("t3")],
                     columns: [[makeTask("c1"), makeTask("c2")]], tray: [makeTask("r1"), makeTask("r2")],
                     inbox: [makeTask("t2"), makeTask("i1")])
    }

    func testListsInReadingOrder() {
        XCTAssertEqual(ManualOrder.lists(snap(), planner: false).map(\.key), ["overdue", "today"])
        XCTAssertEqual(ManualOrder.lists(snap(), planner: true).map(\.key),
                       ["inbox", "overdue", "today", "day:" + snap().columns[0].date, "tray"])
    }

    func testNoOrderLeavesSnapshotAlone() {
        XCTAssertEqual(ManualOrder().apply(to: snap()), snap())
    }

    func testShiftMovesWithinItsOwnList() {
        var order = ManualOrder()
        XCTAssertTrue(order.shift("t1", by: 1, in: snap(), planner: false))
        let shown = order.apply(to: snap())
        XCTAssertEqual(shown.todayTasks.map(\.id), ["t2", "t1", "t3"])
        XCTAssertEqual(shown.overdue.map(\.id), ["o1", "o2"])
        XCTAssertEqual(shown.tray.map(\.id), ["r1", "r2"])
    }

    func testShiftAtEndsDoesNothing() {
        var order = ManualOrder()
        XCTAssertFalse(order.shift("t1", by: -1, in: snap(), planner: false))
        XCTAssertFalse(order.shift("t3", by: 1, in: snap(), planner: false))
        XCTAssertFalse(order.shift("nope", by: 1, in: snap(), planner: false))
        XCTAssertEqual(order, ManualOrder())
    }

    func testShiftDoesNotCrossIntoTheNextListOfTheTodayColumn() {
        var order = ManualOrder()
        XCTAssertFalse(order.shift("o2", by: 1, in: snap(), planner: false))
        XCTAssertFalse(order.shift("t1", by: -1, in: snap(), planner: false))
    }

    func testPlannerListsOnlyWhenPlannerIsOpen() {
        var order = ManualOrder()
        XCTAssertFalse(order.shift("c1", by: 1, in: snap(), planner: false))
        XCTAssertTrue(order.shift("c1", by: 1, in: snap(), planner: true))
        XCTAssertEqual(order.apply(to: snap()).columns[0].tasks?.map(\.id), ["c2", "c1"])
    }

    func testTaskInTwoListsMovesInEachListWhereItCan() {
        var order = ManualOrder()
        XCTAssertTrue(order.shift("t2", by: -1, in: snap(), planner: true))  // inbox [t2, i1]: at top, today: moves
        let shown = order.apply(to: snap())
        XCTAssertEqual(shown.todayTasks.map(\.id), ["t2", "t1", "t3"])
        XCTAssertEqual(shown.inbox.map(\.id), ["t2", "i1"])
    }

    func testOrderSurvivesARefreshWithAddedAndRemovedTasks() {
        var order = ManualOrder()
        order.shift("t1", by: 1, in: snap(), planner: false)  // t2, t1, t3
        order.shift("t3", by: -1, in: order.apply(to: snap()), planner: false)  // t2, t3, t1
        let refreshed = makeSnapshot(today: [makeTask("new"), makeTask("t1"), makeTask("t3")])
        XCTAssertEqual(order.apply(to: refreshed).todayTasks.map(\.id), ["t3", "t1", "new"])
    }

    func testNavigationFollowsTheOrderOnScreen() {
        var order = ManualOrder()
        order.shift("t1", by: 2, in: snap(), planner: false)  // t2, t3, t1
        let shown = order.apply(to: snap())
        XCTAssertEqual(Navigation.order(shown, planner: false), ["o1", "o2", "t2", "t3", "t1"])
    }

    func testDropBefore() {
        var order = ManualOrder()
        order.move("t3", before: "t1", key: ManualOrder.today, in: snap(), planner: false)
        XCTAssertEqual(order.apply(to: snap()).todayTasks.map(\.id), ["t3", "t1", "t2"])
        order.move("t3", before: "t3", key: ManualOrder.today, in: snap(), planner: false)  // onto itself
        XCTAssertEqual(order.apply(to: snap()).todayTasks.map(\.id), ["t3", "t1", "t2"])
    }

    func testDropBeforeInAnUnknownListOrUnchangedDoesNothing() {
        var order = ManualOrder()
        order.move("t1", before: "t2", key: "day:nope", in: snap(), planner: true)
        order.move("t1", before: "t2", key: ManualOrder.today, in: snap(), planner: false)  // already just before
        XCTAssertEqual(order, ManualOrder())
    }

    func testDropBeforeUsesDayKey() {
        var order = ManualOrder()
        order.move("c2", before: "c1", key: ManualOrder.day("2026-11-17"), in: snap(), planner: true)
        XCTAssertEqual(order.apply(to: snap()).columns[0].tasks?.map(\.id), ["c2", "c1"])
    }

    func testForgetPutsATaskBackAtTheDefaultSpot() {
        var order = ManualOrder()
        order.shift("t1", by: 2, in: snap(), planner: false)  // t2, t3, t1
        order.forget("t1")
        XCTAssertEqual(order.apply(to: snap()).todayTasks.map(\.id), ["t2", "t3", "t1"])  // t1 appended as new
        order.forget("t3")
        XCTAssertEqual(order.apply(to: snap()).todayTasks.map(\.id), ["t2", "t1", "t3"])
        order.forget("unknown")
        XCTAssertEqual(order.orders[ManualOrder.today], ["t2"])
    }
}

final class ReorderKeyTests: XCTestCase {
    func testOptionArrowsReorder() {
        XCTAssertEqual(KeyCommand.from(keyCode: KeyCommand.upKey, characters: nil, modified: true, optionOnly: true), .moveUp)
        XCTAssertEqual(KeyCommand.from(keyCode: KeyCommand.downKey, characters: nil, modified: true, optionOnly: true), .moveDown)
    }

    func testOtherModifiedKeysStillReturnNil() {
        // ⌘/⌃ (alone or with ⌥) on the arrows, and ⌥ on other keys.
        XCTAssertNil(KeyCommand.from(keyCode: KeyCommand.upKey, characters: nil, modified: true, optionOnly: false))
        XCTAssertNil(KeyCommand.from(keyCode: KeyCommand.downKey, characters: nil, modified: true, optionOnly: false))
        XCTAssertNil(KeyCommand.from(keyCode: 38, characters: "j", modified: true, optionOnly: true))
        XCTAssertNil(KeyCommand.from(keyCode: KeyCommand.returnKey, characters: "\r", modified: true, optionOnly: true))
        XCTAssertNil(KeyCommand.from(keyCode: 19, characters: "1", modified: true, optionOnly: true))
        XCTAssertNil(KeyCommand.from(keyCode: KeyCommand.upKey, characters: nil, modified: true))
    }

    func testUnmodifiedArrowsStillStepTheSelection() {
        XCTAssertEqual(KeyCommand.from(keyCode: KeyCommand.upKey, characters: nil, modified: false, optionOnly: true), .previous)
    }

    func testBoardStateReportsAReorderOfTheSelectedCard() {
        var state = BoardState(selected: "b")
        XCTAssertEqual(state.handle(.moveUp, order: ["a", "b"]), .reorder("b", -1))
        XCTAssertEqual(state.handle(.moveDown, order: ["a", "b"]), .reorder("b", 1))
        XCTAssertEqual(state.selected, "b")
    }

    func testBoardStateIgnoresAReorderWithNoSelection() {
        var none = BoardState()
        XCTAssertEqual(none.handle(.moveUp, order: ["a"]), .ignored)
        var gone = BoardState(selected: "x")
        XCTAssertEqual(gone.handle(.moveDown, order: ["a"]), .ignored)
    }

    func testMovingAtTheEndsDoesNothingEndToEnd() {
        let snap = makeSnapshot(today: [makeTask("a"), makeTask("b")])
        var order = ManualOrder()
        var state = BoardState(selected: "a")
        let up = state.handle(.moveUp, order: Navigation.order(snap, planner: false))
        XCTAssertFalse(order.shift(up.reorder!.id, by: up.reorder!.delta, in: snap, planner: false))
        XCTAssertEqual(order.apply(to: snap), snap)
        state.selected = "b"
        let down = state.handle(.moveDown, order: Navigation.order(snap, planner: false))
        XCTAssertFalse(order.shift(down.reorder!.id, by: down.reorder!.delta, in: snap, planner: false))
        XCTAssertEqual(order, ManualOrder())
    }
}
