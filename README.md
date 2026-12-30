<p align="center"><img src="assets/logo/logo-512.png" width="160" alt="MTG Card Scanner logo"></p>

# MTG Card Scanner

Scan Magic: The Gathering cards with a webcam. An AI vision model **running on your own PC** reads each card, Scryfall supplies the image, rules text and prices, and the cards go into a local collection you can search, sort and export.

**Privacy:** by default, card photos never leave your computer. The only thing sent over the internet is the card's name, set and number when the app looks it up on Scryfall.

## How it works

1. **Find the card.** OpenCV looks in each webcam frame for a card-shaped rectangle (63×88 mm), draws a green outline round it, and straightens it.
2. **Clean up the picture.** The last few frames are lined up and averaged (this removes webcam noise), then colour cast, contrast and sharpness are corrected.
3. **Recognise it by its picture.** The camera's picture is compared with a picture index of every Magic card (see *Picture matching* below), live, several times a second. If one card clearly matches, that's the answer: no text needs to be readable.
4. **Otherwise, read it.** The vision model running locally in Ollama reads the name, set and number. The picture then confirms the answer and picks the right printing, or overrules a misread when it clearly shows a different card. Tesseract OCR (title only) and Claude's cloud API are optional alternatives.
5. **Add it.** Press Enter, or turn on *Auto-add confident matches* to scan a stack without touching the keyboard.

## Install on Windows (easiest)

Download **[`MTG Card Scanner Setup.exe`](downloads/MTG%20Card%20Scanner%20Setup.exe)** from the `downloads` folder (on GitHub, open it and click the download button), double-click it and click through. No administrator rights are needed, and it takes a few minutes with an internet connection. Setup is small: it fetches everything itself.

No GitHub account or key is needed.

1. Setup **downloads the ready-made program** (`MTG Card Scanner.exe`, about 100 MB) from the newest release on GitHub into `%LOCALAPPDATA%\Programs\MTG Card Scanner`, using Windows' own `curl.exe`. It checks the program's SHA-256 fingerprint with Windows' own `certutil.exe` before installing it. No Python is needed, and Setup runs no scripts.
2. If MTG Card Scanner is open, Setup closes it before replacing it.
3. It adds **MTG Card Scanner** to the Desktop and the Start menu, and an uninstaller to Windows' *Installed apps*. Leave **Start MTG Card Scanner** ticked on the last page to open it straight away.
4. The first time the app starts, it **removes other copies** of itself, so you end up with one (see *One copy of the app* below).

Windows may say "Windows protected your PC", because Setup isn't code-signed yet (free signing through the SignPath Foundation has been prepared, see [CODE_SIGNING.md](CODE_SIGNING.md)). Click **More info → Run anyway**. If something goes wrong, Setup says why in its window. Running Setup again repairs the install and brings the app up to date. Your collection lives in `.mtg_scanner` in your user folder, so installing again or uninstalling never deletes it.

Updates then come through the app's **⟳** button (see *Updating the app from GitHub*). Nothing is rebuilt on your PC, so no extra tools are needed.

**One copy of the app.** The first time a newly installed or updated app starts, it removes other copies of the app on this PC, found by what they are rather than by their names:
- **shortcuts** on the Desktop (OneDrive's Desktop too) and in the Start menu that start another copy of the app, a copy that no longer exists, or repeat another shortcut in the same place. One shortcut to the installed app stays in each place;
- **other installs** of the app, for example from installing again into a different folder or an old install that ran from the code, along with their entries in *Installed apps*. A running copy is closed first.

A folder is only removed when it's clearly an install of this app: it holds the app and is named *MTG Card Scanner…* or has the app's uninstaller in it. **Never touched:** your collection (`.mtg_scanner`), a program file lying loose in a folder like Downloads (only its shortcuts go), a program you built yourself in a `dist` folder, and anything else. The app says in the status bar what it removed. It does this itself, in Python, without running any scripts.

**Installed with an older Setup?** Some older versions ran the app from its code with Python. That keeps updating and working; to switch to the ready-made program, download the new Setup and run it once. It removes the old code and Python environment (your collection is kept).

**Antivirus programs.** Programs packed with PyInstaller are sometimes flagged by mistake, because PyInstaller's ready-made starter program is shared by many programs, some of them malware. So the program is built with a starter program compiled from source on GitHub, carries proper file details (name, version, licence), and isn't compressed with UPX. Setup only uses Windows' own tools and runs no hidden scripts. If your antivirus still complains, report the file as a false positive to its maker (for Microsoft Defender: the *Submit a file* page on microsoft.com).

Every release on GitHub also carries the newest `MTG-Card-Scanner-Setup.exe`. To make Setup.exe yourself, run `installer/build_installer.sh` on Linux or macOS with NSIS installed (`apt install nsis` / `brew install makensis`).

## Setup by hand (Windows, macOS or Linux)

You need Python 3.12 or newer from python.org. On Windows, tick "Add to PATH" during install.

```bash
cd mtg-scanner
python -m venv .venv
```

Windows:
```bash
.venv\Scripts\activate
```
macOS / Linux:
```bash
source .venv/bin/activate
```

```bash
pip install -r requirements.txt -c constraints.txt
```

### Local AI (Ollama)

**Easiest:** start the app and press **⬇ Set up local AI** (top right). The app also offers this the first time it starts without the AI. Pick a model and press **Start setup**:
- **Windows:** it downloads Ollama's official installer from ollama.com and checks it carries a valid Ollama digital signature. It won't run it otherwise. Then it opens the installer for you to click through. After that it starts Ollama and downloads the model, with a progress bar.
- **Mac / Linux:** it opens the Ollama download page. Once you have installed Ollama, the app notices and downloads the model by itself.
- If Ollama is already installed, it starts it and only downloads the model.
- Closing the window stops the download. Next time it continues where it stopped.

**Starting and stopping:** you don't need to start Ollama yourself. If it's installed but not running, the scanner starts it when it opens (the header shows "Starting local AI…" for a few seconds). When you close the scanner it shuts Ollama down completely, so nothing AI-related keeps running or using memory. If you also use Ollama for other things, turn off **"Shut down the local AI (Ollama) when I close the scanner"** in Settings (⚙). Ollama then keeps running, but the scanner still unloads its model so the memory is freed.

On Windows, Ollama normally also starts by itself when you log in. If you only want it running while the scanner is open, turn that off in **Task Manager → Startup apps → Ollama → Disable**.

**By hand**, if you prefer:

1. Install Ollama from https://ollama.com (Windows, Mac and Linux). It runs in the background.
2. Download the vision model (about 6 GB, one time only). It needs Ollama 0.12.7 or newer:
   ```bash
   ollama pull qwen3-vl:8b-instruct
   ```

How fast it is depends on your PC:
- **With a graphics card** (NVIDIA with 8 GB+ memory, or an Apple Silicon Mac): about 1–3 seconds per card.
- **CPU only:** about 10–40 seconds per card. Use the smaller model: pick **Faster · lighter PCs** in the setup window, or run `ollama pull qwen3-vl:4b-instruct`.

**The AI model:** the scanner uses **Qwen3-VL**, a free, open model (Apache 2.0 licence) from Alibaba's Qwen team that is especially good at reading text in pictures: card names, set codes, collector numbers and foreign-language cards. It runs entirely on your PC through Ollama.

**Upgrading from the older model:** if you set up the local AI before, the header shows **Get the newer AI**. Press it to download Qwen3-VL. If your Ollama is too old for it, the setup updates Ollama first (Windows) or opens the download page (Mac/Linux). Afterwards it offers to delete the old model (qwen2.5vl) to free its disk space.

Other vision models also work, for example `qwen2.5vl`, `gemma3`, `llama3.2-vision` or `minicpm-v`. The app uses the first one it finds installed, or the one you name with `--model`.

### Optional: offline OCR

Install Tesseract (Windows build: https://github.com/UB-Mannheim/tesseract/wiki), then run:
```bash
pip install pytesseract
```

## Run

```bash
python -m mtg_scanner
```

Options:
- `--camera 1`: start with a particular webcam (you can normally just pick it in the app).
- `--reader local`: the default. Uses the vision model on this PC through Ollama. If Ollama isn't available, the app falls back to OCR. It never falls back to the cloud.
- `--reader ocr`: Tesseract OCR only. Lightest option, but it reads only the card name.
- `--reader claude`: sends photos to Anthropic's API. Often more accurate on hard-to-read cards, but needs `pip install anthropic` and an account (`ant auth login` or `ANTHROPIC_API_KEY`). If you also use Claude Code and it warns that its `/login` is expiring, run `/login` first, or Claude Code may switch to this Console sign-in without asking and bill your conversations to it.
- `--model NAME`: which model to use, e.g. `qwen3-vl:4b-instruct`.
- `--ollama-url URL`: Ollama on another computer on your network, e.g. `http://192.168.1.20:11434`.
- `--data PATH`: where the database and image cache are stored. The default is `~/.mtg_scanner`.

The badge in the top right shows which reader is active. A green dot means photos stay on your PC; amber means they go to the cloud.

## Make a standalone program (.exe)

You can turn the scanner into a single program file that starts with a double-click, with no Python window.

**Windows:** install Python 3.12 from python.org (tick **"Add python.exe to PATH"**), then double-click **`build_windows.bat`**. It takes a few minutes. When it finishes, the program is at **`dist\MTG Card Scanner.exe`**. You can copy that file anywhere, for example to your desktop. It is about 100 MB because it carries Python, OpenCV and the rest inside it.

**macOS / Linux:** run `./build.sh`. The program ends up in `dist/`.

Notes:
- Windows may show "Windows protected your PC" the first time, because the program isn't code-signed. Click **More info → Run anyway**.
- Ollama is a separate program. Press **Set up local AI** in the app to install it.
- Options still work from a shortcut or a terminal, e.g. `"MTG Card Scanner.exe" --model qwen3-vl:4b-instruct`.
- Your collection is kept in your user folder (`.mtg_scanner`), not next to the .exe, so rebuilding or moving the program never touches your cards.

### Settings

Click **⚙** at the top (next to the tabs):

- **Button colour:** **White** (the default), **Purple**, **Blue**, **Green** or **Red**. It changes straight away and is remembered. Only the coloured parts change: the main buttons, switches and progress bars. Text, prices, and the green/red status colours stay as they are.
- **Scan sounds:** a short sound for each scan. Rising notes: added. One note: found. Falling notes: please check it. Low buzz: not recognised. On by default.
- **Use the AI when the picture can't tell:** on by default. Switch it off to recognise cards by picture matching only (it needs the picture index; see *Picture matching*). Cards the picture can't match are then reported as not recognised, so you can add them with *Add by name…*. The AI isn't loaded in the background while it's off.
- **Detect foils automatically:** on by default. Switch it off and the scan never turns *Foil* on by itself (neither the picture's sheen check nor the AI): you decide with the *Foil* switch. Printings that were only ever made in foil are still marked foil, from Scryfall's card data.
- **Update prices once a day:** on by default. When the app starts, it refreshes every card's price in the background once a day, which is what fills the price history graph.
- **Backups:** see *Your data is safe* below.
- **Colour cards whose price moved more than …:** *Off*, 10 %, 20 %, 30 %, 50 % or 100 % in a week (see *Collection*).
- **Keyboard shortcuts…:** every key the app knows: **Space** scan, **Enter** add, **Ctrl+Z** undo, **Ctrl+1/2/3** the tabs, **Ctrl+F** search, **Delete** remove, and more.
- **Show advanced settings:** off by default. Tick it to get controls for cheaper webcams, picture upscaling and zoom (see below). Untick it and everything goes back to how the app normally works; your choices are kept for next time.

#### Advanced settings (for cheaper webcams)

**Webcam** (not a phone camera): sliders for **Exposure**, **Brightness**, **Contrast**, **Colour**, **Gain**, **Sharpness**, **Focus** and **White balance**, with an **Auto** box for exposure, focus and white balance. Changes show in the camera picture straight away and are remembered for that webcam. Moving a slider switches its Auto off. Not every webcam has every control: a control your webcam ignores stays where it is, and a slider jumps to the value the webcam really took. **Reset webcam to automatic** puts the webcam back the way it was. On Windows, **Webcam's own settings…** opens the webcam maker's settings window, which shows its exact ranges. Exposure or focus set here also stops the automatic camera tuning for that webcam.

**Picture** (any camera, done by the app itself):
- **Zoom (1x to 4x):** for a webcam mounted too high or too far away, where the card is only a small part of the picture. Zoom picks out the part of the picture with the card, using only what the webcam really sees (no made-up detail), so the app can find the card's outline and read it from the webcam's own pixels. You can also **scroll on the camera picture** to zoom in towards the mouse, **drag** it to move around, and **double-click** it to go back to 1x. The zoom level shows in the corner of the camera picture. Zoom in only as far as the card still fits with a little table around it.
- **Upscale the card picture:** enlarges the card with a higher-quality method (Lanczos), so small letters stay crisper. Helps most on 640×480 and 720p webcams, where the card covers only a few hundred pixels.
- **Sharpen:** makes edges and letters crisper. About 40–80 suits most cheap webcams. In our tests, upscaling gave about 13% more matching points for picture matching, and upscaling plus sharpening about 25%, without making different cards look alike.
- **Brightness** and **Contrast:** for a picture that's too dark or washed out. They change the camera picture you see too.
- **Reset picture** turns them all off (and zooms back out).

Try the webcam's own **Exposure** first for glare or a dark picture: it changes what the camera captures, while the picture options can only work with what it captured.

### Updating the app from GitHub

The app can update itself from its GitHub repository, so you don't need to download a new zip and rebuild by hand.

It needs no GitHub account or key. (Older versions asked for a key while the repository was private; the app deletes a saved key once it has updated.)

Each time the app starts, it checks GitHub (turn this off by clicking **⟳** at the top, next to the tabs). When there's a new version:
- the **⟳** button turns into **Update**;
- click it to see what's new, then **Update now**. The program (from Setup, or one you built with `build_windows.bat`) downloads the new ready-made program from GitHub, about 100 MB, and checks its SHA-256 fingerprint; a download that doesn't match is thrown away. An app run from its code with Python downloads the new code instead, which takes seconds. You can keep scanning while it works;
- when the button shows **Restart to update**, click it, then **Restart now**. The new version takes the old one's place and starts.

Your collection and settings aren't touched by updates. If an update fails, your current version keeps working, and the details are in `update\update-log.txt` in the `.mtg_scanner` folder. Windows may show "Windows protected your PC" again after an update, because every new build is a new unsigned program.

**Where the program comes from:** GitHub builds it. Each change sent to GitHub is first tested automatically on Windows and Linux (see *Tests*). Only when every test passes does GitHub build the Windows program, start it once to check it works, and publish it as a release with its fingerprint. A change that fails its tests never reaches the ⟳ button. The last 5 releases are kept on the repository's *Releases* page.

## Tests

The `tests` folder checks the app automatically: the collection and binders, CSV import, prices, the updater (against a fake GitHub, including bad downloads), the AI setup, the camera watchdog, starting up with a damaged collection, Setup's install script, and the app's window itself (starting, scanning a card, binders, recovering from errors and a black camera). They never use the internet, a real webcam or your collection.

GitHub runs them on every change (the *Actions* tab shows the results). To run them yourself:

```
pip install -r requirements.txt pytest
python -m pytest
```

On Linux without a screen, run `xvfb-run -a python -m pytest`. Tests that need Windows, NSIS or a screen are skipped when there isn't one.

## Using it

The app has three tabs: **Scan**, **Collection** and **Decks**.

### Scan
| Action | How |
|---|---|
| Choose the camera | Pick it in the **Camera** menu under the picture. **↻** looks again, e.g. after plugging one in. The app remembers your choice, even if the cameras get plugged into different USB ports. |
| Scan | Hold a card steady. It scans by itself; press **Space** to scan right away. |
| Choose the binder | Pick it under **Adding to** on the right, or make a new one with **+ Binder**. |
| Add | **Enter** or *Add to collection*. The *Condition* and *Foil* settings apply. |
| Wrong printing | Under the card, **Set** buttons show its other printings, the ones with the same artwork first: one click switches. *Other printing* lists every printing on Scryfall; its **Language** menu picks a German, Japanese, etc. printing. The lists are kept on your PC for 3 days, so they show at once (and offline). |
| Already have it? | Under the card: *You have 3: Main 2, Trade 1 · 1 of this printing*, or *Not in your collection yet*. |
| Look back | **History** (next to *Scan list* and *Recently added*) lists the last 300 cards scanned, with the camera's photo of each and how it was found. Pick one to see the card again, add it or choose another printing. |
| Phone as camera | Pick **📱 Phone camera…** in the Camera menu and type the address your phone's camera app shows (see below). |
| Add without camera | *Add by name…* |
| Mistake | **Ctrl+Z** (⌘Z on a Mac) or **Undo** (under *Recently added*) takes back the last change to the collection: a card added, removed, moved, its quantity or condition, a binder made, renamed or deleted, a whole import. Up to 20 changes, one at a time, until the app is closed. Prices aren't changed back. |

The camera only scans while the Scan tab is open, so cards on the table won't get scanned while you're building decks.

**When a card can't be recognised**, the app says why, for example that the picture is too dark or blurry, or that the AI read "Lightnig Bolt" and Scryfall has no card called that, and what to try. It reads that card once and doesn't keep trying by itself, not even after the camera restarts or a foil's shine moves. Fix the light or the card's position and press **Space** (Scan now), use *Add by name…*, or lift it away and put down the next card.

#### Using your phone as the camera
A phone camera is usually much sharper than a webcam. It's free:

1. Install a free camera-streaming app on the phone: **IP Webcam** (Android) or **DroidCam** (Android and iPhone).
2. Put the phone on the same Wi-Fi as the computer and start the app's server. It shows an address such as `192.168.1.23:8080`.
3. In the scanner, pick **📱 Phone camera…** in the Camera menu and type that address. `http://` and `/video` are added for you (DroidCam's port is 4747).

The app remembers the phone and connects to it again next time. If the Wi-Fi drops, it reconnects on its own.

#### Languages and foils
- **Language:** cards printed in another language are recognised as that printing (e.g. the German *Blitzschlag*), and the preview says *· German*. The AI reads the language from the card. When a card is matched by picture only, the app checks whether the rules text matches the English card; if it doesn't, it asks the AI which language it is. Without the AI it adds a note instead, and you can pick the language under *Other printing*. Scryfall often has no prices for other languages, so the English printing's price is used.
- **Foil:** printings that were only ever made in foil (or never) are set right automatically, using Scryfall. For the rest, the AI looks for a foil, and the picture is checked for a rainbow sheen that the normal card doesn't have. The picture has the last word: if the AI says foil but the picture shows no sheen (coloured or uneven light can fool the AI), *Foil* stays off and the card's note says so. If the picture alone says "foil", the *Foil* switch turns on but the card is marked *please check*, so it's never added as a foil without you seeing it. The sheen check undoes the lamp's tint first and ignores what a lamp does: shiny spots where it reflects, and colours that are only paler or stronger than the card's own. A foil adds *other* colours. In our tests on real card pictures under a simulated webcam (tinted lamps, uneven light, up to three reflections), no normal card was taken for a foil, and about 4 in 5 foils with a clear sheen were noticed. A faint sheen can be missed: switch *Foil* on yourself for those.

#### Keep scanning mode (for piles of cards)
Pick **Mode: Keep scanning** on the right of the Scan tab. Now you just keep feeding cards under the camera, and each one goes into the **scan list** instead of straight into your collection:

1. **Swap cards.** Put a card down, wait for "→ scan list", then lift it away or simply slide the next card on top.
2. **Same card again?** For another copy of the same card, lift the first one away before putting the next down, or press **+** in the list afterwards. (Sliding an identical card on top looks like the same card still lying there, so it isn't counted twice.)
3. **Check the list.** Identical cards stack up (e.g. 4× Lightning Bolt). Cards the scanner wasn't sure about are marked **⚠** in amber; click any card to see it large and compare it with the real one.
4. **Fix mistakes:**
   - **−** / **+** change how many.
   - **Remove** (or the Delete key) drops a false scan.
   - **✦ Foil** marks or unmarks foils.
   - **Fix…** changes it to the right card by name.
   - **Other printing** (under the card) picks the right set.

   You can select several cards in the list at once.
5. **Add all** puts the whole list into the binder chosen under *Adding to*; the button shows how many cards and what they're worth. If some cards are still marked ⚠, it asks first.

The scan list is saved as you go, so closing the app (or a crash) doesn't lose it: it's still there next time. **Clear** empties it without adding anything. The *Foil* and *Condition* settings stay on for every card you scan until you change them. Your mode choice is remembered.

### Collection
- **Binders:** split the collection into binders (Main, Trade, Rares…). Pick the binder to look at from the **Binder** drop-down at the top; it shows how many cards each one holds, and *All binders* shows everything. Use **+ New binder** (also at the bottom of the drop-down), **Rename** and **Delete** to manage them; deleting a binder moves its cards back to Main.
- **Table:** search and sort the cards. **IN DECKS** shows how many copies of that card your built decks are using.
- **Moving cards between binders**, three ways:
  - **Drag:** select cards and drag them onto the **Binder** drop-down at the top. It lights up; let go and pick the binder to move every copy there.
  - **Right-click** a card (or a selection): *Move to binder ▸* lists your binders, plus *New binder…* to make one and move the cards into it in one go. *Move some copies…* moves only part of a stack.
  - **Move to binder…** button below the table: for one card it asks how many copies; for several it moves them all.
- **Selecting several cards:** Ctrl-click (⌘-click on a Mac) to pick cards one by one, Shift-click to pick a range. Condition and *Remove* also work on the whole selection.
- **Editing:** select a card to see it, set its condition, or *Remove* it.
- **How many you own:** **−** / **+** change every selected card by one copy. **Quantity…** (also in the right-click menu) lets you *add* or *remove* any number of copies, or *set* the exact number you own. It works on one card or a whole selection. If a card would drop to 0, it asks before removing it.
- **Import CSV:** brings in a collection from another app. It reads exports from ManaBox, Moxfield, Deckbox, Dragon Shield, TCGplayer, Archidekt and Delver Lens, this app's own export, and most hand-made spreadsheets with a *Name* column (commas, semicolons or tabs). It shows what it found first: how many cards, the binders in the file and any wish-list rows it left out. Then choose *Binders from the file* (they're created if needed) or one of your binders. Cards are matched on Scryfall by Scryfall ID, then set + number, then name, so the exact printing, language, foil and condition come across. Anything Scryfall couldn't find is listed at the end.
- **Price history graph:** the bottom-right corner shows how the value of the binder you're looking at has moved, with the change over the period (▲ up / ▼ down). It counts the cards you have now, so adding cards doesn't move the line; only price changes do. Select a card and the graph shows that card's price instead (its foil price for a foil); **✕** goes back to the binder. Pick **1M**, **3M**, **1Y** or **All**, and move the mouse over the line to read any day's value. Prices are saved once a day, so the line grows from the day you install this version. History is kept for three years.
- **Prices:** *Update prices* refreshes every price from Scryfall. The **7 days** column shows how much each card's price moved since about a week ago (click its heading to sort the biggest risers or fallers to the top), and the status line says how many rose or fell. In ⚙ Settings, *Colour cards whose price moved more than …* colours those rows green or red.
- **Export CSV:** saves the current binder (or every binder, on *All binders*) in the CSV layout of the app you'll import it into: **ManaBox, Moxfield, Archidekt, Deckbox, TCGplayer, Dragon Shield, MTGGoldfish or TopDecked**. Each follows that app's own rules: its column names, its condition words (*Near Mint* / *NM* / *M*…), language names, foil words, and for Deckbox its set names. If you imported a collection from one of them, that's the format offered first; the app remembers what you picked last. Formats with a Scryfall ID column carry it, so the exact printing comes across. ManaBox's *Purchase price* column holds today's price from the market you chose (left empty for Cardhoarder tix). (The layouts were checked against real exports collected by the open-source [MtgCsvHelper](https://github.com/StepKie/MtgCsvHelper) project, Apache-2.0, whose Deckbox set names the app uses.)

### Decks
- **+ New deck:** give it a name and format. Commander decks aim for 100 cards, other formats for 60.
- **Add cards** (right-hand panel):
  - *My collection* lists the cards you own. **FREE** is how many copies aren't already used by another built deck.
  - *All cards* searches every card on Scryfall, including ones you don't own yet.
  - Double-click a card, or use **+ Main** / **+ Side**.
- **Import list:** paste a decklist from Moxfield, Archidekt, MTGO or Arena, and the app shows straight away what you already have.
- **Import from a Moxfield link:** in *Import list*, paste the deck's Moxfield link and press **Open in Moxfield**. The deck opens in your browser. There, open **Export** (in the ⋯ *More* menu) and click **Copy for MTGA** or **Copy plain text**. The app notices the copied list and imports it by itself, commander and sideboard included. (Moxfield doesn't let apps download decks directly, so the app uses your copy instead.)
- **Status column:**
  - **✓ Have**: you own enough free copies.
  - **⇄ In other deck**: you own it, but a built deck is using it.
  - **◐ Some**: you own fewer copies than the deck needs.
  - **✗ Missing**: you don't own it.
  - **Basic land**: never counted as missing.
- **Built** switch: when it's on, the deck **reserves** its cards, so they stop counting as free for other decks. Turn it off for deck ideas you haven't put together yet.
- **Missing cards:** a shopping list with the total cost, which you can copy or save. **Cardmarket wants** copies it in Cardmarket's layout and opens your *Wants* lists there: make or open a list, press *Add decklist* and paste. **TCGplayer** copies it and opens TCGplayer's *Mass Entry* page: paste it there.
- **Export:** saves the decklist as text.

Decks match cards **by name**: any printing you own counts.

### Tags (what cards do)
Every card is tagged automatically using **Scryfall's tags**, so you can find cards by what they do, not just their name:

- **Roles** from Scryfall's community "oracle tags": Ramp, Mana rock, Mana dork, Removal, Board wipe, Counterspell, Card draw, Card advantage, Tutor, Recursion, Reanimate, Lifegain, Burn, Discard, Mill, Self-mill, Sac outlet, Protection, Graveyard hate, Evasion, Anthem, Flicker, Copy, Combat trick, Extra turn, Landfall, Lands matter and Tax.
- **Makes tokens** is worked out from the card's rules text (Scryfall has no single tag for it).
- **Keywords** such as Flying, Trample, Deathtouch, Delve or Proliferate come from Scryfall's card data.

Tags appear as small chips (keywords in grey) under the card preview. In **Collection**, the **Tag** menu filters the list (with a count per tag), and the search box also matches tags and keywords. In **Decks**, the **Roles** row shows how many cards fill each role (click one to filter the add panel by it), and in **All cards** mode picking a tag lists the most-played cards on Scryfall with that role, e.g. Board wipe → Blasphemous Act, Cyclonic Rift, Toxic Deluge…

Tagging runs in the background (progress shows in the header). Scryfall allows only about two searches a second, so the first run on a large collection takes a few minutes (roughly a minute per 60 different cards). After that only newly added cards are tagged. **Re-check tags** in the Collection tab redoes all of them, for example after Scryfall updates its tags.

### Prices: choose your market and currency
The **PRICES** box at the top of the window has two drop-downs, and the app remembers your choice:

- **Market:**
  - **TCGplayer (USD)**: the US market.
  - **Cardmarket (EUR)**: the European market.
  - **Cardhoarder (MTGO, tix)**: Magic Online prices in event tickets.
- **Currency:** show the prices in your own money: kroner, pounds, Swiss francs, yen and others. Dollars and euros are converted with the European Central Bank's daily exchange rates. These are fetched once a day and kept, so the conversion still works offline. If they can't be fetched, prices are shown in the market's own currency until they can.

The chosen market is used everywhere: card previews, the collection and binder values, sorting by value, deck prices and the missing-cards shopping list. The card preview also shows the other markets in a small *Also:* line, so you can compare vendors at a glance. Foils use the market's foil price where it has one.

All three markets' prices come from Scryfall, updated once a day (Cardmarket's figure is its trend price, not the cheapest listing). The first time you switch market, cards saved by an older version get their missing prices fetched automatically.

### Flipping double-faced cards
Cards with a different picture on the back (transform cards, modal double-faced cards, battles, reversible cards, double-faced tokens) get a **⟲ Flip** button at the bottom of their picture, in the Scan, Collection and Decks tabs. Click it and the card turns over to show the back, with its name, mana cost and type. Click again to turn it back. Cards that print both halves on the front (split cards like *Fire // Ice*, adventures, flip cards) have no back picture, so they get no button.

Cards stored by an older version of the app are checked on Scryfall the first time you look at them, and the answer is saved.

### Picture matching (for poor webcams)
Press **Download** in the *Picture matching* box on the Scan tab, once. The app fetches a small picture of every Magic card from Scryfall (about 50,000 pictures, ~600 MB, around 20 minutes) and keeps a fingerprint of each plus the picture itself in greyscale (about 360 MB in all). You can keep scanning while it runs, and **Pause** / **Resume** whenever you like. New sets are added automatically once a month.

This database is the app's main way of recognising cards. For each scan, the photo's fingerprint picks the 40 most likely cards, and those are checked point by point against their pictures on your PC: closest first, a few at a time, on several processor cores at once. As soon as one stands out clearly, the rest aren't checked, and the answer is there straight away: no AI, nothing to wait for, and it works offline. (The card's details are fetched from Scryfall while the pictures are compared.) If none of the 40 matches at all (glare can push a card's fingerprint down the list), it checks further, up to 200. If it's close but not quite sure, the closest few are checked against Scryfall's bigger pictures. Only then is the AI asked. In our tests (120 random real cards among 8,000 artworks, through a simulated webcam with glare, tinted light, and small blurry photos) the database alone recognised 355 of 360 photos with certainty, never picked a wrong card, and took about 0.2 seconds per scan (it was 0.8 before cards stopped being checked once one is clear).

**Index from an older version?** It has fingerprints only. Picture matching still works (it fetches the few pictures it needs as you scan and keeps them), and **Update** in the *Picture matching* box downloads them all.

With it, cards are recognised from their artwork and frame, so blurry or tiny text doesn't matter. It also works without the AI, and it's faster. The result says how the card was found: *Matched by picture (N matching points)*, *Read by AI, confirmed by picture*, or *Read by AI; the picture couldn't confirm it*. Only clear picture matches count as "high" confidence, so **Auto-add confident** never adds a card the picture didn't confirm. Points only count when they line up the way the same card would, straight onto it, so a different card can't collect points by coincidence. In our tests with real card pictures and a simulated webcam, the app was sure of the right card in every clear photo and in about 9 in 10 small, blurry ones, and never sure of a wrong one.

### Which printing (set)
Many cards are reprinted with the very same artwork, so the artwork can't tell you the set. What differs is small: the set symbol and its colour (rarity), the collector number and set code at the bottom, the frame, the border, a stamp. Once the picture index knows the card (it keeps one printing per artwork), the app asks Scryfall for every printing with that very artwork (up to 12), downloads their pictures (once; they're kept), lines them up exactly with your photo and compares only the spots where two printings really differ. The printing your photo is closest to on those spots wins. So the same card comes out as the same printing scan after scan.

In our tests (1,500 real Scryfall pictures of 40 much-reprinted cards, 260 artworks shared by several printings, through a simulated webcam) it found the right printing 96% of the time on clear and on ordinary photos and 91% on small blurry ones; picking by the artwork alone managed 59-72%. When two printings are practically identical (a surge foil and its plain printing, a reprint in *The List*), the result says *the set could also be …: check it (Choose printing)* and the confidence is "medium". Pick the right one with **Choose printing** and the app remembers it: next time that card can't be told apart, it takes the printing you chose. It adds about half a second to a scan (about a second more the first time a card is scanned).

### Camera tuning
The app uses your webcam's highest resolution (up to 1080p). The first time you hold a card under a camera, it **tunes the camera** for about 10 seconds: it tries focus positions and, if there's glare or the card is dark, a few exposure levels, and keeps whatever gives the clearest picture. Hold the card still while it does. The result is remembered per camera; press **Tune** next to the camera menu to do it again (e.g. after moving the lamp). Many cheap webcams don't allow manual focus or exposure: then the app says so and relies on its picture cleanup.

**If the picture goes black or freezes:** the app notices by itself and restarts the camera after about 2–3 seconds (8 seconds for a phone camera), keeping your camera settings. If it keeps going black after 3 tries it stops and tells you; check the USB cable (try another port, ideally directly on the PC rather than a hub) and that nothing covers the lens, then press **Restart** next to the camera menu. You can press **Restart** at any time.

### Faster scanning
- **Download the picture index** (*Picture matching* on the Scan tab, once). Cards it recognises by their picture don't need the AI at all, which takes a fraction of a second instead of several.
- **Live recognition** (with the picture index): from the moment a card shows under the camera, the camera's picture is matched against the index over and over, about 0.15 seconds a look. One very clear match, or two looks that agree, and that's the card, usually about half a second after you put it down. You don't need to hold it still. In our tests on 360 single webcam frames of real cards, 314 were clear in one look, 34 needed a second, 12 weren't sure, and none named a wrong card.
- If live recognition isn't sure after a second (a glare spot, a card the index doesn't have yet), the card is read the full way: the last few frames are combined into a cleaner picture, Scryfall's bigger pictures are checked, and then the AI is asked. That waits until the card is still. A soft, cheap webcam is never as sharp as a good one: after the first few cards, the app learns how sharp yours usually is, and doesn't wait for more than that. (At most it waits 1.2 seconds.)
- The local AI stays loaded for 30 minutes after a scan, and it starts loading as soon as the app opens. So only the very first card after a long break waits for it.
- On a PC without a strong graphics card, the **Faster** model in *Set up local AI* (Qwen3-VL 4B) reads cards about twice as fast as the default, a little less accurately.

### Tips for good scans
- Use a plain background. A mid-grey or coloured playmat is best: on a black playmat, black-bordered cards blend in.
- In dim light, or when a card's black border blends into the table, the scanner still finds the whole card. It spots the coloured frame inside the border and adds the border's usual width.
- Use even light and avoid glare, especially on foils and sleeves. (Glare makes cards harder to recognise; the foil check ignores it.)
- Fill about a third of the frame with the card. Mount the webcam above the table, pointing down.
- The outline is green when a card is found and orange while it is being read.
- Keep the whole card in view, not touching the edge of the picture.

### Your data is safe
- **Daily backups:** once a day the app copies your collection to the `backups` folder in its data folder (`%USERPROFILE%\.mtg_scanner` on Windows, `~/.mtg_scanner` elsewhere). The last 7 days are kept.
- **Backups somewhere else too:** in ⚙ Settings → *Backups*, **Choose folder…** (a USB stick, or a OneDrive, Google Drive or Dropbox folder) and the daily copy also goes into a folder *MTG Card Scanner backups* there; the last 14 days are kept. **Back up now** makes one straight away. If the folder can't be reached (the stick is out), the status line says so and it tries again the next time the app starts. A damaged collection can be put back from either place.
- **If the collection file is ever damaged** (for example by a power cut mid-save), the app says so when it starts and offers to put back the newest good backup. The damaged file is renamed and kept, never deleted.
- **If something goes wrong:** the app carries on scanning, and the details go into `error.log` in the same folder. Send that file along if you report a problem.

## Files

```
mtg_scanner/
  camera.py      webcam and phone capture, card detection, perspective warp
  setup_ai.py, ai_setup_window.py   one-click Ollama install + model download
  visual.py      picture cleanup, card fingerprints, picture index, point matching
  recognize.py   combines picture matching and the AI reading into one answer
  identify.py    readers: local AI via Ollama, Tesseract OCR, optional Claude
  scryfall.py    Scryfall API client (rate-limited, caches images)
  collection.py  SQLite collection and binders, prices, price history, CSV export
  csv_import.py  reads other apps' collection CSVs and matches the cards on Scryfall
  price_chart.py the price history graph in the Collection tab
  sounds.py      scan sounds (made on the fly, no sound files shipped)
  updater.py     checks GitHub, downloads new versions (ready-made program or code)
  crashlog.py, backups.py           error.log, daily collection backups (also to a folder you choose)
  csv_export.py, deckbox_sets.py    CSV export in each app's layout; Deckbox's set names
  undo.py        the last 20 changes to the collection, for Ctrl+Z
  history.py     the scan history (last 300 scans, with photos)
  shortcuts.py   the keyboard shortcuts listed in Settings
  update_window.py  the ⟳ button and the App updates window
  settings_window.py  the ⚙ Settings window (colour, scanning: sounds, AI, foils; daily prices)
  prices.py      price markets (TCGplayer, Cardmarket, Cardhoarder) and currency conversion
  scan_list.py   the Keep scanning list (saved to scan_list.json until you add the cards)
  tags.py        Scryfall tags and the background tagger
  decks.py       decks, availability (have / in use / missing), decklist import/export
  gui.py         main window and the Scan tab
  tab_collection.py, tab_decks.py   the Collection and Decks tabs
  cardview.py, theme.py             shared card preview, colours and widgets
run_scanner.py                      entry point for the standalone program
constraints.txt                     exact versions of the parts the app is tested with
installer/                          Windows Setup.exe: setup.nsi, build_installer.sh; version_info.py (file details)
build_windows.bat, build.sh         build the standalone program with PyInstaller
tests/                              automatic tests (python -m pytest)
.github/workflows/build.yml         GitHub: runs the tests, then builds and publishes the program
assets/icon.ico, icon.png           program icon
```

Your camera choice is saved in `settings.json` in the same folder. The collection is a plain SQLite file (`collection.db`), so you can open it with any SQLite tool.

## Licence

MTG Card Scanner is free software: you can redistribute it and/or modify it under the terms of the
**GNU General Public License, version 3** (see [`LICENSE`](LICENSE)). In short: you may use, change
and share it, and anything you build from it and share must stay open source under the same licence.
It comes with no warranty.

Copyright (C) 2026 peterdc201

The parts it uses have their own licences (OpenCV and Requests: Apache 2.0; NumPy: BSD; Pillow:
HPND; CustomTkinter: MIT; Qwen3-VL: Apache 2.0), all of which allow this. Card data and pictures come
from [Scryfall](https://scryfall.com); Magic: The Gathering is © Wizards of the Coast, and this app
isn't made or endorsed by them.

How the Windows program is built, and the plan to have it code-signed: see
[`CODE_SIGNING.md`](CODE_SIGNING.md).
