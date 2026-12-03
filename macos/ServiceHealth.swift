import Foundation

// Keep the decision to start a second process independent of menu rendering.
enum ServiceHealth: Equatable {
    case running(String)
    case absent
    case unavailable

    init(data: Data?, response: URLResponse?, error: Error?) {
        if let response = response as? HTTPURLResponse, response.statusCode == 200,
           let data, let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           json["ok"] as? Bool == true, let version = json["version"] as? String {
            self = .running(version)
        } else if response == nil, (error as? URLError)?.code == .cannotConnectToHost {
            self = .absent
        } else {
            self = .unavailable
        }
    }

    var version: String? {
        if case let .running(version) = self { return version }
        return nil
    }

    func mayStartBundled(externalService: Bool) -> Bool {
        self == .absent && !externalService
    }
}
