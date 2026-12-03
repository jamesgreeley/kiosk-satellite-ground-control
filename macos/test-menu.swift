import Foundation

@main
struct MenuTests {
    static func main() {
        let url = URL(string: "http://127.0.0.1:10900/health")!
        func response(_ status: Int) -> HTTPURLResponse {
            HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)!
        }
        let valid = Data(#"{"ok":true,"version":"2026.11.17"}"#.utf8)
        let running = ServiceHealth(data: valid, response: response(200), error: nil)
        precondition(running.version == "2026.11.17")
        precondition(!running.mayStartBundled(externalService: false))
        let refused = ServiceHealth(data: nil, response: nil, error: URLError(.cannotConnectToHost))
        precondition(refused.mayStartBundled(externalService: false))
        precondition(!refused.mayStartBundled(externalService: true))
        for health in [
            ServiceHealth(data: nil, response: nil, error: URLError(.timedOut)),
            ServiceHealth(data: nil, response: nil, error: URLError(.networkConnectionLost)),
            ServiceHealth(data: valid, response: response(503), error: nil),
            ServiceHealth(data: Data("{}".utf8), response: response(200), error: nil),
            ServiceHealth(data: nil, response: response(200), error: nil)
        ] {
            precondition(health == .unavailable)
            precondition(!health.mayStartBundled(externalService: false))
        }
        print("Menu service health tests passed.")
    }
}
