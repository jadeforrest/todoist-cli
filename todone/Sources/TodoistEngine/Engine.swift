import Foundation

/// An answer the caller should act on, such as a date that can't be applied. `kind` tells the Python
/// side which exception to raise; the message is for the user.
public struct Refusal: Error, Equatable {
    public let kind: String
    public let message: String

    public init(kind: String, message: String) {
        self.kind = kind
        self.message = message
    }
}

/// Answers one JSON request at a time, so Python code can call logic that has moved to Swift.
///
///     {"id": 1, "method": "echo", "params": {...}}
///     {"id": 1, "result": ...}
///     {"id": 1, "error": "message", "kind": "..."}    // no kind: a mistake in the request, not a refusal
public struct Engine {
    public typealias Method = ([String: Any]) throws -> Any

    /// Every method Python can call. `echo` returns its params: it checks that values survive the trip.
    public static let standard = Engine(methods: ["echo": { $0 }])

    private let methods: [String: Method]

    public init(methods: [String: Method]) {
        self.methods = methods
    }

    /// The reply to one line, without its newline. Always valid JSON; never throws.
    public func handle(_ line: Data) -> Data {
        guard let request = try? JSONSerialization.jsonObject(with: line) as? [String: Any] else {
            return Self.encode(["id": NSNull(), "error": "bad request: not a JSON object"])
        }
        var reply = answer(method: request["method"] as? String ?? "", params: request["params"] as? [String: Any] ?? [:])
        reply["id"] = request["id"] ?? NSNull()
        return Self.encode(reply)
    }

    private func answer(method name: String, params: [String: Any]) -> [String: Any] {
        guard let method = methods[name] else { return ["error": "unknown method '\(name)'"] }
        do {
            return ["result": try method(params)]
        } catch let refusal as Refusal {
            return ["error": refusal.message, "kind": refusal.kind]
        } catch {
            return ["error": "\(name): \(error)"]
        }
    }

    private static func encode(_ reply: [String: Any]) -> Data {
        guard JSONSerialization.isValidJSONObject(reply),
              let data = try? JSONSerialization.data(withJSONObject: reply)
        else {
            // Only a method returning something JSON can't hold gets here; the id is what came in.
            return encode(["id": reply["id"] ?? NSNull(), "error": "the result can't be written as JSON"])
        }
        return data
    }
}
