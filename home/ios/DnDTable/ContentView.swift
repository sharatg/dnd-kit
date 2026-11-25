import SwiftUI

/// Where the game lives on the home network. Change it here if the PC's address changes.
let defaultServer = "192.168.0.50:5080"

struct ContentView: View {
    @AppStorage("serverAddress") private var server = ""
    @State private var editing = false
    @State private var failed = false
    @State private var reloadToken = 0

    var body: some View {
        ZStack {
            Color(red: 0.07, green: 0.055, blue: 0.043).ignoresSafeArea()
            if server.isEmpty || editing {
                ServerSetupView(initial: server.isEmpty ? defaultServer : server) { address in
                    server = address
                    editing = false
                    failed = false
                    reloadToken += 1
                }
            } else if let url = gameURL(server) {
                TableWebView(url: url, reloadToken: reloadToken,
                             onFailure: { failed = true },
                             onSuccess: { failed = false })
                    .ignoresSafeArea()
                if failed {
                    OfflineView(server: server,
                                retry: { failed = false; reloadToken += 1 },
                                change: { editing = true })
                }
            } else {
                ServerSetupView(initial: defaultServer) { address in server = address; reloadToken += 1 }
            }
        }
        // Keep the screen on during the game.
        .onAppear { UIApplication.shared.isIdleTimerDisabled = true }
    }
}

func gameURL(_ address: String) -> URL? {
    var a = address.trimmingCharacters(in: .whitespacesAndNewlines)
    if a.isEmpty { return nil }
    if !a.lowercased().hasPrefix("http://") && !a.lowercased().hasPrefix("https://") { a = "http://" + a }
    return URL(string: a)
}

private let gold = Color(red: 0.886, green: 0.725, blue: 0.333)
private let ink = Color(red: 0.95, green: 0.91, blue: 0.85)

struct ServerSetupView: View {
    let initial: String
    let done: (String) -> Void
    @State private var address = ""

    var body: some View {
        VStack(spacing: 22) {
            Text("Join the table")
                .font(.system(size: 34, weight: .bold, design: .serif))
                .foregroundColor(gold)
            Text("The game's address on the home Wi-Fi. You'll only need to set this once.")
                .font(.title3)
                .foregroundColor(ink.opacity(0.75))
                .multilineTextAlignment(.center)
            TextField("192.168.0.50:5080", text: $address)
                .font(.system(size: 26, weight: .semibold, design: .monospaced))
                .multilineTextAlignment(.center)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .padding(16)
                .background(RoundedRectangle(cornerRadius: 14).stroke(gold.opacity(0.6), lineWidth: 2))
                .foregroundColor(ink)
                .frame(maxWidth: 460)
            Button {
                let a = address.trimmingCharacters(in: .whitespacesAndNewlines)
                done(a.isEmpty ? defaultServer : a)
            } label: {
                Text("Connect")
                    .font(.title2.weight(.bold))
                    .frame(maxWidth: 460, minHeight: 64)
                    .background(gold)
                    .foregroundColor(Color(red: 0.1, green: 0.075, blue: 0.05))
                    .clipShape(RoundedRectangle(cornerRadius: 16))
            }
        }
        .padding(40)
        .onAppear { address = initial }
    }
}

struct OfflineView: View {
    let server: String
    let retry: () -> Void
    let change: () -> Void

    var body: some View {
        ZStack {
            Color(red: 0.07, green: 0.055, blue: 0.043).ignoresSafeArea()
            VStack(spacing: 20) {
                Text("Can't reach the game")
                    .font(.system(size: 32, weight: .bold, design: .serif))
                    .foregroundColor(gold)
                Text("Looking for it at \(server). Is the game running, and is this iPad on the home Wi-Fi?")
                    .font(.title3)
                    .foregroundColor(ink.opacity(0.8))
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 520)
                Button(action: retry) {
                    Text("Try again")
                        .font(.title2.weight(.bold))
                        .frame(maxWidth: 420, minHeight: 64)
                        .background(gold)
                        .foregroundColor(Color(red: 0.1, green: 0.075, blue: 0.05))
                        .clipShape(RoundedRectangle(cornerRadius: 16))
                }
                Button("Change address", action: change)
                    .font(.title3)
                    .foregroundColor(ink.opacity(0.7))
            }
            .padding(40)
        }
    }
}
