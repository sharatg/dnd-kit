import SwiftUI

/// The table's iPad app: the game's player page, full screen, with real hold-to-talk.
@main
struct DnDTableApp: App {
    var body: some Scene {
        WindowGroup {
            ContentView()
                .statusBarHidden(true)
                .persistentSystemOverlays(.hidden)
                .preferredColorScheme(.dark)
        }
    }
}
