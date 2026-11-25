import SwiftUI
import WebKit

/// The game's web pages in a full-screen web view, with the native microphone bridge.
struct TableWebView: UIViewRepresentable {
    let url: URL
    let reloadToken: Int
    var onFailure: () -> Void
    var onSuccess: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()                  // keeps the seat and join code between launches
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = []
        let content = config.userContentController
        content.add(context.coordinator.speech, name: "dndSpeech")
        // Tells the page it's inside the app, so the talk button uses the app's microphone.
        content.addUserScript(WKUserScript(source: "window.dndNativeApp = true;",
                                           injectionTime: .atDocumentStart, forMainFrameOnly: false))

        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = context.coordinator
        web.uiDelegate = context.coordinator
        web.isOpaque = false
        web.backgroundColor = UIColor(red: 0.07, green: 0.055, blue: 0.043, alpha: 1)
        web.scrollView.contentInsetAdjustmentBehavior = .never
        web.allowsBackForwardNavigationGestures = false
        if #available(iOS 16.4, *) { web.isInspectable = true }   // Safari > Develop can inspect it

        let refresh = UIRefreshControl()                          // pull down to reload
        refresh.addTarget(context.coordinator, action: #selector(Coordinator.pullToRefresh(_:)), for: .valueChanged)
        web.scrollView.refreshControl = refresh
        web.scrollView.alwaysBounceVertical = true             // so the pull works even when nothing scrolls

        context.coordinator.speech.webView = web
        context.coordinator.lastToken = reloadToken
        web.load(URLRequest(url: url))
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {
        context.coordinator.parent = self
        if context.coordinator.lastToken != reloadToken {
            context.coordinator.lastToken = reloadToken
            web.load(URLRequest(url: url))
        }
    }

    static func dismantleUIView(_ web: WKWebView, coordinator: Coordinator) {
        web.configuration.userContentController.removeScriptMessageHandler(forName: "dndSpeech")
        coordinator.speech.stop()
    }

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate {
        var parent: TableWebView
        var lastToken = 0
        let speech = SpeechBridge()

        init(_ parent: TableWebView) { self.parent = parent }

        @objc func pullToRefresh(_ sender: UIRefreshControl) {
            speech.webView?.reload()
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { sender.endRefreshing() }
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { parent.onSuccess() }
        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { failed(error) }
        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { failed(error) }

        private func failed(_ error: Error) {
            if (error as NSError).code == NSURLErrorCancelled { return }
            parent.onFailure()
        }

        // The page reloads itself if the web content process dies (e.g. low memory).
        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }

        // The pages use alert() and confirm() (e.g. "Pick a different seat?").
        func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
            let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
            present(alert, from: webView, orElse: completionHandler)
        }

        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
            let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(false) })
            alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(true) })
            present(alert, from: webView, orElse: { completionHandler(false) })
        }

        private func present(_ alert: UIAlertController, from view: UIView, orElse fallback: @escaping () -> Void) {
            guard var top = view.window?.rootViewController else { fallback(); return }
            while let next = top.presentedViewController { top = next }
            top.present(alert, animated: true)
        }
    }
}
