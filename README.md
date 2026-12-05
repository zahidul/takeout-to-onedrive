# Takeout to OneDrive

Move a Google Photos library to Microsoft OneDrive with its dates and locations intact, starting from a Google Takeout export.

Google Takeout gives you your photos split across several zip parts, with each photo's date and location in a separate `.json` file, some photos repeated across albums and year folders, and some photos missing altogether. This tool sorts that out:

1. **Plan:** reads the Takeout, pairs every photo and video with its json, and finds duplicates and the photos Google didn't export.
2. **Download** (optional): sometimes Google Takeout doesn't fetch image files. This step fetches the missing photos from Google Photos using the data from .json file in a separate browser window after you log in.
3. **Move & Copy:** moves year-folder photos (`Photos from 2019`) into their respective albums when camera numbers or times say so, then copies everything into one flat folder per album.
4. **Fix Date:** writes each photo's date taken and location from its json into the file itself, with ExifTool.
5. **OneDrive** (optional): compares with your OneDrive Pictures folder and copies only the missing folders and files.
6. **Review:** groups the photos still in year folders by day, so you can name folders for them.

Every step has a dry run that changes nothing, writes a CSV report of every decision, and can be stopped and run again; it carries on where it stopped.

## What it never does

- Delete a photo, video or json, anywhere.
- Change, rename or move anything in the Takeout folder.
- Replace or rename a file or folder in OneDrive. Copies into OneDrive are local copies; the OneDrive app uploads them.
- Send your photos anywhere. Downloads go straight from Google to your computer, and the download browser's login and cookies are cleared when it closes.

## Quick start (recommended): the app

Runs on a Mac. The app is a page in your browser, served from your own computer by a small local server; nothing is sent anywhere.

1. Export your photos with [Google Takeout](https://takeout.google.com) (choose Google Photos) and unzip every part into one folder, for example `~/Work/GoogleTakeout/Takeout1`, `Takeout2`, …
2. Get the tool:
   ```sh
   git clone https://github.com/zahidul/takeout-to-onedrive.git
   ```
   or use **Code → Download ZIP** on GitHub and unzip it.
3. In Finder, open the `takeout-to-onedrive` folder and double-click **start.command**. If macOS says it can't check the file, right-click it, choose **Open**, then **Open** again.
4. That's all the setup. You don't need to install anything yourself: the first time, start.command looks for Python and ExifTool and uses the ones you have. Only if one is missing does it ask, then install it (with Homebrew if you have it, otherwise from python.org and exiftool.org; installing Python asks for your Mac password once). At that prompt you can also drag in your own copy instead.
5. The app opens in your browser. Keep the Terminal window open while you use it; close it (or press Ctrl+C) to stop.
6. On **Setup**:
   - Choose the Takeout folder (e.g. `~/Work/GoogleTakeout`), the result folder (e.g. `~/Work/Output`) and, if you want step 5, your OneDrive Pictures folder (e.g. `~/Library/CloudStorage/OneDrive/Pictures`).
   - Answer the two questions: download the photos Google didn't export, and compare with OneDrive.
   - If you choose to download the photos Google didn't export, the app installs its download helper by itself (shown in the **Tools** box).
7. Go through the steps in order. On each page, press **Dry run** to see what would happen (nothing changes), check it, then press **Run**. Or, once you're happy with the options on every page, press **Run all steps** on Setup: it stops only for your Google login.
8. When it's done, use **Review** to name folders for the photos left in year folders.

Everything the app decides and does is listed in `Report/` inside the result folder. Next time, just double-click start.command again; your choices are remembered.

## Command line (alternative)

The same engine, without the browser. Works on macOS, Linux and Windows. Here start.command isn't used, so you install the requirements yourself.

### Requirements (command line only)

- Python 3.9 or newer (on Windows also `pip install tzdata`).
- [ExifTool](https://exiftool.org) for step 4. On macOS: `brew install exiftool`.
- For step 2 only: Playwright. Use a separate environment:
  ```sh
  python3 -m venv ~/.takeout-onedrive/venv
  ~/.takeout-onedrive/venv/bin/pip install playwright
  ~/.takeout-onedrive/venv/bin/python -m playwright install chromium   # not needed if Google Chrome is installed on a Mac
  ```

### Running

1. Clone the repo and copy the sample settings, then edit the folders:
   ```sh
   git clone https://github.com/zahidul/takeout-to-onedrive.git
   cd takeout-to-onedrive
   cp config.example.json config.json
   ```
2. Run each step as a dry run first, check its report, then run it for real with `--run`:
   ```sh
   python3 engine.py plan config.json          # dry run: Report/Plan-files.csv
   python3 engine.py plan config.json --run    # saves the plan

   ~/.takeout-onedrive/venv/bin/python engine.py download config.json --run   # optional, see below

   python3 engine.py move config.json --run
   python3 engine.py copy config.json --run
   python3 engine.py fixdates config.json --run
   python3 engine.py onedrive config.json      # dry run first
   python3 engine.py onedrive config.json --run
   python3 engine.py review config.json        # lists the days left in year folders
   ```

The engine prints one JSON line per event (phase, progress, summary). The last line is the summary of the step.

**Downloading:** from the command line, the download step opens a browser on Google Photos and prints `{"type": "login"}`. Log in to the Google account that owns the photos, then type `start` and press Enter in the terminal. It waits 10 s for a photo and 5 min for a video, checks each file is complete, retries once, and pauses 5 s between items.

**Review:** from the command line, to group a day's photos into a new folder, add it to `review_map` in `config.json` and run review with `--run`:
```json
"review_map": { "2022-04-17": "2022 Apr Sydney trip" }
```

## Folders it makes

Inside the result folder (`dest_dir`):

| Folder | What's in it |
|---|---|
| `Output/<album>/` | Your photos and videos, one flat folder per album, dated inside. After step 5, folders already complete in OneDrive get `Same-`, folders completed by copying get `Synced-`. |
| `Report/` | Every decision and action as CSV files, plus `state.json`, which lets steps carry on. |
| `.downloads/` | Photos fetched in step 2, before step 3 copies them into Output. Delete it yourself when finished. |
| `ToCopy/<folder>/` | Only with `"od_copy": "tocopy"`: what OneDrive is missing, for you to copy. |

Report files: planning reports start with `Plan-` (written by Plan and by every dry run), action reports with `Action-` (written when a step runs).

| Plan- | Action- |
|---|---|
| `Plan-files.csv`: every Takeout file, keep / not copied / missing, and why | `Action-download-log.csv`: each download and its result |
| `Plan-flags.csv`: cases worth a look | `Action-copy-log.csv`: every copy, with its checksum |
| `Plan-left-in-place.csv`: files that aren't photos or videos | `Action-dates.csv`: where each date came from |
| `Plan-move.csv`: each year-folder photo and the album it moves to | `Action-dates-log.csv`: every file dated |
| `Plan-not-copied.csv`: files not copied, why, and the kept copy | `Action-onedrive-log.csv`: every copy into OneDrive and folder mark |
| `Plan-onedrive.csv`: every file compared with OneDrive | `Action-review-log.csv`: every file moved into a new folder |

## Settings

The app sets these from its forms; on the command line they go in `config.json`.

| Key | Values (default first) | What it does |
|---|---|---|
| `takeout_dir` | folder | Holds the unzipped Takeout parts. Never changed. |
| `dest_dir` | folder | `Output/` and `Report/` are created here. Use a new folder for a fresh start. |
| `onedrive_dir` | folder | Your OneDrive Pictures folder, for step 5. |
| `timezone` | IANA name, e.g. `Europe/London` | Where the photos were taken. Empty uses this computer's timezone. |
| `exiftool` | path | ExifTool to use. |
| `include_videos` | `true` / `false` | Photos and videos, or photos only. |
| `duplicate_rule` | `name_content` / `name_size` | Two files are the same with the same name and identical content, or the same name and size (faster). |
| `album_priority` | `true` / `false` | A photo in a named album and in "Photos from YYYY": the album keeps it, or keep both. |
| `multi_album` | `keep_all` / `keep_one` | The same photo in two albums: keep it in every album, or the first only. |
| `cross_folder_match` | `true` / `false` | Pair an album json with a year-folder photo when the date taken agrees. |
| `title_match` | `true` / `false` | Pair a json with a photo in another folder by the title inside the json. |
| `dl_photo_wait`, `dl_video_wait` | `10`, `300` | Seconds to wait for a download to start and finish. |
| `dl_retry` | `true` / `false` | Retry a failed or incomplete download once. |
| `dl_pause` | `5` | Seconds between downloads. |
| `move_mode` | `both` / `high` / `none` | Move year-folder photos into an album when they sit between album photos or close to one, only between album photos, or don't move. |
| `clash` | `copy_prefix` / `keep_bigger` | Same name already in the album, different photo: keep both with `Copy-`, or keep the bigger one. |
| `date_chain` | `full` / `name_camera` | Photos without a json: date from the file name, then the camera, then the day at 00:00; or file name and camera only. |
| `skip_zero_gps` | `true` / `false` | Google writes 0, 0 when there is no location. Skip keeps the photo's own GPS. |
| `fix_extensions` | `true` / `false` | Rename a file whose type doesn't match its extension (a PNG named .jpg). |
| `od_match` | `picture` / `size` | Already in OneDrive when the size matches Google's original (same picture), or the same name within 20 KB. |
| `od_loose` | `true` / `false` | Also look for loose files at the top of Pictures. |
| `od_copy` | `copy` / `tocopy` | Copy what's missing into OneDrive, or into `ToCopy/` for you to copy. |
| `od_mark` | `true` / `false` | Add `Same-` / `Synced-` to Output folders after step 5. |
| `review_map` | `{"day": "folder"}` | Days to move into new folders when review runs with `--run`. |

## How dates are written

Dates are written with the same ExifTool settings as the [gophix](https://github.com/zahidul/gophix) fork:

- Photos get the date taken as local time in `timezone` (`-AllDates`).
- Videos get UTC in the QuickTime header and local time with its offset in XMP and UserData (`-api QuickTimeUTC`).
- GPS is written only when the json has a real location.
- Formats ExifTool can't write inside (old MPG) get an `.xmp` sidecar.
- A random sample of dates is read back and compared with the json after the step.

## How the app works

| File | What it does |
|---|---|
| `start.command` | Mac launcher: looks for Python and ExifTool first and asks before installing either, then starts `server.py`. |
| `server.py` | Local server, Python standard library only. Listens on 127.0.0.1 (never on the network), serves `app/`, and runs the engine for the page. It answers only the page it opened, which carries a one-time key, and refuses requests from any other web address. |
| `app/index.html` | The app: forms, dry runs, progress and results. It writes `engine.py` to `~/.takeout-onedrive/` and runs it through the server. |
| `app/local.js` | Connects the page to the server. |
| `engine.py` | Does the work; also usable on its own from the command line. |

The app keeps its tools in `~/.takeout-onedrive/` (ExifTool, the download helper, downloaded installers). Delete that folder to remove them.

To use it on another system, run `python3 server.py` yourself once Python and ExifTool are installed; you're welcome to add a start script for it.

The header photo is Iguazu Falls, Brazil side.

## License

[MIT](LICENSE). ExifTool and Playwright are not included; they are downloaded from their own sources and keep their own licenses.
