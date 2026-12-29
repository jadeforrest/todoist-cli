import Foundation

/// A request without something its method needs: a mistake in the Python wrapper.
struct BadParam: Error, CustomStringConvertible {
    let name: String
    var description: String { "'\(name)' is missing, out of range or has the wrong type" }
}

extension Engine {
    /// Every method Python can call. `echo` returns its params: it checks that values survive the trip.
    public static let standard = Engine(methods: [
        "echo": { $0 },
        "recurrence.is_writable": { Recurrence.isWritable(try string("rule", in: $0)) },
        "due_text.is_rule": { DueText.isRule(try string("text", in: $0)) },
        "due_text.is_no_date": { DueText.isNoDate(try string("text", in: $0)) },
        "due_text.occurrence": {
            orNull(DueText.occurrence(try string("text", in: $0), today: try day("today", in: $0))?.iso)
        },
        "due_edit.plan": { params in
            let due = DueEdit.Due(isRecurring: try bool("is_recurring", in: params), rule: try string("rule", in: params),
                                  hasTime: try bool("has_time", in: params))
            switch try DueEdit.plan(due, text: string("text", in: params), today: day("today", in: params)) {
            case .asTyped(let text): return ["due_string": text]
            case .move(let target, let rule): return ["move_to": target.iso, "rule": rule]
            }
        },
        "task_size.in_title": { orNull(try TaskSize.inTitle(try string("title", in: $0))) },
        "task_size.set_hint": {
            TaskSize.settingHint(in: try string("title", in: $0), to: try int("minutes", in: $0))
        },
        "task_size.explicit": { params in
            // The title is sent only for a task without a duration of its own.
            if params["amount"] is NSNull { return orNull(try TaskSize.inTitle(try string("title", in: params))) }
            let amount = try int("amount", in: params)
            guard let minutes = Minutes.of(amount: amount, unit: params["unit"] as? String) else {
                throw BadParam(name: "amount")
            }
            return minutes
        },
        "minutes.text": { Minutes.text(try int("minutes", in: $0)) },
        "minutes.reading": { try Minutes.reading(try string("text", in: $0)) },
    ])

    private static func orNull(_ value: Any?) -> Any {
        if let value { return value }
        return NSNull()
    }

    private static func string(_ name: String, in params: [String: Any]) throws -> String {
        guard let value = params[name] as? String else { throw BadParam(name: name) }
        return value
    }

    private static func int(_ name: String, in params: [String: Any]) throws -> Int {
        guard let value = params[name] as? Int else { throw BadParam(name: name) }
        return value
    }

    private static func bool(_ name: String, in params: [String: Any]) throws -> Bool {
        guard let value = params[name] as? Bool else { throw BadParam(name: name) }
        return value
    }

    private static func day(_ name: String, in params: [String: Any]) throws -> Day {
        guard let day = Day(iso: try string(name, in: params)) else { throw BadParam(name: name) }
        return day
    }
}
