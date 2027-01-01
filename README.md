# BOOM TOWN VISION scanner


# [⬇ Download BOOM TOWN VISION for Windows](https://github.com/ltpresto/Boom-Town-Vision/releases/latest)

Open the link, then download **BoomTownVision-Setup.exe** under Assets.
## Windows installer

1. On 64-bit Windows, open the
   [latest GitHub release](https://github.com/ltpresto/Boom-Town-Vision/releases/latest)
   and download `BoomTownVision-Setup.exe` under **Assets**.
2. Double-click the downloaded installer and follow the prompts. Administrator
   permission is required. The installer uses an existing standard Tesseract
   installation if available; otherwise it runs the bundled official Tesseract
   installer with English data. Python is not required on the target computer.

The installer is not code-signed, so Windows may display a security warning.

### Updating the app

The updater is included beginning with version 1.1.0. Earlier versions need
this installer once to add it. In the scanner, press **B** to check for a new
release, then **Y** to download and install it, or **N** to cancel. The app
closes when the installer starts and reopens after a successful update. Windows
may ask for administrator approval. The first update from a version that
doesn't support automatic reopening must still be reopened manually. Updates
preserve your collection and captures.
The installer is checked against the GitHub release's SHA-256 digest; it is
not digitally signed. Failed checks are shown on screen and in the terminal.

To publish a later update, increase `VERSION` in `app_version.py`, build the
installer, and publish it as `BoomTownVision-Setup.exe` in a GitHub release
tagged `v` followed by that version (for example `v1.2.0`). The app checks
the latest public release only; a release must have GitHub's SHA-256 asset
digest. Future installers must retain the update-approval and restart handling
in `installer.iss`. Downloaded update installers are stored in the installed app's
`data\updates` folder and removed the next time the app opens.

Open **BOOM TOWN VISION** from the Start menu. On first launch, keep the terminal
window open while the app downloads and imports the Scryfall database. This
requires an internet connection and can take several minutes and substantial
disk space. If setup fails, fix the reported error and launch the app again.
Uncached card images also require internet access.

The installed app stores its collection and captures in
`%LOCALAPPDATA%\BOOM TOWN CARDS` (the original folder name is retained so a
rename does not move or reset an existing collection). A fresh installation
starts with an empty collection and does not modify or copy the source project's
existing data. Uninstalling the app
does not delete this data or uninstall Tesseract. Back up the data folder
separately; it is not included in the installer or Git.

To export the installed collection or refresh its references from PowerShell:

```powershell
& "$env:ProgramFiles\BOOM TOWN VISION\BoomTownVision.exe" --export "$env:USERPROFILE\Desktop\boom-town-collection.csv"
& "$env:ProgramFiles\BOOM TOWN VISION\BoomTownVision.exe" --refresh
```

These commands assume the default install location; an upgrade may retain its
previous install folder. Export requires a new filename. Its `conditions` column counts the copies
per condition, such as `3 NM, 1 LP`; copies scanned before version 1.7.0 have none. The settings described
below are editable when running from source;
changes require rebuilding the installer to apply to the installed app.

### Build the installer

On 64-bit Windows, install [Inno Setup 6](https://jrsoftware.org/isinfo.php),
set up the Python virtual environment as described below, and run:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe build_installer.py
```

The build downloads and verifies the official Tesseract installer. The generated
installer is in `installer-output` and is distributed as a GitHub release asset,
not committed to Git. Third-party dependency notices are included in the
installed application.

## Step 1: camera and card detection

The camera detects a card-shaped outline and saves a flattened PNG after the
card is held steady. It identifies printings using the reference database and
logs scans to a local collection after an automatic or manual match.

### Setup from source on Windows

1. Install Python 3.11 or newer from [python.org](https://www.python.org/downloads/).
   During installation, select **Add Python to PATH**.
2. Open this folder in VS Code and open **Terminal > New Terminal**.
3. Install [Tesseract OCR for Windows](https://github.com/UB-Mannheim/tesseract/wiki)
   with English language data. The default installation location is detected
   automatically; for a different location, set `TESSERACT_CMD` in `config.py`.
4. Run:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe scryfall_import.py
   .\.venv\Scripts\python.exe main.py
   ```

5. Hold one card in view, with all four corners visible, for about one second.
   The outline turns green and a PNG is saved in `captures`. Follow the
   confirmation prompts if they appear. Then take the card away, or simply lay
   the next one on top of it.

### Scanner keys

- **1**, **2**, or **3**: select a candidate; **Enter** selects the first.
- **4**: when prompted during confirmation, browse all English reference
  printings of the top suggestion. Use **P** and **N** for pages, **1-3**
  (or **Enter**) to select from the current page, and **4** or **Esc** to
  return to the original suggestions. Printings not scored by the scanner
  are labeled "Not compared." Foil selection and undo work as usual.
- **S**: skip a pending match without adding it.
- **F**: change the finish. Before scanning or confirming it toggles nonfoil/foil
  (and the **G** foil type, if one is on). After a scan, while the card is still
  in view, it changes only that scan's finish and steps through the finishes that
  printing really comes in, special foils included (for example non-foil → foil →
  surge foil → non-foil), from Scryfall's data. New holds start at the **G** foil
  type, or nonfoil when none is chosen. A printing that isn't made in nonfoil is
  recorded as its foil (or etched) version by itself.
- **G**: choose a foil type (Surge, Galaxy, Textured, Gilded, Halo, Serialized and
  every other Scryfall special foil, most common first) that every new scan is recorded as, for a stack
  of the same foil. 1-9 choose, P/N change pages, 0 turns it off. The status bar
  shows the active type. The first launch after updating re-imports the card
  database once to load each printing's special foils.
- **C**: the condition (Near Mint, Lightly Played, Moderately Played, Heavily Played, Damaged; the same
  names as Card Inventory). Either every new card gets the chosen one, or **Ask for each card** shows a
  pop-up after each scan: **1-5** choose, **U** undoes the card. Scanning waits while it asks, and the scan is
  only sent once it is answered; if the scanner closes first, it asks again at the next start. **C**, then
  **L** changes the last card until it is sent. The choice is remembered and starts as Near Mint.
- **R**: switch between Magic and Riftbound (see below). The switch at the top right shows the
  chosen game, and it is remembered.
- **A**: add one more copy of the last scanned card, with the same finish and condition (with **Ask for each card** it asks again). For a
  playset, scan one and press **A** three times. **U** takes them back one by one.
- **U**: undo the last scan in this scanner session.
- **V**: mute or unmute the scan beeps: one high beep when a card is added, two
  rising beeps when you need to choose, and a low beep when nothing matched, so a
  stack can be scanned without watching the screen. The choice is remembered.
- **M**: open the collection menu.
- **I**: open settings: share improvement data on or off (see below), connect
  to Card Inventory and turn
  automatic adding of scanned cards on or off. Scanning pauses while it is open.
- **B**: check for a software update in the installed app.
- **K**: change cameras. Press a number from **0** to **9** to try that
  camera; the video returns when it opens. Press **K** again to try another
  number, or **Esc** in the selector to return to the previous camera.
  The selected number is remembered for the next launch. Finish or skip a
  pending card match before changing cameras.
- **K**, then **X**: toggle a horizontal camera flip to correct mirrored
  video, then press **Esc** to return. The setting is remembered and applies
  to the preview and card recognition for all cameras. Turn it off again if
  the video is already correct.
- **T**: cycle between normal, binder manual, and binder automatic scanning.
  The selected mode is remembered. In either binder mode, center one whole
  card under the cross and keep it steady. In manual mode, press **Space**
  for each card. In automatic mode, move to the next card and hold steady;
  the scanner compares artwork and tracks page movement before rearming.
  Press **Space** to rescan if automatic advance cannot distinguish cards.
  Finish or skip any pending confirmation before scanning another card or
  changing modes. If the title is unreadable, binder mode also tries a slightly
  wider crop when it fits in the frame; matches from that fallback need
  confirmation.
- **Q** or **Esc**: quit. After a scan, or while a choice is open, it asks for a second press within
  five seconds, because **Q** is right above **A** and closing ends what **U** can undo.

The window displays the detection status and, on its own line, the finish the
next scan will be recorded as (gold for any foil). The bottom corner counts the
cards added this session. The terminal prints each saved file's path. Captures are ignored by Git because they may be numerous or personal.
The requested camera resolution is a preference; the webcam may use a
different resolution.

The picture keeps moving while a card is read, and keys pressed meanwhile are carried
out right after. The sharpest picture of the hold is read, not whichever came last.
If the result isn't certain and the card is still there, a second picture is read and
the better result is kept. A card that can't be read is tried again by itself while it
stays in view (`MAX_LOOKS` in `config.py`).

A card laid on top of the last one is scanned as a new card when its artwork differs.
If the reading then says it is the same printing as before (glare can change how a
card looks), it is not added again; the status bar says so and **A** adds a copy. So
two identical cards in a row need **A**, or a moment without a card in between.

### How the outline is found

Two small neural networks (`models`, `outline.py`) find the card: one looks at the
whole picture, the other places the corners from up close. They run on the processor
through OpenCV, offline. They were taught only on made-up scenes; the scripts are in
`tools/outline`. The older search for closed edges is still used where they are unsure.

### Troubleshooting and tuning

- Use good lighting, avoid glare, and keep the card distinct from the background.
- Sleeves can create reflections. Keep the entire card in view. If it still struggles, tilt the light away from
  the sleeve and use a contrasting background.
- Full-art basic lands can also be suggested from their basic land type line
  when the title is unclear. These suggestions require confirmation. Other
  full-art cards still need a readable title or rules text.
- Binder mode also tries lower-contrast outlines and, for weak title reads,
  contrast-enhanced title OCR. Check the suggested card before confirming;
  brighter, even lighting still helps.
- Binder automatic advance is a visual heuristic: similar artwork may require
  **Space** if page movement cannot be tracked, and reflections or movement
  may trigger a new scan of the same card. Check matches and use **U** to undo
  an unwanted addition. Use binder manual mode for more control.
- If the wrong camera opens, press **K** to try another camera number. If the
  saved camera is unavailable at startup, the selector opens automatically.
  Camera numbers can change when devices are connected or disconnected; close
  other programs using the camera if it cannot be opened.
- Detection, capture timing, camera resolution, and crop size are adjustable in
  `config.py`. The aspect-ratio check is approximate and may reject steeply
  tilted cards or detect card-shaped objects that aren't cards. Increase
  `MIN_CARD_AREA_FRACTION` if smaller background objects trigger detections.
- Upside-down Magic cards are recognised by their title from the other end. Cards
  held sideways are turned upright first.
- The scanner window uses the Windows Times New Roman font. If it is installed
  elsewhere, set `UI_FONT_PATH` in `config.py`.

## Step 2: Scryfall reference database

In a terminal opened in the project folder, install the updated requirements,
then download and import the data:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scryfall_import.py
```

The first run downloads Scryfall's compressed Default Cards JSON Lines file and
streams English printings into `data\collection.sqlite3`. This can take several minutes and
requires substantial disk space. Cards released later can't be recognised until the list is
downloaded again: the installed app asks when it opens once the list is `SCRYFALL_MAX_AGE_DAYS`
(30) days old, and again a week after a No. Later runs use the cached file unless it is
older than `SCRYFALL_MAX_AGE_DAYS` in `config.py`. To force a fresh download:

```powershell
.\.venv\Scripts\python.exe scryfall_import.py --refresh
```

The cache and database are in the Git-ignored `data` folder. Importing again
updates reference records without deleting collection entries. A printing no
longer in the bulk file is retained if it is in the collection. The database
schema stores collection records separately from reference data.

## Step 3: card name recognition

After loading the reference database, the camera reads the title of each saved
crop using multiple image enhancements. The camera window shows the best
possible printing; the terminal lists up to three printing suggestions.
Show another card, or lay it on top.

If the usual title area cannot be read, it also tries a lower title position,
which can help when a sleeve shifts the card within the detected outline. Those
suggestions have reduced confidence and should be checked carefully.
For the five named basic lands, weak or missing title matches can also be
replaced by agreeing readings of the basic land type line. This suggestion
requires confirmation, even when the collector number appears to match.

The scanner matches double-faced and split card face names against their parent
printings. If the standard title cannot be read, it also checks both sideways
split-card title bars. A clear match on both bars is preferred; if one is
unreadable, a strong match on the other can be suggested with a lower score.
Other unusual layouts,
blurry text, and glare may need a clearer image or fail to
match. Very blurry images may still produce the wrong suggestion,
so check the result. `NAME_OCR_REGION` and matching thresholds in `config.py`
can be adjusted. Restart the program after changing settings or refreshing data.

If the title cannot be identified, the scanner also checks for a card's exact
name in its rules text. This fallback requires two agreeing OCR readings and
requires confirmation with the default confidence threshold; it cannot help
cards that do not name themselves. Lighting, glare and small text can still
prevent recognition.

## Step 4: printing suggestions

The scanner tries to read the set code and collector number at the bottom of
the card. When both match a candidate, it ranks that printing higher. If they
cannot be read, it compares the artwork with candidate Scryfall art crops.
For close artwork matches, it also compares the colour layout of the art and,
when available, the whole card against Scryfall's normal image, after removing
the camera's overall brightness, contrast and colour cast. Glare and foil can
still change colours.
If the standard artwork crop produces no close match, an alternate crop can
help when a sleeve changes the card's position within the outline.
Images are downloaded on demand and cached in the Git-ignored `data\art_cache`
folder; the webcam image is not uploaded. The first comparison may take time.

When the title was read, the artwork can also confirm the card on its own. Two
independent checks must agree: the artwork's shape (a perceptual hash) and its
colours, compared after removing the webcam's brightness, contrast and colour
cast. On webcam captures the right artwork is 2-12 of 64 hash bits away with
colour agreement 0.90+; wrong artwork is 18+ bits away and at most 0.66. If one
printing passes both and no printing with other artwork comes close on either,
it is scored about 92-96% and added automatically. Printings that share the
artwork (reprints and promo copies) can't be told apart this way: if exactly one
of them is a regular set printing it is chosen and the promo copies stay below
it; otherwise you choose. A prerelease-stamped promo is recorded as the regular
printing, so check those and press **U** if needed.

Rooms and other split cards are matched mostly by colour (their art crop is
looser) with stricter limits; this was measured on only a few Rooms, so set
`ART_CONFIRM_ROOMS = False` in `config.py` to always confirm them by hand. Names
guessed from the rules text, the land type line, or a binder fallback are never
confirmed this way. Every candidate must have been compared, so a card with many
printings may need confirmation until their images are cached. The limits are
`ART_CONFIRM_*` and `ROOM_CONFIRM_*` in `config.py`.

Scores are heuristic ranking signals, **not calibrated probabilities**. Artwork
is not unique to a printing, and foil, alternate frames, older frames, blurry
text, and unusual layouts can be difficult to distinguish. Suggestions may be
wrong; verify the set and collector number. The terminal reports network errors
or when the configurable download limit is reached, and uncompared candidates
remain in the results at lower, name-only scores. An internet connection is
needed for images not already cached. Collector and artwork regions, RGB weight,
download limit, and hash threshold are configurable in `config.py`.

## Step 5: collection and confirmation

The scanner automatically adds a result above `AUTO_LOG_CONFIDENCE` only when
its lead over the next result is at least `AUTO_LOG_MIN_MARGIN`. A green
confirmation appears when a card is added. Otherwise, choose one of the top
three candidates or skip; nothing is added until you choose. Candidate images
are downloaded and cached on demand. If an image cannot be loaded, the window
shows a placeholder and the terminal explains the problem.

Scores are heuristics, so automatic matches can still be wrong. To require
confirmation for every scan, set `AUTO_LOG_CONFIDENCE = 1.0` in `config.py` and
restart. Scanning the same printing and finish again increases its quantity.
Undo only covers scans made during the current run.

Press **M** in the scanner to open its menu. Press **C** for the collection,
grouped by printing and finish with quantities and a total card count, or **H** for individual scans,
newest first, with this computer's own time. Use **P** and **N** to move between pages, then **M** or **Esc**
to return to the camera. Scanning is paused while the menu is open.

Individual scan history starts with scans made after this feature was added;
earlier scans remain in the collection but cannot be reconstructed as individual
events. Undone scans remain in history marked **UNDONE**. Skipped and unmatched
scans are not recorded as individual events.

View your collection:

```powershell
.\.venv\Scripts\python.exe collection.py
```

Export to CSV (choose a new filename; existing files are not overwritten):

```powershell
.\.venv\Scripts\python.exe collection.py --export data\collection-export.csv
```

The collection database and the example export path are ignored by Git.

## Riftbound

Press **R** to scan Riftbound cards; the scanner never guesses the game. A card is added automatically
only when its picture clearly matches one card and the printed set and number (or, if that can't be
read, the name) say the same. Otherwise it asks. Signed cards look exactly like their unsigned version,
so those always ask. Battlefields can be shown either way round. Only non-foil and foil are offered, and
a card that comes in just one of them is recorded as that.

`riftbound.json` lists every card with its finishes and what its picture looks like; no card pictures are
included. The pictures shown when choosing are downloaded from Riot's site and cached like Scryfall's.
Promos are not in the list. For a new set, replace the file with a newer one (the phone scanner's
`tools/build-riftbound.py` makes it) and run the tests; the scanner copies it into its database by itself.
In the database and the CSV export, the `scryfall_id` column holds the printed code, such as
`OGN-007a/298`, for Riftbound cards. The recognition rules are in `riftbound_identifier.py`.

Boom Town Vision isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or
anyone officially involved in producing or managing Riot Games properties. Riot Games, and all associated
properties are trademarks or registered trademarks of Riot Games, Inc.

## Optional: send scans to Card Inventory

Off by default. When connected, every scan logged from then on is also sent to a
Card Inventory server. Scans logged earlier are not sent. Cards you pick by hand
are sent as certain matches. Automatic matches are sent with their scores, so
the server's own thresholds decide whether to add the card to stock or queue it
under **Review scans**.

1. In Card Inventory, create a device token with role `scanner` (Admin → Device tokens).
2. In the scanner, press **I**. Enter the inventory address, paste the token,
   and press **Connect**. The token is stored in the local database. For
   `https://localhost`, also choose Caddy's `root.crt` as the certificate.
   Tick or untick **Automatically add scanned cards to the inventory** at any
   time; the scanner window shows "Inventory: auto-add ON/OFF". While it is
   off, new scans stay local only and are not sent later. Scans already
   waiting are still sent.

   Or connect from a terminal (you'll be asked to paste the token):

   ```powershell
   .\.venv\Scripts\python.exe app_launcher.py --connect-inventory https://cards.example.com
   ```

   For a server at `https://localhost` with Caddy's own certificate, add
   `--inventory-ca-file path\to\caddy-root.crt`.

Each scan is sent `INVENTORY_SEND_DELAY_SECONDS` (default 30) after it is logged
or after its foil toggle. Within that window, **F** and **U** change or cancel it
before it leaves, and so does **C**, then **L**. After it has been sent, or when it was sent but no answer came back, the scanner says so; change or remove
the card in Card Inventory. If the server can't be reached, scans wait and retry
using the same key, so a card is never added twice. A card whose set isn't in
the inventory's catalog is rejected: import the set there, then run
`--retry-inventory`. `--inventory-status` shows what was sent, and
`--disconnect-inventory` turns sending off.

## Improvement data (opt-in)

On first launch the scanner asks once whether to share scan data with the
developer. Nothing is collected or sent unless you press **Y**. Change it any
time with **I** (settings); turning it off deletes anything not yet sent.

When sharing is on, each scan sends to `inventory.boomtowncards.com`:

- the flattened picture of the card the scanner cropped (only the card, as a
  JPEG of about 60 KB),
- how the card was identified and the top candidates with their scores and
  artwork checks,
- what you did next: kept it, picked another candidate (and which), skipped,
  undid, or changed the finish.

A random install number groups one computer's scans. No name, account,
inventory token, collection, or other file is sent, and the server keeps no IP
addresses. Reports wait about a minute (`FEEDBACK_SEND_DELAY_SECONDS`) so your
choice is included, and wait locally (at most 300) while offline.

The receiving side is Card Inventory's `POST /scanner/feedback`; owners and
admins download or delete the data under **Admin → Scanner feedback**.

## Tests

Run the automated tests with:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```
