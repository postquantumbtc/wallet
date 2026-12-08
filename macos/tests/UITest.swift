// Only compiled into a disposable test copy of the app by ui.py.
import AppKit
import CoreImage
import WebKit

@MainActor func runWalletUITest(_ app: App) {
    Task { @MainActor in
        let env = ProcessInfo.processInfo.environment
        let marker = URL(fileURLWithPath:env["QBIT_TEST_RESULT"]!)
        func js(_ code: String) async throws -> Any? { try await app.web.evaluateJavaScript(code) }
        func wait(_ predicate: String, _ label: String, seconds: Int = 45) async throws {
            for _ in 0..<(seconds * 5) {
                if let ok = try? await js(predicate) as? Bool, ok { return }
                try await Task.sleep(nanoseconds:200_000_000)
            }
            let error = try? await js("document.querySelector('[role=alert]')?.textContent || document.querySelector('h1')?.textContent || 'No page'")
            throw HostError("Timed out waiting for \(label). \(error as? String ?? "")")
        }
        func click(_ title: String) async throws {
            let text = String(data:try JSONEncoder().encode(title), encoding:.utf8)!
            let find = "Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()===" + text + " && !b.disabled)"
            try await wait("Boolean(" + find + ")", title)
            _ = try await js(find + ".click()")
        }
        func checkManage(_ name: String) async throws {
            try await click("Manage")
            let expectedName = String(data:try JSONEncoder().encode(name), encoding:.utf8)!
            try await wait("document.querySelector('.sheet input')?.value===" + expectedName, "selected wallet name")
            try await wait("Array.from(document.querySelectorAll('.sheet button'), b=>b.textContent.trim()).join('|')==='← Overview|Rename wallet|Back up wallet…'", "selected wallet actions")
        }
        func restoreVector(_ expectedAddress: String) async throws {
            try await click("Restore wallet")
            _ = try await js("""
                var form=document.querySelector('form');
                field(form.querySelector('input[maxlength]'),'Recovery fixture');
                field(form.querySelector('textarea'),Array(23).fill('abandon').concat('art').join(' '));
                form.querySelectorAll('input[type=password]').forEach(n=>field(n,'local fixture')); true
                """)
            try await click("Restore wallet")
            try await click("Receive")
            // Frozen outputs of the web wallet's zero-entropy BIP39 test vector.
            try await wait("document.querySelector('.address')?.textContent==='" + expectedAddress + "'", "web and Mac recovery address")
        }
        func restorePrivateKey(_ expectedAddress: String) async throws {
            try await click("Restore wallet")
            _ = try await js("document.querySelector('input[name=backup-type][value=key]').click()")
            _ = try await js("document.querySelector('input[name=key-source][value=file]').click()")
            try await wait("Array.from(document.querySelectorAll('form button')).some(b=>b.textContent==='Choose key file…')", "private key file option")
            _ = try await js("document.querySelector('input[name=key-source][value=text]').click()")
            try await wait("Boolean(document.querySelector('textarea.private-key'))", "private key text input")
            _ = try await js("""
                field(document.querySelector('input[maxlength]'),'Private key fixture');
                field(document.querySelector('textarea.private-key'),'invalid');
                Array.from(document.querySelectorAll('form input[type=password]')).slice(1).forEach(n=>field(n,'new local password')); true
                """)
            try await click("Restore wallet")
            try await wait("document.querySelector('[role=alert]')?.textContent.includes('hexadecimal')", "invalid key feedback")
            _ = try await js("field(document.querySelector('textarea.private-key'),'000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f'); true")
            try await click("Restore wallet")
            try await click("Receive")
            try await wait("document.querySelector('.address')?.textContent==='" + expectedAddress + "'", "private key receiving address")
        }
        do {
            try await wait("document.querySelector('#network')?.disabled === false", "wallet service")
            _ = try await js("""
                window.field=(node,value)=>{
                  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(node),'value').set.call(node,value);
                  node.dispatchEvent(new Event(node.tagName==='SELECT'?'change':'input',{bubbles:true}));
                }; true
                """)
            if env["QBIT_TEST_STEP"] == "reopen" {
                try await wait("document.querySelector('#profile')?.selectedOptions[0]?.textContent==='Restart test'", "saved profile")
                try await checkManage("Restart test")
                try await click("← Overview")
                try await click("Send")
                _ = try await js("document.querySelector('form input[type=checkbox]').click()")
                try await wait("document.querySelector('form input[readonly]')?.value.startsWith('qbc1z')", "saved Mainnet swap recipient")
                try await click("Remove saved swap address")
                try await wait("!document.querySelector('form input[type=checkbox]')", "removed swap address")
            } else {
                try await wait("Array.from(document.querySelectorAll('.welcome button'), b=>b.textContent.trim()).join('|')==='Create wallet|Restore wallet'", "welcome actions")
                try await click("Create wallet")
                _ = try await js("""
                    let fields=document.querySelectorAll('form input');
                    field(fields[0],'Test wallet');field(fields[1],'local fixture');field(fields[2],'local fixture'); true
                    """)
                try await click("Create recovery words")
                try await wait("document.querySelectorAll('ol.words li').length===24", "24 recovery words")
                _ = try await js("window.words=Array.from(document.querySelectorAll('ol.words li'),n=>n.lastChild.textContent); true")
                try await click("I’ve saved my words")
                _ = try await js("""
                    document.querySelectorAll('.recovery-check fieldset').forEach(set=>{
                      let n=Number(set.querySelector('legend').textContent.split(' ')[1]);
                      Array.from(set.querySelectorAll('label')).find(l=>l.textContent===words[n-1]).querySelector('input').click();
                    }); true
                    """)
                try await click("Verify words")
                try await click("Receive")
                try await wait("Boolean(document.querySelector('img.qr')?.src?.startsWith('data:image/png;'))", "receiving QR")
                let address = try await js("document.querySelector('.address').textContent") as! String
                let source = try await js("document.querySelector('img.qr').src.split(',')[1]") as! String
                let ci = CIImage(data:Data(base64Encoded:source)!)!
                let detector = CIDetector(ofType:CIDetectorTypeQRCode, context:CIContext(), options:[CIDetectorAccuracy:CIDetectorAccuracyHigh])!
                guard (detector.features(in:ci).first as? CIQRCodeFeature)?.messageString == address else { throw HostError("QR payload mismatch.") }
                try await click("← Overview")
                try await wait("Array.from(document.querySelectorAll('.wallet-toolbar button'), b=>b.textContent.trim()).join('|')==='Create wallet|Restore wallet|Manage'", "wallet toolbar actions")
                try await checkManage("Test wallet")
                _ = try await js("field(document.querySelector('input'),'Restart test'); true")
                try await click("Rename wallet")
                try await wait("document.querySelector('#profile')?.selectedOptions[0]?.textContent==='Restart test'", "rename")
                try await click("← Overview")
                try await wait("document.querySelector('.connection i')?.dataset.status==='Ready'", "Mainnet peer and synchronization", seconds:100)
                try await click("Send")
                _ = try await js("field(document.querySelector('form input[spellcheck=false]'),'" + address + "'); true")
                try await click("Save as swap address")
                try await wait("document.querySelector('form input[readonly]')?.value==='" + address + "'", "saved swap address on Send")
                try await wait("document.querySelector('form button.solid')?.disabled===true", "payment disabled with zero balance")
                try await click("← Overview")
                if let path = env["QBIT_TEST_SCREENSHOT"] {
                    let shot = try await app.web.takeSnapshot(configuration:nil)
                    if let tiff = shot.tiffRepresentation, let bitmap = NSBitmapImageRep(data:tiff),
                       let png = bitmap.representation(using:.png, properties:[:]) { try png.write(to:URL(fileURLWithPath:path)) }
                }
                app.window.close()
                _ = app.applicationShouldHandleReopen(NSApp, hasVisibleWindows:false)
                _ = try await js("field(document.querySelector('#network'),'aden'); true")
                try await restoreVector("aden1zr49yv9c8l3g20myn48qzg4rh329cyvsu53swag69u7al4lec5w4q9hpn7r")
                try await wait("document.querySelector('.connection i')?.dataset.status==='Ready'", "Aden peer and synchronization", seconds:120)
                try await click("← Overview")
                try await click("Send")
                try await wait("document.querySelector('h1')?.textContent==='Send QBIT' && !document.querySelector('form input[type=checkbox]')", "separate Aden swap address")
                try await restorePrivateKey("aden1zj8wr38865q28pdlkdmhytf9wjqndz4yp0365ml3z9x9nlgjpllxs30r2r9")
                _ = try await js("field(document.querySelector('#network'),'main'); true")
                try await wait("document.querySelector('#profile')?.selectedOptions[0]?.textContent==='Restart test'", "Mainnet wallet")
                try await restoreVector("qbc1zr49yv9c8l3g20myn48qzg4rh329cyvsu53swag69u7al4lec5w4qaxctaw")
                try await restorePrivateKey("qbc1zj8wr38865q28pdlkdmhytf9wjqndz4yp0365ml3z9x9nlgjpllxsf76jqg")
                _ = try await js("""
                    const profiles=document.querySelector('#profile');
                    field(profiles,Array.from(profiles.options).find(o=>o.textContent==='Restart test').value); true
                    """)
                try await wait("document.querySelector('#profile')?.selectedOptions[0]?.textContent==='Restart test'", "switch between two Mainnet wallets")
                try await checkManage("Restart test")
            }
            try "PASS".write(to:marker, atomically:true, encoding:.utf8)
        } catch {
            try? ("FAIL " + error.localizedDescription).write(to:marker, atomically:true, encoding:.utf8)
        }
        NSApp.terminate(nil)
    }
}
