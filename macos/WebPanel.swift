import AppKit
import WebKit

/// A single in-memory window for the loopback service. No JavaScript-to-native
/// command bridge and no navigation to other origins inside this web view.
@MainActor
final class WebPanel: NSObject, WKNavigationDelegate, WKUIDelegate {
    let view: WKWebView
    var onFailure: (() -> Void)?
    var onReady: (() -> Void)?

    private var endpoint: URL?

    override init() {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        view = WKWebView(frame: .zero, configuration: configuration)
        super.init()
        view.uiDelegate = self
        view.navigationDelegate = self
        view.allowsLinkPreview = false
        view.allowsBackForwardNavigationGestures = false
    }

    func open(_ url: URL) {
        guard let port = url.port, (1...65535).contains(port),
              url.absoluteString.range(of: #"^http://127\.0\.0\.1:[1-9][0-9]{0,4}/#[a-zA-Z0-9_-]{43}$"#,
                                       options: .regularExpression) != nil else {
            onFailure?()
            return
        }
        endpoint = url
        view.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10))
    }

    private func local(_ url: URL?) -> Bool {
        guard let endpoint = endpoint, let url = url, let port = endpoint.port else { return false }
        // The page removes its fragment immediately after boot.
        return url == endpoint || url.absoluteString == "http://127.0.0.1:\(port)/"
    }

    private func local(_ frame: WKFrameInfo) -> Bool {
        let origin = frame.securityOrigin
        return frame.isMainFrame && origin.protocol == "http" &&
               origin.host == "127.0.0.1" && origin.port == endpoint?.port
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        let ok = action.targetFrame?.isMainFrame == true && !action.shouldPerformDownload &&
                 action.request.httpMethod == "GET" && local(action.request.url)
        decisionHandler(ok ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping @MainActor (WKNavigationResponsePolicy) -> Void) {
        let ok = response.isForMainFrame && local(response.response.url) &&
                 (response.response as? HTTPURLResponse)?.statusCode == 200 &&
                 response.response.mimeType == "text/html"
        decisionHandler(ok ? .allow : .cancel)
        if !ok { onFailure?() }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if local(webView.url) { onReady?() }
    }

    private func failed(_ error: Error) {
        let error = error as NSError
        if error.domain == NSURLErrorDomain && error.code == NSURLErrorCancelled { return }
        // Older WebKit reports an intentional download as an interrupted load.
        if error.code == 102 && [WKError.errorDomain, "WebKitErrorDomain"].contains(error.domain) { return }
        onFailure?()
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        failed(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        failed(error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { onFailure?() }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor (Bool) -> Void) {
        guard local(frame), let window = view.window else { completionHandler(false); return }
        let alert = NSAlert()
        alert.messageText = "Brainstorm"
        alert.informativeText = message
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: "Confirm")
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertSecondButtonReturn) }
    }

}
