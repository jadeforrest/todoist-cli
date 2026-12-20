import AppKit
import SwiftUI
import TodoneCore

enum RowLayout { case wide, compact }

struct TaskRow: View {
    @EnvironmentObject var model: AppModel
    let task: TaskItem
    let layout: RowLayout

    private var expanded: Bool { model.expanded.contains(task.id) }
    private var selected: Bool { model.selectedId == task.id }
    private var completing: Bool { model.pending.completing.contains(task.id) }

    var body: some View {
        let card = VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top, spacing: 8) {
                RoundedRectangle(cornerRadius: 2).fill(Theme.priority(task.priority)).frame(width: 4)
                DoneButton(id: task.id, priority: task.priority, running: task.running)
                VStack(alignment: .leading, spacing: 4) {
                    TitleLine(task: task, expanded: expanded)
                    MetaLine(task: task)
                    if layout == .compact { RowButtons(task: task) }
                }
                Spacer(minLength: 0)
                if layout == .wide { RowButtons(task: task) }
                Chevron(id: task.id, expanded: expanded)
            }
            .contentShape(Rectangle())
            .onTapGesture { model.headerTap(task.id, expanded: expanded, target: .otherHeader) }
            if expanded {
                TaskExpansion(task: task)
                    .padding(.leading, 12)
                    .transition(.opacity.combined(with: .move(edge: .top)))
            }
        }
        .padding(8)
        .background(RoundedRectangle(cornerRadius: 6).fill(background))
        .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(border, lineWidth: borderWidth))
        .shadow(color: .black.opacity(selected ? 0.12 : 0), radius: 4, y: 1)
        .opacity(completing ? 0.5 : 1)
        .scaleEffect(completing ? 0.98 : 1)
        .id(task.id)
        .contextMenu {
            Button(expanded ? "Fold" : "Unfold") { model.toggleExpanded(task.id) }
            Button("Details…") { model.detailsTaskId = task.id }
            if let url = URL(string: task.url) { Link("Open in Todoist", destination: url) }
        }
        if task.movable && !expanded {
            card.draggable(task.id) { DragPreview(task: task) }
        } else {
            card
        }
    }

    private var background: Color {
        task.priority == 1 ? Color.red.opacity(0.07) : Color(nsColor: .textBackgroundColor)
    }

    private var border: Color {
        if selected { return .accentColor }
        if task.running { return .green }
        if task.moved { return Theme.planning }
        return .secondary.opacity(0.25)
    }

    private var borderWidth: CGFloat { selected || task.running ? 2 : 1 }
}

extension AppModel {
    /// Carries out what `HeaderTap` says a click on part of a card's header does.
    func headerTap(_ id: String, expanded: Bool, target: HeaderTap.Target) {
        switch HeaderTap.action(expanded: expanded, target: target) {
        case .startEditing:
            selectedId = id
            editingTitleId = id
        case .toggleFold:
            selectedId = id
            toggleExpanded(id)
        case .none:
            break
        }
    }
}

/// The fold zone: points right when folded, down when unfolded. A click anywhere
/// in it folds or unfolds the card.
private struct Chevron: View {
    @EnvironmentObject var model: AppModel
    let id: String
    let expanded: Bool
    @State private var hovering = false

    var body: some View {
        Image(systemName: "chevron.right")
            .rotationEffect(.degrees(HeaderTap.chevronAngle(expanded: expanded)))
            .foregroundStyle(hovering ? .primary : .secondary)
            .appFont(.body, weight: .semibold)
            .frame(width: 28, height: 28)
            .background(RoundedRectangle(cornerRadius: 6).fill(Color.primary.opacity(hovering ? 0.12 : 0.05)))
            .contentShape(Rectangle())
            .onHover { inside in
                hovering = inside
                if inside { NSCursor.pointingHand.push() } else { NSCursor.pop() }
            }
            .highPriorityGesture(TapGesture().onEnded {
                model.headerTap(id, expanded: expanded, target: .foldZone)
            })
            .accessibilityLabel(HeaderTap.foldLabel(expanded: expanded))
            .accessibilityAddTraits(.isButton)
            .help(expanded ? "Fold (Return)" : "Unfold: description, subtasks, comments (Return)")
    }
}

private struct TitleLine: View {
    @EnvironmentObject var model: AppModel
    let task: TaskItem
    let expanded: Bool

    var body: some View {
        if model.editingTitleId == task.id {
            TitleEditor(id: task.id, content: task.content, priority: task.priority, labels: task.labels)
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                StatusIcons(task: task)
                Text(Markdown.inline(task.content))
                    .appFont(.body, weight: task.priority <= 2 ? .semibold : .regular)
                    .strikethrough(model.pending.completing.contains(task.id))
                    .foregroundStyle(model.pending.completing.contains(task.id) ? .secondary : .primary)
                    .lineLimit(expanded ? nil : 3)
                if model.pending.syncing.contains(task.id) { SyncSpinner() }
                Spacer(minLength: 0)
            }
            .titleBox(editing: false)
            .contentShape(Rectangle())
            // High priority so the card header's own tap (fold) never also fires.
            .highPriorityGesture(TapGesture().onEnded {
                model.headerTap(task.id, expanded: expanded, target: .title)
            })
            .help("Click to edit the title")
        }
    }
}

/// Shown on a card while its change is on the way to Todoist.
struct SyncSpinner: View {
    var body: some View {
        ProgressView().controlSize(.mini).help("Saving to Todoist…")
    }
}

/// Overdue, at risk, pinned, recurring and can't-move markers.
private struct StatusIcons: View {
    let task: TaskItem

    var body: some View {
        if task.overdue { icon("clock.badge.exclamationmark", .red, "Overdue") }
        if task.atRisk { icon("exclamationmark.triangle.fill", .orange, "At risk: the planner can't fit it before its date") }
        if task.pinned {
            if task.dueTime != nil {
                icon("clock.fill", .secondary, "Pinned: has a time of day")
            } else {
                icon("pin.fill", .secondary, "Pinned: @fixed")
            }
        }
        if task.recurring { icon("repeat", .secondary, "Recurring") }
        if !task.movable && !task.pinned {
            icon("lock.fill", .secondary, "Can't be moved: this recurrence would shift the whole series")
        }
    }

    private func icon(_ name: String, _ color: Color, _ help: String) -> some View {
        Image(systemName: name).foregroundStyle(color).appFont(.caption).help(help)
    }
}

private struct MetaLine: View {
    let task: TaskItem

    var body: some View {
        FlowRow {
            Text("P\(task.priority)").foregroundStyle(Theme.priority(task.priority)).bold()
            Text(task.sizeLabel).foregroundStyle(.secondary)
            if task.descendantCount > 0 {
                Label("\(task.descendantCount)", systemImage: "list.bullet.indent")
                    .foregroundStyle(Color.accentColor)
                    .padding(.horizontal, 5).padding(.vertical, 1)
                    .background(Capsule().fill(Color.accentColor.opacity(0.12)))
                    .help("\(task.descendantCount) open subtask\(task.descendantCount == 1 ? "" : "s"); click to unfold")
            }
            if task.commentCount > 0 {
                Label("\(task.commentCount)", systemImage: "text.bubble").foregroundStyle(.secondary)
                    .help("\(task.commentCount) comment\(task.commentCount == 1 ? "" : "s")")
            }
            if !task.description.isEmpty {
                Image(systemName: "text.alignleft").foregroundStyle(.secondary).help("Has a description")
            }
            if let deadline = task.deadline {
                Label(Format.shortDate(deadline), systemImage: "flag.checkered")
                    .foregroundStyle(task.atRisk ? .orange : .secondary)
            }
            if let time = task.dueTime {
                Label(time, systemImage: "clock").foregroundStyle(.secondary)
            }
            if let until = task.spansUntil {
                Label("through \(Format.dayLabel(until))", systemImage: "arrow.right.to.line")
                    .foregroundStyle(.secondary)
                    .help("Too big for one day: the rest is counted on the following days")
            }
            if task.moved {
                Text("\(Format.shortDate(task.originalDueDate)) → \(Format.shortDate(task.dueDate))")
                    .foregroundStyle(Theme.planning)
                if !task.movable { Text("plan only").foregroundStyle(.secondary).italic() }
            }
            ForEach(task.labels, id: \.self) { LabelChip(name: $0) }
        }
        .appFont(.caption)
    }
}

struct LabelChip: View {
    let name: String

    var body: some View {
        Text("@\(name)")
            .padding(.horizontal, 5).padding(.vertical, 1)
            .background(Capsule().fill(.secondary.opacity(0.15)))
    }
}

private struct RowButtons: View {
    @EnvironmentObject var model: AppModel
    let task: TaskItem
    @State private var pickingColor = false

    var body: some View {
        HStack(spacing: 6) {
            Button {
                if task.running { pickingColor = true } else {
                    Task { await model.startTimer(task.id) }
                }
            } label: {
                Image(systemName: task.running ? "stop.circle.fill" : "play.circle")
                    .foregroundStyle(task.running ? .red : .green)
            }
            .help(task.running ? "Stop and log to the calendar" : "Start a timer")
            Button { Task { await model.toggleFixed(task.id) } } label: {
                Image(systemName: task.fixed ? "pin.fill" : "pin")
                    .contentTransition(.symbolEffect(.replace))
            }
            .help(task.fixed ? "Remove @fixed" : "Add @fixed so the planner leaves it on its day")
            Button { model.detailsTaskId = task.id } label: { Image(systemName: "info.circle") }
                .help("Details")
            if let url = URL(string: task.url) {
                Link(destination: url) { Image(systemName: "link") }
                    .help("Open in Todoist")
            }
        }
        .buttonStyle(.borderless)
        .appFont(.title3)
        .popover(isPresented: $pickingColor) {
            ColorPicker(title: "Log to calendar") { color in
                pickingColor = false
                Task { await model.stopTimer(task.id, color: color, thenComplete: false) }
            }
        }
    }
}

/// Complete, at the card's left edge, away from the other buttons so it isn't hit by mistake.
/// Fills with a check and bounces as soon as it's clicked; the card then fades out
/// while Todoist is told.
struct DoneButton: View {
    @EnvironmentObject var model: AppModel
    let id: String
    let priority: Int
    var running = false
    @State private var pickingColor = false
    @State private var hovering = false

    private var done: Bool { model.pending.completing.contains(id) }

    var body: some View {
        Button {
            if running { pickingColor = true } else {
                Task { await model.complete(id) }
            }
        } label: {
            Image(systemName: done ? "checkmark.circle.fill" : (hovering ? "checkmark.circle" : "circle"))
                .foregroundStyle(done ? Color.green : Theme.priority(priority))
                .contentTransition(.symbolEffect(.replace))
                .symbolEffect(.bounce, value: done)
                .scaleEffect(done ? 1.15 : 1)
        }
        .buttonStyle(.borderless)
        .appFont(.title3)
        .disabled(done)
        .onHover { hovering = $0 }
        .help(running ? "Stop the timer, log it, and complete" : "Complete")
        .popover(isPresented: $pickingColor) {
            ColorPicker(title: "Log and complete") { color in
                pickingColor = false
                Task { await model.stopTimer(id, color: color, thenComplete: true) }
            }
        }
    }
}

/// Event color chooser shown when a timer stops.
struct ColorPicker: View {
    @EnvironmentObject var model: AppModel
    let title: String
    let choose: (Int?) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).appFont(.headline).padding(.bottom, 4)
            ForEach(model.colors) { color in
                Button { choose(color.colorId) } label: {
                    HStack {
                        Circle().fill(Color(hex: color.hex) ?? .secondary.opacity(0.3)).frame(width: 14, height: 14)
                        Text(color.name)
                        Spacer()
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .padding()
        .scaledWidth(230)
        .appFont(.body)
    }
}

/// Running timers in a band under the header, wrapping onto more lines when
/// several run, each counting up every second.
struct TimerRibbon: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        if let timers = model.snapshot?.timers, !timers.isEmpty {
            TimelineView(.periodic(from: .now, by: 1)) { context in
                FlowRow(spacing: 8) {
                    ForEach(timers) { TimerChip(timer: $0, now: context.date) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 6)
            .background(Color.green.opacity(0.08))
            .overlay(alignment: .top) { Divider() }
        }
    }
}

/// A running timer in the ribbon: elapsed time and a stop button that logs it.
struct TimerChip: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.textScale) private var scale
    let timer: RunningTimer
    let now: Date
    @State private var pickingColor = false

    var body: some View {
        HStack(spacing: 4) {
            Image(systemName: timer.isLog ? "stopwatch" : "record.circle").foregroundStyle(.red)
            Text(Markdown.inline(timer.title)).lineLimit(1).frame(maxWidth: 260 * scale, alignment: .leading)
            Text(Format.elapsed(since: timer.startedAt, now: now)).monospacedDigit().bold()
            Button { pickingColor = true } label: { Image(systemName: "stop.fill").foregroundStyle(.red) }
                .buttonStyle(.borderless)
                .help("Stop and log to the calendar")
        }
        .appFont(.callout)
        .padding(.horizontal, 8).padding(.vertical, 3)
        .background(Capsule().fill(.green.opacity(0.18)))
        .contextMenu {
            Button("Discard without logging") { Task { await model.discardTimer(timer.taskId) } }
        }
        .popover(isPresented: $pickingColor) {
            ColorPicker(title: "Log to calendar") { color in
                pickingColor = false
                Task { await model.stopTimer(timer.taskId, color: color, thenComplete: false) }
            }
        }
    }
}

/// Start timing work that has no task, like `todoist log`. ⌘L opens it with
/// the cursor in the first field.
struct LogButton: View {
    @EnvironmentObject var model: AppModel
    @State private var title = ""
    @State private var notes = ""
    @FocusState private var titleFocused: Bool

    var body: some View {
        Button { model.loggingTime = true } label: { Label("Log", systemImage: "stopwatch") }
            .help("Time something that isn't a task, then log it to the calendar (⌘L)")
            .popover(isPresented: $model.loggingTime) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("What are you working on?").appFont(.headline)
                    TextField("e.g. Acme call", text: $title).scaledWidth(260).onSubmit(start)
                        .focused($titleFocused)
                    TextField("Notes for the calendar event (optional)", text: $notes).scaledWidth(260)
                    HStack {
                        Spacer()
                        Button("Start", action: start).keyboardShortcut(.defaultAction)
                            .disabled(title.trimmingCharacters(in: .whitespaces).isEmpty)
                    }
                }
                .padding()
                .appFont(.body)
                .focusOnAppear($titleFocused)
            }
    }

    private func start() {
        guard !title.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        model.loggingTime = false
        let (what, extra) = (title, notes)
        title = ""
        notes = ""
        Task { await model.startLog(what, extra) }
    }
}

/// Add a task with Todoist's quick-add syntax (⌘N). With no #Project it goes
/// to the Inbox, and with no date phrase it has no date, as in Todoist.
struct NewTaskButton: View {
    @EnvironmentObject var model: AppModel
    @State private var text = ""
    @State private var keepDate = false
    @State private var error: String?
    @FocusState private var focused: Bool

    private var parsed: QuickAdd {
        QuickAdd.parse(text, projects: model.snapshot?.projects ?? [], keepDateAsText: keepDate)
    }

    var body: some View {
        Button { model.addingTask = true } label: { Label("Add", systemImage: "plus") }
            .help("Add a task (⌘N)")
            .popover(isPresented: $model.addingTask) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("New task").appFont(.headline)
                    TextField("e.g. Call Tom tomorrow p2 @phone #Home", text: $text)
                        .scaledWidth(340)
                        .focused($focused)
                        .onSubmit(save)
                    FlowRow { QuickAddChips(tokens: parsed.tokens, keepDate: $keepDate) }
                        .appFont(.caption)
                    if let error { Text(error).foregroundStyle(.red).appFont(.caption) }
                    HStack {
                        Text("Inbox unless you add #Project").appFont(.caption).foregroundStyle(.secondary)
                        Spacer()
                        Button("Add", action: save).keyboardShortcut(.defaultAction)
                            .disabled(parsed.content.isEmpty)
                    }
                }
                .padding()
                .appFont(.body)
                .focusOnAppear($focused)
                .onChange(of: text) { _, _ in error = nil }
            }
    }

    private func save() {
        let result = parsed
        do {
            let changes = try result.newTask()
            model.addingTask = false
            text = ""
            keepDate = false
            Task { await model.addTask(changes, title: result.content) }
        } catch {
            self.error = error.localizedDescription
        }
    }
}

extension View {
    /// Put the cursor in a popover's field as soon as it opens, even when a
    /// menu shortcut opened it. SwiftUI focus alone is set before the popover's
    /// window is key, so the field never gets it; this also asks AppKit directly.
    func focusOnAppear(_ focus: FocusState<Bool>.Binding) -> some View {
        background(FirstFieldFocuser())
            .onAppear { DispatchQueue.main.async { focus.wrappedValue = true } }
    }
}

/// Once in a window, makes that window key and its first editable text field
/// the first responder.
private struct FirstFieldFocuser: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView { FocusingView() }
    func updateNSView(_ view: NSView, context: Context) {}

    final class FocusingView: NSView {
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { [weak self] in self?.focusFirstField() }
        }

        private func focusFirstField() {
            guard let window, let field = window.contentView.flatMap(Self.firstField) else { return }
            window.makeKey()
            window.makeFirstResponder(field)
        }

        static func firstField(in view: NSView) -> NSTextField? {
            if let field = view as? NSTextField, field.isEditable { return field }
            return view.subviews.lazy.compactMap(firstField).first
        }
    }
}

private struct DragPreview: View {
    let task: TaskItem

    var body: some View {
        Text(Markdown.inline(task.content)).padding(6).background(RoundedRectangle(cornerRadius: 6).fill(.background))
    }
}

/// Lays children out left to right, wrapping onto new lines.
struct FlowRow: Layout {
    var spacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        arrange(width: proposal.width ?? .infinity, subviews: subviews).size
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let layout = arrange(width: bounds.width, subviews: subviews)
        for (subview, origin) in zip(subviews, layout.origins) {
            subview.place(at: CGPoint(x: bounds.minX + origin.x, y: bounds.minY + origin.y), proposal: .unspecified)
        }
    }

    private func arrange(width: CGFloat, subviews: Subviews) -> (size: CGSize, origins: [CGPoint]) {
        Flow.arrange(sizes: subviews.map { $0.sizeThatFits(.unspecified) }, width: width, spacing: spacing)
    }
}

extension Color {
    init?(hex: String?) {
        guard let hex, hex.hasPrefix("#"), let value = UInt32(hex.dropFirst(), radix: 16) else { return nil }
        self.init(red: Double((value >> 16) & 0xFF) / 255,
                  green: Double((value >> 8) & 0xFF) / 255,
                  blue: Double(value & 0xFF) / 255)
    }
}
