// HTTP to the local monitor: GET /api/sessions (ETag) and /api/health with
// X-Token, 3 s timeouts, no cache, no cookies, no proxy, bodies capped at
// 1 MB (a bigger answer is cancelled and treated as a failure). Callbacks run on
// the main thread in the common run-loop modes, so they also arrive while the
// menu is open (OperationQueue.main is not serviced during menu tracking).

import Foundation

enum FetchResult {
    case ok(Data)
    case notModified
    case forbidden      // 403: wrong or missing access code
    case failed         // refused, timed out, bad status, too big
}

final class MonitorClient: NSObject, URLSessionDataDelegate {
    static let maxBody = 1 << 20

    let port: Int
    private var session: URLSession!
    private var etag: String?
    private struct Pending {
        var data = Data()
        var useETag: Bool
        var done: (FetchResult) -> Void
    }
    private var pending: [Int: Pending] = [:]
    private let lock = NSLock()
    private let queue: OperationQueue = {
        let q = OperationQueue()
        q.maxConcurrentOperationCount = 1
        return q
    }()

    init(port: Int) {
        self.port = port
        super.init()
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 3
        c.timeoutIntervalForResource = 5
        c.urlCache = nil
        c.requestCachePolicy = .reloadIgnoringLocalCacheData
        c.httpShouldSetCookies = false
        c.httpCookieStorage = nil
        c.connectionProxyDictionary = [:]
        c.httpMaximumConnectionsPerHost = 2
        c.waitsForConnectivity = false
        session = URLSession(configuration: c, delegate: self, delegateQueue: queue)
    }

    func resetETag() { lock.lock(); etag = nil; lock.unlock() }

    func sessions(token: String, done: @escaping (FetchResult) -> Void) {
        get("/api/sessions", token: token, useETag: true, done: done)
    }

    func health(token: String, done: @escaping (FetchResult) -> Void) {
        get("/api/health", token: token, useETag: false, done: done)
    }

    private func get(_ path: String, token: String, useETag: Bool, done: @escaping (FetchResult) -> Void) {
        guard let url = URL(string: "http://127.0.0.1:\(port)\(path)") else { return done(.failed) }
        var req = URLRequest(url: url)
        req.httpMethod = "GET"
        req.setValue(token, forHTTPHeaderField: "X-Token")
        lock.lock()
        if useETag, let tag = etag { req.setValue(tag, forHTTPHeaderField: "If-None-Match") }
        let task = session.dataTask(with: req)
        pending[task.taskIdentifier] = Pending(useETag: useETag, done: done)
        lock.unlock()
        task.resume()
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        completionHandler(response.expectedContentLength > Int64(MonitorClient.maxBody) ? .cancel : .allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        lock.lock()
        defer { lock.unlock() }
        guard var p = pending[dataTask.taskIdentifier] else { return }
        if p.data.count + data.count > MonitorClient.maxBody {
            dataTask.cancel()
            return
        }
        p.data.append(data)
        pending[dataTask.taskIdentifier] = p
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        lock.lock()
        let entry = pending.removeValue(forKey: task.taskIdentifier)
        var result = FetchResult.failed
        if let p = entry, error == nil, let http = task.response as? HTTPURLResponse {
            switch http.statusCode {
            case 200:
                if p.useETag { etag = http.value(forHTTPHeaderField: "ETag") }
                result = .ok(p.data)
            case 304: result = .notModified
            case 403: result = .forbidden
            default: break
            }
        }
        lock.unlock()
        guard let done = entry?.done else { return }
        RunLoop.main.perform(inModes: [.common]) { done(result) }
        CFRunLoopWakeUp(CFRunLoopGetMain())
    }
}
