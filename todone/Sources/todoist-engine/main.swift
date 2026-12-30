// Runs TodoistEngine for Python (todoist_cli/engine.py): one JSON request per line on stdin, one reply
// per line on stdout. Ends when stdin closes, or at once when the program that started it goes away.
import Dispatch
import Foundation
import TodoistEngine

// A closed stdin is only noticed between requests. One that never finishes (an endless loop) would run on alone,
// using a whole core, after its caller was killed. So watch the caller from another thread, whatever this one is doing.
let caller = getppid()
let callerExit = DispatchSource.makeProcessSource(identifier: caller, eventMask: .exit, queue: .global())
callerExit.setEventHandler { _exit(0) }
callerExit.activate()
if caller == 1 || getppid() != caller { _exit(0) }  // it went before the watch began

while let line = readLine() {
    FileHandle.standardOutput.write(Engine.standard.handle(Data(line.utf8)) + Data([0x0A]))
}
