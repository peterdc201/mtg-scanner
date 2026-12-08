# MTG Card Scanner

Scan Magic: The Gathering cards with a webcam. An AI vision model **running on your own PC** reads each card, Scryfall supplies the image, rules text and prices, and the cards go into a local collection you can search, sort and export.

**Privacy:** by default, card photos never leave your computer. The only thing sent over the internet is the card's name, set and number when the app looks it up on Scryfall.

## How it works

1. **Find the card.** OpenCV looks in each webcam frame for a card-shaped rectangle (63×88 mm), draws a green outline round it, and straightens it.
2. **Clean up the picture.** The last few frames are lined up and averaged (this removes webcam noise), then colour cast, contrast and sharpness are corrected.
3. **Recognise it by its picture.** The photo is compared with a picture index of every Magic card (see *Picture matching* below). If one card clearly matches, that's the answer: no text needs to be readable.
4. **Otherwise, read it.** The vision model running locally in Ollama reads the name, set and number. The picture then confirms the answer and picks the right printing, or overrules a misread when it clearly shows a different card. Tesseract OCR (title only) and Claude's cloud API are optional alternatives.
5. **Add it.** Press Enter, or turn on *Auto-add confident matches* to scan a stack without touching the keyboard.

## Setup (Windows, macOS or Linux)

You need Python 3.10 or newer from python.org. On Windows, tick "Add to PATH" during install.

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
pip install -r requirements.txt
```

### Local AI (Ollama)

**Easiest:** start the app and press **⬇ Set up local AI** (top right). The app also offers this the first time it starts without the AI. Pick a model and press **Start setup**:
- **Windows:** it downloads Ollama's official installer from ollama.com and checks it carries a valid Ollama digital signature. It won't run it otherwise. Then it opens the installer for you to click through. After that it starts Ollama and downloads the model, with a progress bar.
- **Mac / Linux:** it opens the Ollama download page. Once you have installed Ollama, the app notices and downloads the model by itself.
- If Ollama is already installed, it starts it and only downloads the model.
- Closing the window stops the download. Next time it continues where it stopped.

**Starting and stopping:** you don't need to start Ollama yourself. If it's installed but not running, the scanner starts it when it opens (the header shows "Starting local AI…" for a few seconds). When you close the scanner it shuts Ollama down completely, so nothing AI-related keeps running or using memory. If you also use Ollama for other things, turn off **"Shut down the local AI (Ollama) when I close the scanner"** on the Scan tab. Ollama then keeps running, but the scanner still unloads its model so the memory is freed.

On Windows, Ollama normally also starts by itself when you log in. If you only want it running while the scanner is open, turn that off in **Task Manager → Startup apps → Ollama → Disable**.

**By hand**, if you prefer:

1. Install Ollama from https://ollama.com (Windows, Mac and Linux). It runs in the background.
2. Download a vision model (about 6 GB, one time only):
   ```bash
   ollama pull qwen2.5vl:7b
   ```

How fast it is depends on your PC:
- **With a graphics card** (NVIDIA with 8 GB+ memory, or an Apple Silicon Mac): about 1–3 seconds per card.
- **CPU only:** about 10–40 seconds per card. Use the smaller model: pick **Lighter / older PCs** in the setup window, or run `ollama pull qwen2.5vl:3b`.

Other vision models also work, for example `gemma3`, `llama3.2-vision` or `minicpm-v`. The app uses the first one it finds installed, or the one you name with `--model`.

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
- `--model NAME`: which model to use, e.g. `qwen2.5vl:3b`.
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
- Options still work from a shortcut or a terminal, e.g. `"MTG Card Scanner.exe" --model qwen2.5vl:3b`.
- Your collection is kept in your user folder (`.mtg_scanner`), not next to the .exe, so rebuilding or moving the program never touches your cards.

## Using it

The app has three tabs: **Scan**, **Collection** and **Decks**.

### Scan
| Action | How |
|---|---|
| Choose the camera | Pick it in the **Camera** menu under the picture. **↻** looks again, e.g. after plugging one in. The app remembers your choice, even if the cameras get plugged into different USB ports. |
| Scan | Hold a card steady. It scans by itself; press **Space** to scan right away. |
| Choose the binder | Pick it under **Adding to** on the right, or make a new one with **+ Binder**. |
| Add | **Enter** or *Add to collection*. The *Condition* and *Foil* settings apply. |
| Wrong printing | *Other printing* lists every printing on Scryfall. |
| Add without camera | *Add by name…* |
| Mistake | *Undo last* removes the most recently added card. |

The camera only scans while the Scan tab is open, so cards on the table won't get scanned while you're building decks.

### Collection
- **Binders:** split the collection into binders (Main, Trade, Rares…). *All binders* shows everything. Use **+ New binder**, **Rename** and **Delete** to manage them; deleting a binder moves its cards back to Main.
- **Table:** search and sort the cards. **IN DECKS** shows how many copies of that card your built decks are using.
- **Moving cards between binders**, three ways:
  - **Drag:** select cards and drag them onto a binder tab at the top. The tab lights up green; let go to move every copy there.
  - **Right-click** a card (or a selection): *Move to binder ▸* lists your binders, plus *New binder…* to make one and move the cards into it in one go. *Move some copies…* moves only part of a stack.
  - **Move to binder…** button below the table: for one card it asks how many copies; for several it moves them all.
- **Selecting several cards:** Ctrl-click (⌘-click on a Mac) to pick cards one by one, Shift-click to pick a range. Condition and *Remove* also work on the whole selection.
- **Editing:** select a card to see it, change its quantity (− / +), set its condition, or *Remove* it.
- **Prices and export:** *Update prices* refreshes every price from Scryfall. *Export CSV* saves the current binder in a format Moxfield and Deckbox can import.

### Decks
- **+ New deck:** give it a name and format. Commander decks aim for 100 cards, other formats for 60.
- **Add cards** (right-hand panel):
  - *My collection* lists the cards you own. **FREE** is how many copies aren't already used by another built deck.
  - *All cards* searches every card on Scryfall, including ones you don't own yet.
  - Double-click a card, or use **+ Main** / **+ Side**.
- **Import list:** paste a decklist from Moxfield, Archidekt, MTGO or Arena, and the app shows straight away what you already have.
- **Status column:**
  - **✓ Have**: you own enough free copies.
  - **⇄ In other deck**: you own it, but a built deck is using it.
  - **◐ Some**: you own fewer copies than the deck needs.
  - **✗ Missing**: you don't own it.
  - **Basic land**: never counted as missing.
- **Built** switch: when it's on, the deck **reserves** its cards, so they stop counting as free for other decks. Turn it off for deck ideas you haven't put together yet.
- **Missing cards:** a shopping list with the total cost, which you can copy or save, ready to paste into a store's mass-entry box.
- **Export:** saves the decklist as text.

Decks match cards **by name**: any printing you own counts.

### Tags (what cards do)
Every card is tagged automatically using **Scryfall's tags**, so you can find cards by what they do, not just their name:

- **Roles** from Scryfall's community "oracle tags": Ramp, Mana rock, Mana dork, Removal, Board wipe, Counterspell, Card draw, Card advantage, Tutor, Recursion, Reanimate, Lifegain, Burn, Discard, Mill, Self-mill, Sac outlet, Protection, Graveyard hate, Evasion, Anthem, Flicker, Copy, Combat trick, Extra turn, Landfall, Lands matter and Tax.
- **Makes tokens** is worked out from the card's rules text (Scryfall has no single tag for it).
- **Keywords** such as Flying, Trample, Deathtouch, Delve or Proliferate come from Scryfall's card data.

Tags appear as purple chips (keywords in grey) under the card preview. In **Collection**, the **Tag** menu filters the list (with a count per tag), and the search box also matches tags and keywords. In **Decks**, the **Roles** row shows how many cards fill each role (click one to filter the add panel by it), and in **All cards** mode picking a tag lists the most-played cards on Scryfall with that role, e.g. Board wipe → Blasphemous Act, Cyclonic Rift, Toxic Deluge…

Tagging runs in the background (progress shows in the header). Scryfall allows only about two searches a second, so the first run on a large collection takes a few minutes (roughly a minute per 60 different cards). After that only newly added cards are tagged. **Re-check tags** in the Collection tab redoes all of them, for example after Scryfall updates its tags.

### Flipping double-faced cards
Cards with a different picture on the back (transform cards, modal double-faced cards, battles, reversible cards, double-faced tokens) get a **⟲ Flip** button at the bottom of their picture, in the Scan, Collection and Decks tabs. Click it and the card turns over to show the back, with its name, mana cost and type. Click again to turn it back. Cards that print both halves on the front (split cards like *Fire // Ice*, adventures, flip cards) have no back picture, so they get no button.

Cards stored by an older version of the app are checked on Scryfall the first time you look at them, and the answer is saved.

### Picture matching (for poor webcams)
Press **Download** in the *Picture matching* box on the Scan tab, once. The app fetches a small picture of every Magic card from Scryfall (about 50,000 pictures, ~600 MB, around 20 minutes) and keeps only a fingerprint of each (a few MB). You can keep scanning while it runs, and **Pause** / **Resume** whenever you like. New sets are added automatically once a month.

With it, cards are recognised from their artwork and frame, so blurry or tiny text doesn't matter. It also works without the AI, and it's faster. The result says how the card was found: *Matched by picture (N matching points)*, *Read by AI, confirmed by picture*, or *Read by AI; the picture couldn't confirm it*. Only clear picture matches count as "high" confidence, so **Auto-add confident** never adds a card the picture didn't confirm.

### Camera tuning
The app uses your webcam's highest resolution (up to 1080p). The first time you hold a card under a camera, it **tunes the camera** for about 10 seconds: it tries focus positions and, if there's glare or the card is dark, a few exposure levels, and keeps whatever gives the clearest picture. Hold the card still while it does. The result is remembered per camera; press **Tune** next to the camera menu to do it again (e.g. after moving the lamp). Many cheap webcams don't allow manual focus or exposure: then the app says so and relies on its picture cleanup.

### Tips for good scans
- Use a plain, dark background (a black playmat is ideal) so the card edges stand out.
- Use even light and avoid glare, especially on foils and sleeves.
- Fill about a third of the frame with the card. Mount the webcam above the table, pointing down.
- The outline is green when a card is found and orange while it is being read.
- Keep the whole card in view, not touching the edge of the picture.

## Files

```
mtg_scanner/
  camera.py      webcam capture, card detection, perspective warp
  setup_ai.py, ai_setup_window.py   one-click Ollama install + model download
  visual.py      picture cleanup, card fingerprints, picture index, point matching
  recognize.py   combines picture matching and the AI reading into one answer
  identify.py    readers: local AI via Ollama, Tesseract OCR, optional Claude
  scryfall.py    Scryfall API client (rate-limited, caches images)
  collection.py  SQLite collection and binders, prices, CSV export
  tags.py        Scryfall tags and the background tagger
  decks.py       decks, availability (have / in use / missing), decklist import/export
  gui.py         main window and the Scan tab
  tab_collection.py, tab_decks.py   the Collection and Decks tabs
  cardview.py, theme.py             shared card preview, colours and widgets
run_scanner.py                      entry point for the standalone program
build_windows.bat, build.sh         build the standalone program with PyInstaller
assets/icon.ico, icon.png           program icon
```

Your camera choice is saved in `settings.json` in the same folder. The collection is a plain SQLite file (`collection.db`), so you can open it with any SQLite tool.
