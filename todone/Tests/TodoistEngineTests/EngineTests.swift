import Foundation
import XCTest
@testable import TodoistEngine

final class EngineTests: XCTestCase {
    private struct Broken: Error {}

    private let engine = Engine(methods: [
        "double": { params in ["n": (params["n"] as? Int ?? 0) * 2] },
        "refuse": { _ in throw Refusal(kind: "due_edit", message: "can't move a task into the past") },
        "break": { _ in throw Broken() },
        "unwritable": { _ in Date() },
    ])

    private func reply(_ line: String, from engine: Engine? = nil) throws -> NSDictionary {
        let data = (engine ?? self.engine).handle(Data(line.utf8))
        XCTAssertFalse(data.contains(0x0A), "a reply must be a single line")
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? NSDictionary)
    }

    func testAnswersWithTheResultAndTheRequestsId() throws {
        XCTAssertEqual(try reply(#"{"id": 7, "method": "double", "params": {"n": 21}}"#), ["id": 7, "result": ["n": 42]])
    }

    func testMissingParamsAreEmpty() throws {
        XCTAssertEqual(try reply(#"{"id": 1, "method": "double"}"#), ["id": 1, "result": ["n": 0]])
    }

    func testARefusalCarriesItsKind() throws {
        XCTAssertEqual(try reply(#"{"id": 1, "method": "refuse"}"#),
                       ["id": 1, "error": "can't move a task into the past", "kind": "due_edit"])
    }

    func testAnyOtherErrorHasNoKindAndNamesTheMethod() throws {
        XCTAssertEqual(try reply(#"{"id": 1, "method": "break"}"#), ["id": 1, "error": "break: Broken()"])
    }

    func testUnknownMethod() throws {
        XCTAssertEqual(try reply(#"{"id": 1, "method": "nope"}"#), ["id": 1, "error": "unknown method 'nope'"])
    }

    func testBadRequests() throws {
        for line in ["", "not json", "[1]"] {
            XCTAssertEqual(try reply(line), ["id": NSNull(), "error": "bad request: not a JSON object"], line)
        }
    }

    func testAResultJSONCantHoldIsAnError() throws {
        XCTAssertEqual(try reply(#"{"id": 3, "method": "unwritable"}"#),
                       ["id": 3, "error": "the result can't be written as JSON"])
    }

    func testStandardEchoesParams() throws {
        XCTAssertEqual(try reply(#"{"id": 1, "method": "echo", "params": {"a": [1, null, "é"]}}"#, from: .standard),
                       ["id": 1, "result": ["a": [1, NSNull(), "é"]]])
    }
}
