import AppKit
import SwiftUI
import TodoneCore

struct ContentView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        VStack(spacing: 0) {
            HeaderBar()
            TimerRibbon()
            if model.snapshot?.planning == true { PlanningBanner() }
            MessageBanners()
            Divider()
            if let snapshot = model.shown {
                Board(snapshot: snapshot)
            } else {
                ProgressView("Loading tasks…").frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            Divider()
            Text("? help")
                .appFont(.caption)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .trailing)
                .padding(.horizontal, 14)
                .padding(.vertical, 3)
        }
        .overlay {
            if model.showingHelp { ShortcutHelp() }
        }
        .background(model.snapshot?.planning == true ? Theme.planningTint : Color(nsColor: .windowBackgroundColor))
        .overlay {
            if model.snapshot?.planning == true {
                RoundedRectangle(cornerRadius: 6).strokeBorder(Theme.planning, lineWidth: 3).allowsHitTesting(false)
            }
        }
        .background(WindowReader { model.mainWindow = $0 })
        .onAppear { model.installKeyMonitor() }
        .onAppear {
            // Once the window exists: apply the one-time default size first, then, if launched
            // with the planner open (--planner), fill the screen (saving the migrated frame).
            DispatchQueue.main.async {
                model.migrateWindowSize()
                if model.showPlanner { model.applyPlannerWindow(planner: true) }
            }
        }
        .onChange(of: model.showPlanner) { _, planner in
            model.applyPlannerWindow(planner: planner)
        }
        .sheet(item: Binding(
            get: { model.detailsTaskId.map(DetailsTarget.init) },
            set: { model.detailsTaskId = $0?.id }
        )) { target in
            DetailsView(taskId: target.id).environmentObject(model).textSize(model.textSize)
        }
        .onChange(of: model.textSize) { _, _ in
            // The planner fills the screen; leave that frame alone.
            if !model.showPlanner { resizeWindow(planner: false) }
        }
    }
}

private struct DetailsTarget: Identifiable { let id: String }

/// Reports the window this view is in, as soon as it is in one.
private struct WindowReader: NSViewRepresentable {
    let found: (NSWindow) -> Void

    func makeNSView(context: Context) -> Reader { Reader(found: found) }
    func updateNSView(_ view: Reader, context: Context) {}

    final class Reader: NSView {
        private let found: (NSWindow) -> Void

        init(found: @escaping (NSWindow) -> Void) {
            self.found = found
            super.init(frame: .zero)
        }

        @available(*, unavailable)
        required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            if let window { found(window) }
        }
    }
}

/// The ? overview, built from `Shortcuts.all`. Any key (see `BoardState.press`) or a click closes it.
struct ShortcutHelp: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        ZStack {
            Color.black.opacity(0.35).onTapGesture { model.showingHelp = false }
            VStack(alignment: .leading, spacing: 12) {
                Text("Keyboard shortcuts").appFont(.title2, weight: .bold)
                ForEach(Shortcuts.grouped, id: \.group) { section in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(section.group.rawValue.uppercased()).appFont(.caption, weight: .bold).foregroundStyle(.secondary)
                        ForEach(section.rows, id: \.keys) { row in
                            HStack {
                                Text(row.keys).monospaced().frame(width: 130, alignment: .leading)
                                Text(row.title)
                            }
                            .appFont(.callout)
                        }
                    }
                }
                Text("Press any key to close").appFont(.caption).foregroundStyle(.tertiary)
            }
            .padding(20)
            .background(RoundedRectangle(cornerRadius: 10).fill(Color(nsColor: .windowBackgroundColor)))
            .shadow(radius: 12)
        }
    }
}

extension ContentView {
    /// The today column's width for the current text size (the planner fills the screen instead).
    func resizeWindow(planner: Bool) {
        guard let window = NSApp.keyWindow, let screen = window.screen else { return }
        let width = WindowLayout.width(planner: planner, dayColumns: model.snapshot?.columns.count ?? 5,
                                       scale: model.textSize.scale)
        let frame = WindowLayout.frame(current: window.frame, screen: screen.visibleFrame, width: width)
        window.setFrame(frame, display: true, animate: true)
    }
}

struct Board: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.textScale) private var scale
    let snapshot: Snapshot

    var body: some View {
        if model.showPlanner {
            // Everything side by side, scrolling sideways when it's wider than the window.
            ScrollViewReader { proxy in
                ScrollView(.horizontal) {
                    HStack(alignment: .top, spacing: 0) {
                        TaskPanel(title: "Inbox", note: "Inbox tasks outside its sections. Drag onto a day.",
                                  tasks: snapshot.inbox, key: ManualOrder.inbox)
                            .padding(10)
                            .id(BoardColumn.inbox)
                        Divider()
                        TodayColumnView(snapshot: snapshot)
                            .frame(width: WindowLayout.todayMaxWidth * scale)
                            .id(BoardColumn.today)
                        Divider()
                        HStack(alignment: .top, spacing: 10) {
                            ForEach(snapshot.columns) { DayColumnView(column: $0).id(BoardColumn.day($0.date)) }
                            TaskPanel(title: "Unplanned", note: "No date, deadline only, or a day with no column. Drag onto a day.",
                                      tasks: snapshot.tray, key: ManualOrder.tray, dashed: true)
                                .id(BoardColumn.tray)
                            if snapshot.planning {
                                MovedPanel(moved: snapshot.moved ?? [])
                            }
                        }
                        .padding(10)
                    }
                }
                .onChange(of: model.selectedId) { _, id in
                    guard let id, let column = BoardColumn.containing(id, in: snapshot) else { return }
                    withAnimation(.snappy) { proxy.scrollTo(column) }
                }
            }
        } else {
            TodayColumnView(snapshot: snapshot)
        }
    }
}

struct HeaderBar: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        // Where the titles don't fit, buttons drop to icons (their tooltips stay) rather than
        // cutting the titles off: Add and Log first, at the default width, then the rest.
        ViewThatFits(in: .horizontal) {
            row(addAndLogTitles: true, otherTitles: true)
            row(addAndLogTitles: false, otherTitles: true)
            row(addAndLogTitles: false, otherTitles: false)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
    }

    private func row(addAndLogTitles: Bool, otherTitles: Bool) -> some View {
        HStack(spacing: 10) {
            if let today = model.snapshot?.todayColumn {
                Stat(label: "left today", value: Format.minutes(today.capacityMinutes))
                Stat(label: "scheduled", value: Format.minutes(today.plannedMinutes),
                     warn: (today.capacityMinutes ?? .max) < today.plannedMinutes)
            }
            Spacer()
            Group {
                NewTaskButton()
                LogButton()
            }
            .buttonTitles(addAndLogTitles)
            ScheduleButton()
            if model.fakeMode { Text("SAMPLE DATA").appFont(.caption, weight: .bold).foregroundStyle(.orange) }
            if model.busy { ProgressView().controlSize(.small) }
            PlanControls()
            Button { Task { await model.refreshAndCleanUp(forceCalendar: true) } } label: {
                Image(systemName: "arrow.clockwise")
            }
            .help("Refresh tasks and calendar (⌘R)")
            Toggle(isOn: $model.showPlanner) {
                Label("Planner", systemImage: "calendar.day.timeline.left")
            }
            .toggleStyle(.button)
            .help("Show or hide the planner (⌘P)")
        }
        .buttonTitles(otherTitles)
    }
}

private extension View {
    /// Labels with their titles, or as icons alone.
    @ViewBuilder func buttonTitles(_ shown: Bool) -> some View {
        if shown { labelStyle(.titleAndIcon) } else { labelStyle(.iconOnly) }
    }
}

/// Puts today's tasks on the calendar. Off while planning (the board then shows
/// proposed days, not Todoist's) and while a call runs, so a double click can't queue two.
struct ScheduleButton: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Button { Task { await model.scheduleToday() } } label: { Label("Schedule", systemImage: "calendar.badge.plus") }
            .disabled(model.busy || model.snapshot == nil || model.snapshot?.planning == true)
            .help("Put today's tasks on Google Calendar as free time")
    }
}

struct Stat: View {
    let label: String
    let value: String
    var warn = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(value).appFont(.title2, weight: .bold).monospacedDigit().foregroundStyle(warn ? .red : .primary)
            Text(label).appFont(.caption).foregroundStyle(.secondary)
        }
    }
}

struct PlanControls: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        if model.snapshot?.planning == true {
            Button("Cancel") { Task { await model.cancelPlan() } }
            Button("Confirm Plan") { Task { await model.confirmPlan() } }
                .buttonStyle(.borderedProminent)
                .tint(Theme.planning)
        } else if model.showPlanner {
            Button { Task { await model.plan() } } label: { Label("Plan", systemImage: "wand.and.stars") }
                .disabled(model.snapshot?.calendarError != nil)
                .help("Propose a plan for the coming days, like `todoist plan`")
        }
    }
}

struct PlanningBanner: View {
    var body: some View {
        HStack {
            Image(systemName: "pencil.and.ruler")
            Text("Planning — drag tasks to adjust, then Confirm Plan to write the changes.")
            Spacer()
        }
        .appFont(.callout, weight: .bold)
        .foregroundStyle(.white)
        .padding(.horizontal, 14)
        .padding(.vertical, 6)
        .background(Theme.planning)
    }
}

struct MessageBanners: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        VStack(spacing: 0) {
            if let error = model.errorMessage {
                Banner(text: error, color: .red) { model.errorMessage = nil }
            }
            if let calendar = model.snapshot?.calendarError {
                Banner(text: Format.calendarBanner(error: calendar, reauth: model.snapshot?.calendarReauth),
                       color: .orange, dismiss: nil)
            }
            if let notice = model.notice {
                Banner(text: notice, color: .green, fadeAfter: Banner.noticeLifetime) { model.notice = nil }
                    .transition(.opacity)
            }
        }
    }
}

struct Banner: View {
    /// How long a notice (green) stays up before fading. Errors and the calendar
    /// banner stay until dealt with.
    static let noticeLifetime: Duration = .seconds(20)

    let text: String
    let color: Color
    var fadeAfter: Duration? = nil
    let dismiss: (() -> Void)?

    var body: some View {
        HStack(alignment: .top) {
            Text(text).textSelection(.enabled)
            Spacer()
            if let dismiss { Button(action: dismiss) { Image(systemName: "xmark") }.buttonStyle(.plain) }
        }
        .appFont(.callout)
        .padding(.horizontal, 14)
        .padding(.vertical, 6)
        .background(color.opacity(0.15))
        // Keyed on the text, so a new notice restarts the clock.
        .task(id: text) {
            guard let fadeAfter, let dismiss else { return }
            try? await Task.sleep(for: fadeAfter)
            guard !Task.isCancelled else { return }
            withAnimation(.easeOut(duration: 1)) { dismiss() }
        }
    }
}

enum Theme {
    static let planning = Color.purple
    static let planningTint = Color.purple.opacity(0.06)

    private static let priorityColors: [Color] = [.red, .orange, .blue]

    /// P1 red, P2 orange, P3 blue, anything else gray (Todoist's own colors).
    static func priority(_ p: Int) -> Color {
        priorityColors.indices.contains(p - 1) ? priorityColors[p - 1] : .gray
    }
}
