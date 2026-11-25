# Table: the iPad app

A small native iPad app for the game's player screen. It opens the game full screen and
remembers its seat. It keeps the iPad awake during play, and you can pull down to refresh.
Its main job is **real hold-to-talk**: the app uses iPadOS speech recognition, which works
on the plain `http://192.168.0.50:5080` address. Safari only allows the microphone on https.

It shows the same pages as Safari, so changes to the game's pages need no app update.
Rebuild only if you change these Swift files.

## Build and install (on the Mac)

Copy this `ios` folder to the Mac (AirDrop, a USB stick, or a shared folder).

**Easiest: with XcodeGen**
```bash
brew install xcodegen        # once
cd path/to/ios
xcodegen                     # makes DnDTable.xcodeproj
open DnDTable.xcodeproj
```

**Without XcodeGen:** in Xcode, create File › New › Project › iOS App. Name it `DnDTable`,
choose SwiftUI and Swift, and set the minimum iOS to 16. Delete the generated `ContentView.swift`
and the `…App.swift` file. Drag in the four `.swift` files from `DnDTable/`. Then under
**Info** add the keys listed in `project.yml` (microphone, speech recognition, local network,
and App Transport Security › Allows Local Networking plus Allow Arbitrary Loads in Web Content).

**Then, either way:**
1. Select the **DnDTable** target, open **Signing & Capabilities**, tick *Automatically manage
   signing*, and pick your **Team** (your Apple ID works). Change the bundle identifier
   `com.example.dndtable` to something unique, for example with your name instead of `example`.
2. Plug in the iPad, pick it as the run destination at the top, and press **Run** (⌘R).
3. The first time, the iPad will say the developer isn't trusted. On the iPad, go to
   **Settings › General › VPN & Device Management**, tap your Apple ID, and choose **Trust**.
   Recent iPads may also ask you to turn on **Developer Mode** (Settings › Privacy & Security)
   and restart.
4. Open **Table**. It asks for the game's address (`192.168.0.50:5080` is filled in), and it
   asks for the microphone and speech permissions the first time someone holds the talk button.

With a free Apple ID the app expires after **7 days**. Plug the iPad in and press Run again to
renew it. A paid developer account makes it last a year.

## Using it

- Join as usual: type the code and pick your hero. The app remembers the seat.
- **Hold to talk** works directly. Let go and the words appear in the move box.
- Pull down from the top of the story to refresh.
- If the game isn't running, it shows **Try again** and **Change address** instead of a blank page.
