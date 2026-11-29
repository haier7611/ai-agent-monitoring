// Start at Login (spec 4.7): SMAppService.mainApp behind a small protocol so
// the first-launch default and the toggle can be unit-tested with a fake.

import Foundation
import ServiceManagement

enum LoginState: Equatable {
    case on
    case off
    case needsApproval   // registered, waiting for the user in System Settings > Login Items
}

protocol LoginService: AnyObject {
    var state: LoginState { get }
    func register() throws
    func unregister() throws
    func openSettings()
}

protocol FlagStore: AnyObject {
    func bool(forKey key: String) -> Bool
    func set(_ value: Bool, forKey key: String)
}

extension UserDefaults: FlagStore {}

final class LoginItemController {
    static let defaultAppliedKey = "loginItemDefaultApplied"
    let service: LoginService
    let store: FlagStore

    init(service: LoginService, store: FlagStore) {
        self.service = service
        self.store = store
    }

    /// First launch only: turn Start at Login on. Later launches respect the
    /// user's choice (even if they turned it off).
    func applyFirstLaunchDefault() {
        if store.bool(forKey: LoginItemController.defaultAppliedKey) { return }
        store.set(true, forKey: LoginItemController.defaultAppliedKey)
        if service.state == .off { try? service.register() }
    }

    var isOn: Bool { return service.state == .on }

    /// Menu toggle. Waiting for approval opens System Settings instead.
    func toggle() {
        switch service.state {
        case .on: try? service.unregister()
        case .off:
            try? service.register()
            if service.state == .needsApproval { service.openSettings() }
        case .needsApproval: service.openSettings()
        }
    }
}

/// The real thing. Only used by release builds (debug builds use MemoryLoginService
/// so test runs never register a login item on the developer's Mac).
@available(macOS 13.0, *)
final class AppServiceLoginService: LoginService {
    var state: LoginState {
        switch SMAppService.mainApp.status {
        case .enabled: return .on
        case .requiresApproval: return .needsApproval
        default: return .off
        }
    }
    func register() throws { try SMAppService.mainApp.register() }
    func unregister() throws { try SMAppService.mainApp.unregister() }
    func openSettings() { SMAppService.openSystemSettingsLoginItems() }
}

/// In-memory stand-in for tests and debug builds.
final class MemoryLoginService: LoginService {
    var state: LoginState = .off
    var approvalNeeded = false
    var registerCalls = 0
    var settingsOpened = 0
    func register() throws {
        registerCalls += 1
        state = approvalNeeded ? .needsApproval : .on
    }
    func unregister() throws { state = .off }
    func openSettings() { settingsOpened += 1 }
}

final class MemoryFlagStore: FlagStore {
    var values: [String: Bool] = [:]
    func bool(forKey key: String) -> Bool { return values[key] ?? false }
    func set(_ value: Bool, forKey key: String) { values[key] = value }
}
