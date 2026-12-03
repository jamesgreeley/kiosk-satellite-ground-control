import AppKit
import ServiceManagement

final class Monitor: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let status = NSMenuItem()
    private let version = NSMenuItem()
    private let address = NSMenuItem(title: "Home Assistant Address…", action: #selector(configure), keyEquivalent: "")
    private let logs = NSMenuItem(title: "Show Bundled Service Log", action: #selector(showLog), keyEquivalent: "")
    private let quitItem = NSMenuItem(title: "Quit Ground Control", action: #selector(quit), keyEquivalent: "q")
    private let open = NSMenuItem(title: "Open Ground Control", action: #selector(openUI), keyEquivalent: "")
    private let control = NSMenuItem(title: "Start Service", action: #selector(toggle), keyEquivalent: "")
    private let login = NSMenuItem(title: "Launch at Login", action: #selector(toggleLogin), keyEquivalent: "")
    private let base = URL(string: "http://127.0.0.1:10900")!
    private let data = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Ground Control")
    private var log: URL { data.appendingPathComponent("menu-service.log") }
    private var child: Process?
    private var polling = false
    private var healthy = false
    private var firstCheck = true
    private var externalService = false
    private var health = ServiceHealth.unavailable
    private var lastFailure: String?
    private var stopping = false
    private var haURL: String { UserDefaults.standard.string(forKey: "HomeAssistantURL") ?? "http://homeassistant.local:8123" }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        menu.delegate = self
        menu.autoenablesItems = false
        status.isEnabled = false
        version.isEnabled = false
        for entry in [status, version, .separator(), open, control, address, logs] { menu.addItem(entry) }
        menu.addItem(.separator())
        menu.addItem(login)
        menu.addItem(quitItem)
        for entry in menu.items { entry.target = self }
        item.menu = menu
        display("Checking service…", "circle.dotted")
        control.isEnabled = false
        check()
        let timer = Timer(timeInterval: 3, repeats: true) { [weak self] _ in self?.check() }
        RunLoop.main.add(timer, forMode: .common)
    }

    func menuWillOpen(_ menu: NSMenu) {
        refreshLogin()
        refresh()
    }

    private func refreshLogin() {
        let state = SMAppService.mainApp.status
        login.state = state == .enabled ? .on : .off
        login.title = state == .requiresApproval ? "Launch at Login (Approval Required)…" : "Launch at Login"
    }

    @objc private func toggleLogin() {
        let service = SMAppService.mainApp
        defer { refreshLogin() }
        do {
            switch service.status {
            case .enabled:
                try service.unregister()
            case .requiresApproval:
                SMAppService.openSystemSettingsLoginItems()
            default:
                try service.register()
                if service.status == .requiresApproval {
                    SMAppService.openSystemSettingsLoginItems()
                }
            }
        } catch {
            if service.status == .requiresApproval {
                SMAppService.openSystemSettingsLoginItems()
            } else {
                let alert = NSAlert(error: error)
                alert.messageText = "Couldn’t change Launch at Login"
                alert.informativeText = error.localizedDescription
                NSApp.activate(ignoringOtherApps: true)
                alert.runModal()
            }
        }
    }

    private func display(_ text: String, _ symbol: String) {
        status.title = text
        item.button?.image = NSImage(systemSymbolName: symbol, accessibilityDescription: text)
        item.button?.image?.isTemplate = true
        item.button?.toolTip = "Ground Control — " + text
        open.isEnabled = healthy
    }

    private func check(startIfAbsent: Bool = false) {
        guard !polling else { return }
        polling = true
        refresh()
        let request = URLRequest(url: base.appendingPathComponent("health"),
                                 cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 2)
        let checkedChild = child
        URLSession.shared.dataTask(with: request) { data, response, error in
            let result = ServiceHealth(data: data, response: response, error: error)
            DispatchQueue.main.async {
                self.polling = false
                // Discard a reply from a process that exited during the request.
                // Otherwise its last healthy reply could look like an external service.
                guard self.child === checkedChild else { self.check(); return }
                self.health = result
                self.healthy = result.version != nil
                if self.healthy && self.child == nil { self.externalService = true }
                let requestedStart = self.firstCheck || startIfAbsent
                self.firstCheck = false
                // A slow or unhealthy service must never be mistaken for a free port.
                if requestedStart && result.mayStartBundled(externalService: self.externalService) {
                    self.start()
                }
                self.refresh()
            }
        }.resume()
    }

    private func refresh() {
        control.title = externalService ? "Managed Externally" : (child == nil ? "Start Service" : "Stop Service")
        control.isEnabled = !externalService && !stopping && (child != nil || (!polling && health == .absent))
        control.toolTip = externalService ? "Manage this service from the installation that started it." : nil
        address.isEnabled = !externalService
        address.toolTip = externalService ? "This setting applies only to the bundled service." : nil
        logs.isEnabled = !externalService && FileManager.default.fileExists(atPath: log.path)
        logs.toolTip = externalService ? "The external installation manages its own logs." : nil
        quitItem.title = child == nil ? "Quit Ground Control" : "Quit and Stop Service"
        let appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "Unknown"
        version.title = health.version.map { "Service \($0) · App \(appVersion)" } ?? "App \(appVersion)"
        if stopping { display("Stopping…", "clock") }
        else if healthy { display(externalService ? "Running — external service" : "Running", "checkmark.circle.fill") }
        else if child != nil { display("Waiting for service…", "clock") }
        else if externalService { display("External service unavailable", "exclamationmark.circle") }
        else if firstCheck { display("Checking service…", "circle.dotted") }
        else if health == .unavailable { display("Service not responding", "exclamationmark.circle") }
        else { display(lastFailure ?? "Stopped", "stop.circle") }
    }

    private func start() {
        guard !externalService, child == nil, let resources = Bundle.main.resourceURL else { return }
        let process = Process()
        process.executableURL = resources.appendingPathComponent("runtime/bin/python3.12")
        process.arguments = ["-IBu", "-m", "ground_control"]
        process.environment = ["HOME": NSHomeDirectory(), "PATH": "/usr/bin:/bin", "TMPDIR": NSTemporaryDirectory(),
                               "DATA_DIR": data.path, "MODELS_DIR": resources.appendingPathComponent("models").path,
                               "HA_URL": haURL, "PORT": "10900"]
        do {
            try FileManager.default.createDirectory(at: data, withIntermediateDirectories: true)
            // Keep the last two service sessions for diagnosis.
            if FileManager.default.fileExists(atPath: log.path) {
                let previous = log.appendingPathExtension("previous")
                if FileManager.default.fileExists(atPath: previous.path) { try FileManager.default.removeItem(at: previous) }
                try FileManager.default.moveItem(at: log, to: previous)
            }
            try Data().write(to: log)
            let handle = try FileHandle(forWritingTo: log)
            defer { try? handle.close() }
            process.standardOutput = handle
            process.standardError = handle
            process.terminationHandler = { task in
                DispatchQueue.main.async {
                    guard self.child === task else { return }
                    self.child = nil
                    self.healthy = false
                    if !self.stopping { self.lastFailure = "Service exited (\(task.terminationStatus)) — see log" }
                    self.stopping = false
                    self.refresh()
                    self.check()
                }
            }
            try process.run()
            child = process
            lastFailure = nil
        } catch { lastFailure = error.localizedDescription }
        refresh()
    }

    @objc private func toggle() {
        if let process = child {
            stopping = true
            if process.isRunning { process.terminate() }
            refresh()
        } else if !healthy { check(startIfAbsent: true) }
    }

    @objc private func configure() {
        let alert = NSAlert()
        alert.messageText = "Home Assistant address"
        alert.informativeText = "Enter the URL you use for Home Assistant. Stop and start the bundled service to apply it."
        let field = NSTextField(string: haURL)
        field.frame.size = NSSize(width: 340, height: 24)
        alert.accessoryView = field
        alert.addButton(withTitle: "Save")
        alert.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        while alert.runModal() == .alertFirstButtonReturn {
            let value = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            if let url = URL(string: value), ["http", "https"].contains(url.scheme?.lowercased() ?? ""), url.host != nil {
                UserDefaults.standard.set(value, forKey: "HomeAssistantURL")
                return
            }
            alert.informativeText = "Enter an http or https URL with a hostname."
        }
    }

    @objc private func openUI() { NSWorkspace.shared.open(base) }
    @objc private func showLog() { NSWorkspace.shared.activateFileViewerSelecting([log]) }
    @objc private func quit() { NSApp.terminate(nil) }
    func applicationWillTerminate(_ notification: Notification) {
        if let process = child, process.isRunning { process.terminate() }
    }
}

@main
struct GroundControlMenu {
    static func main() {
        let app = NSApplication.shared
        let monitor = Monitor()
        app.delegate = monitor
        app.run()
    }
}
