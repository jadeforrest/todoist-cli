// Runs TodoistEngine for Python (todoist_cli/engine.py): one JSON request per line on stdin, one reply
// per line on stdout. Ends when stdin closes, so it can't outlive the program that started it.
import Foundation
import TodoistEngine

while let line = readLine() {
    FileHandle.standardOutput.write(Engine.standard.handle(Data(line.utf8)) + Data([0x0A]))
}
