import Foundation

/// Pure helpers for the manual card order. Local and in memory only: nothing
/// here talks to Todoist or stores anything.
public enum ListOrder {
    /// `ids` with the element at `from` taken out and put back at `to`. Out of
    /// range indices and `from == to` return `ids` unchanged.
    public static func move(_ ids: [String], from: Int, to: Int) -> [String] {
        guard ids.indices.contains(from), ids.indices.contains(to), from != to else { return ids }
        var out = ids
        out.insert(out.remove(at: from), at: to)
        return out
    }

    /// `id` placed immediately before `target`. Unchanged when either is missing
    /// or they are the same card.
    public static func move(_ ids: [String], _ id: String, before target: String) -> [String] {
        guard id != target, let from = ids.firstIndex(of: id), let at = ids.firstIndex(of: target) else { return ids }
        // Mutant '<' -> '<=' is equivalent: from == at needs id == target, guarded above.
        return move(ids, from: from, to: from < at ? at - 1 : at)
    }

    /// The manual order laid over the list as it is now: known ids keep their
    /// manual position, ids that are new follow in their default order, and ids
    /// that no longer exist are dropped.
    public static func merge(_ manualOrder: [String], _ currentIds: [String]) -> [String] {
        let current = Set(currentIds)
        var placed = Set<String>()
        let kept = manualOrder.filter { current.contains($0) && placed.insert($0).inserted }
        return kept + currentIds.filter { !placed.contains($0) }
    }
}
