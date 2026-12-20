import Foundation

/// The order the user gave each card list, kept in memory only (lost on relaunch).
/// Keyed per list, since a dated Inbox task shows in two lists. It is laid over
/// the snapshot at display time (`apply`), never written into it, so refreshes
/// and actions keep it through `ListOrder.merge`.
public struct ManualOrder: Equatable, Sendable {
    public private(set) var orders: [String: [String]] = [:]

    public init() {}

    public static let overdue = "overdue"
    public static let today = "today"
    public static let inbox = "inbox"
    public static let tray = "tray"
    public static func day(_ date: String) -> String { "day:" + date }

    /// The lists on screen in reading order (the planner ones only when it's open).
    static func lists(_ snapshot: Snapshot, planner: Bool) -> [(key: String, tasks: [TaskItem])] {
        var lists = [(overdue, snapshot.overdue), (today, snapshot.todayTasks)]
        if planner {
            lists.insert((inbox, snapshot.inbox), at: 0)
            lists += snapshot.columns.map { (day($0.date), $0.tasks ?? []) }
            lists.append((tray, snapshot.tray))
        }
        return lists.map { (key: $0.0, tasks: $0.1) }
    }

    /// The snapshot with each list in its manual order.
    public func apply(to snapshot: Snapshot) -> Snapshot {
        if orders.isEmpty { return snapshot }
        var snap = snapshot
        snap.overdue = arranged(snap.overdue, Self.overdue)
        snap.todayTasks = arranged(snap.todayTasks, Self.today)
        snap.inbox = arranged(snap.inbox, Self.inbox)
        snap.tray = arranged(snap.tray, Self.tray)
        snap.columns = snap.columns.map { column in
            var column = column
            column.tasks = column.tasks.map { arranged($0, Self.day(column.date)) }
            return column
        }
        return snap
    }

    private func arranged(_ tasks: [TaskItem], _ key: String) -> [TaskItem] {
        guard let manual = orders[key] else { return tasks }
        let byId = Dictionary(tasks.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        return ListOrder.merge(manual, tasks.map(\.id)).compactMap { byId[$0] }
    }

    /// Move `id` one step (`delta` -1 up, +1 down) in each visible list that holds
    /// it. `snapshot` is the displayed one (already ordered). At either end
    /// nothing happens. True when a card moved.
    @discardableResult
    public mutating func shift(_ id: String, by delta: Int, in snapshot: Snapshot, planner: Bool) -> Bool {
        var moved = false
        for list in Self.lists(snapshot, planner: planner) {
            let ids = list.tasks.map(\.id)
            guard let index = ids.firstIndex(of: id) else { continue }
            let target = index + delta
            guard ids.indices.contains(target) else { continue }
            orders[list.key] = ListOrder.move(ids, from: index, to: target)
            moved = true
        }
        return moved
    }

    /// Drop `id` just before `target` in the list `key`. `snapshot` is the displayed one.
    public mutating func move(_ id: String, before target: String, key: String, in snapshot: Snapshot, planner: Bool) {
        // Mutant first -> last is equivalent: list keys are unique, so only one matches.
        guard let list = Self.lists(snapshot, planner: planner).first(where: { $0.key == key }) else { return }
        let ids = list.tasks.map(\.id)
        let moved = ListOrder.move(ids, id, before: target)
        if moved != ids { orders[key] = moved }
    }

    /// Forget `id` in every list: a task that moved day lands at the default
    /// position in its new list, and won't jump back if it returns.
    public mutating func forget(_ id: String) {
        for (key, ids) in orders where ids.contains(id) {
            orders[key] = ids.filter { $0 != id }
        }
    }
}
