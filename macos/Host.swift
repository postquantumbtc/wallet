import AppKit
import CoreImage
import CoreImage.CIFilterBuiltins
import UniformTypeIdentifiers
import WebKit

typealias Fields = [String: Any]
struct HostError: LocalizedError {
    let text: String
    init(_ text: String) { self.text = text }
    var errorDescription: String? { text }
}

final class Assets: NSObject, WKURLSchemeHandler {
    let root: URL
    init(_ root: URL) { self.root = root.standardizedFileURL.resolvingSymlinksInPath() }
    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        do {
            guard let url = task.request.url, url.host == "app" else { throw HostError("Unknown resource.") }
            let resource = root.appendingPathComponent(url.path == "/" ? "index.html" : url.path).standardizedFileURL.resolvingSymlinksInPath()
            guard resource.path.hasPrefix(root.path + "/") else { throw HostError("Unknown resource.") }
            let types = ["html":"text/html", "js":"text/javascript", "css":"text/css", "ttf":"font/ttf", "svg":"image/svg+xml", "png":"image/png"]
            guard let mime = types[resource.pathExtension] else { throw HostError("Unknown resource.") }
            let data = try Data(contentsOf: resource)
            task.didReceive(URLResponse(url: url, mimeType: mime, expectedContentLength: data.count, textEncodingName: nil))
            task.didReceive(data)
            task.didFinish()
        } catch { task.didFailWithError(error) }
    }
    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {}
}

final class Worker {
    let queue = DispatchQueue(label: "org.postquantumbtc.wallet.service")
    let root: URL, contents: URL
    private var process: Process?, input: FileHandle?, output: FileHandle?
    init(root: URL, contents: URL) { self.root = root; self.contents = contents }

    private func start() throws {
        if process?.isRunning == true { return }
        let child = Process(), incoming = Pipe(), outgoing = Pipe()
        child.executableURL = contents.appendingPathComponent("Helpers/WalletService")
        child.arguments = [root.path, contents.path]
        child.standardInput = incoming; child.standardOutput = outgoing
        child.standardError = FileHandle.nullDevice
        // Only platform paths and the user's home are necessary to run the bundled helpers.
        child.environment = ["PATH":"/usr/bin:/bin", "HOME":FileManager.default.homeDirectoryForCurrentUser.path,
                             "TMPDIR":NSTemporaryDirectory(), "LANG":"en_US.UTF-8", "LC_ALL":"en_US.UTF-8"]
        try child.run()
        process = child; input = incoming.fileHandleForWriting; output = outgoing.fileHandleForReading
    }

    func call(_ action: String, _ params: Fields, complete: @escaping (Any?, String?) -> Void) {
        queue.async {
            do {
                try self.start()
                let id = UUID().uuidString
                var wire = try JSONSerialization.data(withJSONObject: ["id":id, "action":action, "params":params])
                wire.append(10)
                guard let input = self.input, let output = self.output else { throw HostError("Local wallet service is unavailable.") }
                try input.write(contentsOf: wire)
                var reply = Data()
                while reply.last != 10 {
                    let chunk = output.availableData
                    guard !chunk.isEmpty, reply.count + chunk.count < 4_000_000 else { throw HostError("The local wallet service disconnected.") }
                    reply.append(chunk)
                }
                guard let body = try JSONSerialization.jsonObject(with: reply) as? Fields, body["id"] as? String == id else {
                    throw HostError("Unexpected local service response.")
                }
                DispatchQueue.main.async { complete(body["result"], body["error"] as? String) }
            } catch {
                DispatchQueue.main.async { complete(nil, error.localizedDescription) }
            }
        }
    }
    func close() {
        queue.sync {
            try? self.input?.close()
            self.process?.waitUntilExit()
        }
    }
}

enum QR {
    static func png(_ address: String) throws -> Data {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(address.utf8); filter.correctionLevel = "M"
        guard let image = filter.outputImage else { throw HostError("Could not create the QR code.") }
        let extent = image.extent.insetBy(dx: -4, dy: -4)
        let backdrop = CIImage(color: .white).cropped(to: extent)
        let scaled = image.composited(over: backdrop).transformed(by: CGAffineTransform(scaleX: 6, y: 6))
        guard let png = CIContext().pngRepresentation(of: scaled, format: .RGBA8, colorSpace: CGColorSpaceCreateDeviceRGB()) else {
            throw HostError("Could not render the QR code.")
        }
        return png
    }
}

final class App: NSObject, NSApplicationDelegate, WKScriptMessageHandlerWithReply, WKNavigationDelegate {
    var window: NSWindow!, web: WKWebView!, worker: Worker!
    var quitting = false
    func applicationDidFinishLaunching(_ notification: Notification) {
        let contents = Bundle.main.bundleURL.appendingPathComponent("Contents")
        var root = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Qbitcoin Wallet")
        #if WALLET_UI_TEST
        root = URL(fileURLWithPath: ProcessInfo.processInfo.environment["QBIT_TEST_DIRECTORY"]!)
        #endif
        worker = Worker(root: root, contents: contents)
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.setURLSchemeHandler(Assets(contents.appendingPathComponent("Resources/Web")), forURLScheme: "qbitwallet")
        config.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "wallet")
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        window = NSWindow(contentRect: NSRect(x:0,y:0,width:940,height:740),
                          styleMask:[.titled,.closable,.miniaturizable,.resizable], backing:.buffered, defer:false)
        window.minSize = NSSize(width:560,height:490); window.isReleasedWhenClosed = false
        window.title = "Qbitcoin Wallet"; window.contentView = web; window.center()
        let bar = NSMenu(), appItem = NSMenuItem(), editItem = NSMenuItem(), helpItem = NSMenuItem()
        bar.addItem(appItem); bar.addItem(editItem); bar.addItem(helpItem)
        let appMenu = NSMenu(), edit = NSMenu(title:"Edit"), help = NSMenu(title:"Help")
        appMenu.addItem(withTitle:"Quit Qbitcoin Wallet", action:#selector(NSApplication.terminate(_:)), keyEquivalent:"q")
        for (text, selector, key) in [("Undo","undo:","z"),("Cut","cut:","x"),("Copy","copy:","c"),("Paste","paste:","v"),("Select All","selectAll:","a")] {
            edit.addItem(withTitle:text, action:NSSelectorFromString(selector), keyEquivalent:key)
        }
        help.addItem(withTitle:"Qbitcoin Wallet Guide", action:#selector(openGuide), keyEquivalent:"?").target = self
        appItem.submenu = appMenu; editItem.submenu = edit; helpItem.submenu = help; NSApp.mainMenu = bar
        window.makeKeyAndOrderFront(nil); NSApp.activate()
        web.load(URLRequest(url:URL(string:"qbitwallet://app/index.html")!))
        #if WALLET_UI_TEST
        runWalletUITest(self)
        #endif
    }
    @objc func openGuide() {
        if let guide = Bundle.main.url(forResource:"Wallet Guide", withExtension:"md") {
            NSWorkspace.shared.open(guide)
        }
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil); return true
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        quitting = true
        worker?.close()
        return .terminateNow
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = navigationAction.request.url
        decisionHandler(url?.absoluteString == "qbitwallet://app/index.html" && navigationAction.targetFrame?.isMainFrame == true ? .allow : .cancel)
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard !quitting, message.frameInfo.isMainFrame, message.frameInfo.request.url?.host == "app",
              message.frameInfo.request.url?.scheme == "qbitwallet", let body = message.body as? Fields,
              let action = body["action"] as? String, var params = body["params"] as? Fields else {
            replyHandler(nil,"Unavailable wallet action."); return
        }
        params.removeValue(forKey:"path")
        switch action {
        case "qr", "copy":
            guard let addr = params["address"] as? String,
                  addr.range(of:"^(qbc|aden)1z[023456789acdefghjklmnpqrstuvwxyz]{58}$", options:.regularExpression) != nil else {
                replyHandler(nil,"Invalid receiving address."); return
            }
            if action == "copy" {
                NSPasteboard.general.clearContents()
                replyHandler(NSPasteboard.general.setString(addr, forType:.string), nil)
            } else {
                do { replyHandler("data:image/png;base64," + (try QR.png(addr)).base64EncodedString(), nil) }
                catch { replyHandler(nil,error.localizedDescription) }
            }
        case "explorer":
            guard let net = params["network"] as? String, ["main","aden"].contains(net), let txid = params["txid"] as? String,
                  txid.count == 64, txid.allSatisfy({ "0123456789abcdef".contains($0) }) else { replyHandler(nil,"Invalid transaction."); return }
            let base = "https://explorer.postquantumbtc.org/" + (net == "aden" ? "aden/" : "")
            replyHandler(NSWorkspace.shared.open(URL(string:base + "tx/" + txid)!), nil)
        case "privateKey" where params["keyText"] != nil:
            worker.call(action, params, complete:replyHandler)
        case "privateKey", "restore", "backup":
            let panel: NSSavePanel
            if action == "backup" {
                panel = NSSavePanel()
                let fixed = ["words", "key", "reserve"].contains(params["kind"] as? String ?? "")
                panel.nameFieldStringValue = "Qbitcoin-wallet-backup." + (fixed ? "pem" : "dat")
                panel.title = "Back up wallet"
            } else {
                let open = NSOpenPanel(); open.canChooseDirectories = false; open.allowsMultipleSelection = false
                open.title = action == "privateKey" ? "Choose a private key" : "Choose a wallet backup"
                panel = open
            }
            panel.beginSheetModal(for:window) { result in
                guard result == .OK, let url = panel.url else { replyHandler(false,nil); return }
                params["path"] = url.path
                self.worker.call(action, params, complete:replyHandler)
            }
        case "state","network","select","rename","fixed","swap","prepare","confirm","cancel":
            worker.call(action, params, complete:replyHandler)
        default:
            replyHandler(nil,"Unknown wallet action.")
        }
    }
}

@main enum WalletApplication {
    static func main() {
        signal(SIGPIPE, SIG_IGN)
        let app = NSApplication.shared, delegate = App()
        app.setActivationPolicy(.regular); app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}
