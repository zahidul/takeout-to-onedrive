# Takeout to OneDrive

Move a Google Photos library to Microsoft OneDrive with its dates and locations intact, starting from a Google Takeout export.

Google Takeout splits your photos across several zip parts, keeps each photo's date and location in a separate `.json` file, repeats photos across albums and year folders, and sometimes leaves photos out. This tool sorts that out:

1. **Plan:** pairs every photo and video with its json, and finds duplicates, files that need a decision and photos that need downloading.
2. **Download** (optional): fetches the photos Google Takeout left out, using the link in their json, after you log in.
3. **Move & Copy:** moves year-folder photos (`Photos from 2019`) into their albums when camera numbers or times match, then copies everything into one folder per album.
4. **Fix Date:** writes each photo's date taken and location into the file itself, with ExifTool.
5. **OneDrive** (optional): copies only the folders and files your OneDrive Pictures folder is missing.
6. **Review:** groups the photos left in year folders by day, so you can name folders for them.

Every step has a dry run that changes nothing, lists every decision in a report, and can be stopped and run again.

## What it never does

- Delete a photo, video or json, anywhere.
- Change anything in the Takeout folder.
- Replace or rename anything in OneDrive. It copies files into your local OneDrive folder; the OneDrive app uploads them.
- Send your photos anywhere. It runs on your Mac only.

## Quick start (recommended): the app

For Mac.

1. Export your photos with [Google Takeout](https://takeout.google.com) (choose Google Photos) and unzip every part into one folder, for example `~/Work/GoogleTakeout`.
2. Get the tool, or use **Code → Download ZIP**:
   ```sh
   git clone https://github.com/zahidul/takeout-to-onedrive.git
   ```
3. Double-click **start.command** in that folder (if macOS blocks it: right-click → **Open**). It uses the Python and ExifTool you have, asks before installing anything missing, and opens the app in your browser. Keep its Terminal window open.
4. On **Setup**, choose your folders, answer the two questions and press **Review Photos**. Nothing changes yet.
5. On **Plan**, check the plan, then choose **Review all options** (step by step) or **Run all steps**.
6. When it's finished, follow **When you're done** in the app's Guide (also below).

## When you're done

1. **Check a few albums:** open some folders in `Output` and check the photos and their dates.
2. **Look at what needs you:** `Plan-NoAction.csv` and `Plan-ToCheck.csv` list files left alone or worth a look; `Logs-Download.csv` and `Logs-FixDate.csv` list downloads and dates that failed.
3. **OneDrive:** wait until the OneDrive app finishes uploading, then check a few albums on onedrive.com. `Same-` folders were already complete, `Synced-` were completed by copying, folders without a prefix need your attention.
4. **Close the app:** close the browser tab, then press Ctrl+C in the Terminal window or close it. Next time, double-click start.command again.
5. **Tidy up when you're happy:** the app never deletes anything. You can delete `.downloads`, the Takeout folder and its zips, and `Output` once everything is in OneDrive. Keep `Report` as your record; delete `~/.takeout-onedrive` (the app's tools) if you won't use it again.
6. **Google Photos last:** delete photos from Google Photos only after you've checked them in OneDrive. The app never touches Google Photos.

## What it makes

Inside the result folder:

| Folder | What's in it |
|---|---|
| `Output/<album>/` | Your photos and videos, one folder per album, dated. |
| `Report/` | `Plan-` reports (what will happen, rewritten on each plan or dry run), `Logs-` (what was done), and `state.json`, the only file the app reads back. |
| `.downloads/` | Photos fetched in step 2, before they're copied into Output. |
| `ToCopy/<folder>/` | Only if you choose to copy into OneDrive yourself. |

| Plan- reports | Logs- |
|---|---|
| `Plan-files`: every Takeout file and what happens to it | `Logs-Download`: each download and its result |
| `Plan-ToCheck`: cases worth a look | `Logs-MoveCopy`: every copy, with its checksum |
| `Plan-NoAction`: files that aren't photos or videos, left alone | `Logs-FixDate`: each file dated and where its date came from |
| `Plan-ChecktoMove`: each year-folder photo and the album it matches | `Logs-OneDrive`: every copy into OneDrive and folder mark |
| `Plan-Duplicate`: files not copied, why, and the kept copy | `Logs-Review`: every file moved into a new folder |
| `Plan-onedrive`: every file compared with OneDrive | |

## Command line (alternative)

The same engine without the app, on macOS, Linux or Windows. Install the requirements yourself:

- Python 3.9 or newer (on Windows also `pip install tzdata`), and [ExifTool](https://exiftool.org).
- For step 2 only, Playwright in its own environment:
  ```sh
  python3 -m venv ~/.takeout-onedrive/venv
  ~/.takeout-onedrive/venv/bin/pip install playwright
  ~/.takeout-onedrive/venv/bin/python -m playwright install chromium   # not needed if Google Chrome is installed
  ```

Copy the sample settings, edit the folders, then run each step: first without `--run` (a dry run), then with it.

```sh
cp config.example.json config.json
python3 engine.py plan config.json --run
~/.takeout-onedrive/venv/bin/python engine.py download config.json --run   # optional
python3 engine.py move config.json --run
python3 engine.py copy config.json --run
python3 engine.py fixdates config.json --run
python3 engine.py onedrive config.json --run                               # optional
python3 engine.py review config.json
```

- The engine prints one JSON line per event; the last line is the step's summary.
- **Download:** log in to Google in the browser it opens, then type `start` and press Enter.
- **Review:** add days to `review_map` in `config.json`, such as `{"2022-04-17": "2022 Apr Sydney trip"}`, and run review with `--run`.
- If you change a plan setting after saving the plan, the other steps refuse to run until you run `plan --run` again. Once files are copied into Output, the plan isn't replaced: use a new `dest_dir` to start again.

### config.json settings

The app sets these from its pages. Defaults are listed first.

| Key | Values | What it does |
|---|---|---|
| `takeout_dir`, `dest_dir`, `onedrive_dir` | folders | The Takeout, the result folder, your OneDrive Pictures folder. |
| `timezone` | e.g. `Europe/London` | Where the photos were taken. Empty uses this computer's timezone. |
| `exiftool` | path | ExifTool to use. |
| `include_videos` | `true` / `false` | Photos and videos, or photos only. |
| `duplicate_rule` | `name_content` / `name_size` | Same name and identical content, or same name and size. |
| `album_priority` | `true` / `false` | A photo in an album and in "Photos from YYYY": the album keeps it, or keep both. |
| `multi_album` | `keep_all` / `keep_one` | The same photo in two albums: keep it in each, or the first only. |
| `cross_folder_match`, `title_match` | `true` / `false` | Pair an album json with a year-folder photo by date taken; pair by the title inside the json. |
| `dl_photo_wait`, `dl_video_wait`, `dl_pause` | `10`, `300`, `5` | Seconds to wait for a photo, a video, and between downloads. |
| `dl_retry` | `true` / `false` | Retry a failed download once. |
| `move_mode` | `both` / `high` / `none` | Move year-folder photos that sit between album photos or close to one, only between, or don't move. |
| `clash` | `copy_prefix` / `keep_bigger` | Same name, different photo: keep both with `Copy-`, or the bigger one. |
| `date_chain` | `full` / `name_camera` | No json: date from the name, then the camera, then the day at 00:00; or name and camera only. |
| `skip_zero_gps`, `fix_extensions` | `true` / `false` | Skip Google's 0, 0 location; fix wrong file extensions. |
| `od_match` | `picture` / `size` | In OneDrive when it's the same picture as Google's original, or the same name within 20 KB. |
| `od_loose`, `od_mark` | `true` / `false` | Also check loose files in Pictures; mark Output folders `Same-` / `Synced-`. |
| `od_copy` | `copy` / `tocopy` | Copy into OneDrive, or into `ToCopy/` for you. |
| `review_map` | `{"day": "folder"}` | Days to move into new folders. |

## How it works

| File | What it does |
|---|---|
| `start.command` | Finds or installs Python and ExifTool, then starts `server.py`. |
| `server.py` | Local server on 127.0.0.1 only, Python standard library. Serves the app and runs the engine; answers only the page it opened. |
| `app/` | The app page (`index.html`) and its link to the server (`local.js`). |
| `engine.py` | Does the work; also runs on its own from the command line. |

Dates are written with the same ExifTool settings as the [gophix](https://github.com/zahidul/gophix) fork: photos get local time, videos get UTC in the QuickTime header and local time with its offset elsewhere, GPS only when the json has a real location, and an `.xmp` sidecar for formats ExifTool can't write inside.

On another system, install Python and ExifTool and run `python3 server.py`; you're welcome to add a start script for it.

The header photo is Iguazu Falls, Brazil side.

## License

[MIT](LICENSE). ExifTool and Playwright are not included; they're downloaded from their own sources and keep their own licenses.
