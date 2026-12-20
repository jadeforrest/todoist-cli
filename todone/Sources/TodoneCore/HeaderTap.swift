/// What a click on a card's header does, decided in one place so the title,
/// the fold zone and the rest of the header never both react to one click.
public enum HeaderTap {
    /// The part of the header that was clicked.
    public enum Target: Equatable {
        case title, foldZone, otherHeader, buttons
    }

    public enum Action: Equatable {
        case startEditing, toggleFold, none
    }

    /// The title edits whether the card is folded or not; the fold zone and the
    /// rest of the header fold or unfold it; buttons handle themselves.
    public static func action(expanded: Bool, target: Target) -> Action {
        switch target {
        case .title: return .startEditing
        case .foldZone, .otherHeader: return .toggleFold
        case .buttons: return .none
        }
    }

    /// The chevron points right when folded and down when unfolded.
    public static func chevronAngle(expanded: Bool) -> Double { expanded ? 90 : 0 }

    /// The fold zone's accessibility label: what a click will do.
    public static func foldLabel(expanded: Bool) -> String { expanded ? "Collapse" : "Expand" }
}
