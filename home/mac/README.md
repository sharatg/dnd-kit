# Playing from a MacBook

Everything runs on the Mac: the console, the TV page, the iPad pages and the DM. Claude is the DM
(your Claude sign-in). OpenAI reads the story (`gpt-realtime-2`) and hears the players
(`gpt-realtime-whisper`). No GPU, but it does need the internet.

1. Install Claude Code and sign in (`claude`), and Python 3.10+ (`brew install python`).
2. Unzip this folder anywhere, then in Terminal: `cd dnd-kit && bash mac/mac-setup.sh`
3. Double-click `mac/Start Table.command`. If macOS blocks it, right-click it and choose Open.
   If macOS asks whether Python may accept incoming connections, choose Allow (that lets the TV and iPads in).
4. The console opens. Save your OpenAI key under Pictures (first time only). Set up a game and press Start.
5. The TV page can be a second window on the Mac (`http://localhost:5080`). Click it once for sound.

Bring your games over: on the garage PC run `bash mac/games.sh pack`, copy the file to the Mac,
and there run `bash mac/games.sh unpack ~/Downloads/dnd-games.tgz`. Do the same in reverse to go home.

Talk button: on the Mac itself it works at `http://localhost:5080`. On an iPad it uses OpenAI only at
`https://<mac-address>:5001` with the certificate trusted. At the plain address use the keyboard's
microphone, or the iPad app, which listens by itself.

Use a network you trust. Anyone on the same Wi-Fi can open the console page. On public Wi-Fi, use a
phone hotspot instead.
