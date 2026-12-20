import XCTest
@testable import TodoneCore

final class HeaderTapTests: XCTestCase {
    func testTitleStartsEditingWhetherFoldedOrNot() {
        XCTAssertEqual(HeaderTap.action(expanded: false, target: .title), .startEditing)
        XCTAssertEqual(HeaderTap.action(expanded: true, target: .title), .startEditing)
    }

    func testFoldZoneToggles() {
        XCTAssertEqual(HeaderTap.action(expanded: false, target: .foldZone), .toggleFold)
        XCTAssertEqual(HeaderTap.action(expanded: true, target: .foldZone), .toggleFold)
    }

    func testOtherHeaderAreaToggles() {
        XCTAssertEqual(HeaderTap.action(expanded: false, target: .otherHeader), .toggleFold)
        XCTAssertEqual(HeaderTap.action(expanded: true, target: .otherHeader), .toggleFold)
    }

    func testButtonsDoNothing() {
        XCTAssertEqual(HeaderTap.action(expanded: false, target: .buttons), .none)
        XCTAssertEqual(HeaderTap.action(expanded: true, target: .buttons), .none)
    }

    func testChevronAngle() {
        XCTAssertEqual(HeaderTap.chevronAngle(expanded: false), 0)
        XCTAssertEqual(HeaderTap.chevronAngle(expanded: true), 90)
    }

    func testFoldLabel() {
        XCTAssertEqual(HeaderTap.foldLabel(expanded: false), "Expand")
        XCTAssertEqual(HeaderTap.foldLabel(expanded: true), "Collapse")
    }
}
