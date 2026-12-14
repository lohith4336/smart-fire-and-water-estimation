# FireSense

FireSense is an incident-reporting prototype for India. A citizen can share a location, an optional photo or video, and optional contact details. The app adds the report to the dashboard of the nearest approved station by straight-line distance.

For an emergency in India, call [**112**](https://www.mha.gov.in/emergency-response-support-system-erss) or the [fire service on **101**](https://wbfes.gov.in/fire_faq) from a safe place. Submitting a FireSense report does not notify emergency services or confirm dispatch. The homepage includes [evacuation guidance from India's fire services directorate](https://dgfscdhg.gov.in/survival-guide-case-fire).

## Try the hosted app

1. Open [FireSense](https://smart-fire-and-water-estimation.onrender.com/) and choose **Station login → Register a station**. Use sample details for testing.
2. Sign in and choose **Send a practice report**. Pin a test location, optionally add a photo and submit. Open **View practice reports** to see the result.
3. Select the report, fill in the station assessment and save. Private practice reports stay with the signed-in station and are labelled separately. A practice station cannot receive public reports.

For public reporting, a service administrator must verify the station's identity and location and approve it using the CLI below. Confirm persistent storage and backups before collecting real data. Without a persistent disk the station, attachments and reports may disappear on restart.

## Start on Windows

1. Open the `FireSense` folder and double-click **Start FireSense.cmd**. The launcher checks the packages and opens the local app. Keep the terminal open.
2. The default address is [http://127.0.0.1:5000](http://127.0.0.1:5000). If another server is running, use the address printed by the launcher.
3. Choose **Station login** → **Register a station**. Enter a unique station name and a password with at least 12 characters. Choose **Use my location** at the station, drag the pin or enter coordinates. Register and sign in with the same station name and password.
4. Return to **Report a fire** and use a simulated incident. Pin a location, optionally add a landmark, photo, video or contact details, and choose **Submit fire report**. A photo or clip attaches automatically. Review it or choose **Remove**. The app uploads it once on submission. An approved station must exist before a public report can be received.
5. Sign in through **Station login** to check the report, set its priority and status, save notes and export a PDF. Press **Ctrl+C** in the server window to stop FireSense. Restarting keeps the stations and reports.

From the VS Code PowerShell terminal in `FireSense-source` you can also run

```powershell
.\FireSense\start_local.ps1 -OpenBrowser
```

If you already opened the inner `FireSense` folder, run `.\start_local.ps1 -OpenBrowser`. If an older server is running, stop it, restart the app and refresh with Ctrl+F5. Use the sun or moon button in the header to change themes. Your browser remembers the choice.

**Use synthetic reports for testing.** The loopback development server approves new registrations immediately. Keep it private. Render and other deployments with `APP_ENV=production` require station approval.

### Windows PC, Android, iPhone and MacBook views

Open [the offline viewer](previews/index.html) in a browser to compare the four layouts. Use the page menu and theme button to see all 32 screenshots. Phone previews scroll inside the frame. The gallery shows sample data and works without starting Flask.

The app chooses a layout automatically. Wide windows keep the location and report details side by side. Narrow windows stack them. Phones have larger controls, space for screen cutouts and landscape support. The Windows launcher serves only this PC by default. To use the live app on another device, open a trusted HTTPS deployment on that device. The PC’s loopback address only works on the PC.

### Incident folders and live updates

The dashboard uses a station-specific event stream with a three-second polling fallback. New reports within 75 metres of an open incident's first pin and within two hours of its first report join the same folder at that station. Older records keep separate folders. A resolved folder cannot accept more reports. Grouping is approximate. Choose **Move this report to a new incident** to correct a false match.

The sidebar and map group related reports. Open a folder to switch between witness reports. Each keeps its own media, contact details, notes, priority and status. The overview counts reports and distinct incidents separately. Fire size, expected spread and staffing entries are shared across the folder. Enter the staff-assessed requirement and assigned firefighters to calculate the remaining gap. No dispatch request is sent.

The [local vision model](vision/README.md) estimates visible flame area in a frame and compares sampled video frames. A report is accepted even if the model cannot classify it. Treat the results as experimental. They cannot determine physical fire size, predict actual spread, or prescribe staffing.

### Equipment and water plan

Use **Report details → Station assessment** for the incident commander's plan. No equipment or water values come from the photo, priority or apparent flame size. A missing value remains pending. Zero is an explicit entry.

- Portable extinguishers equal the number of positions multiplied by the approved units per position. Record the type and rating separately.
- Only **Approved by command** enables water calculations. Base litres equal the total flow in litres per minute times the duration in minutes. The app adds 10% of base litres, rounded up to the next whole litre. This is a project planning allowance and cannot establish a safe or sufficient supply.
- The load count is total litres divided by usable litres per truck, rounded up. The plan shows the greater of this count and the commander's minimum truck count. This assumes equal capacities, one load per vehicle and no refills. When water is excluded or unconfirmed, only a manually entered truck count is shown.
- Saving updates the entire incident folder. A newly separated report starts with a blank plan. Check all results against local procedures and current conditions. No dispatch is initiated.

### Driving directions

**Google Maps directions** opens a driving route from the registered station to the selected report. Google chooses its own route. For optional distance comparison, set the server environment variable `GOOGLE_ROUTES_API_KEY` to a key with the Google Routes API enabled, then restart. Keep the key off the client and out of version control. **Compare driving distances** sends the two locations to Google on demand and displays the shortest returned distance and instructions. The [shorter-distance option](https://developers.google.com/maps/documentation/routes/shorter-distance-routes) may return only one route. Navigation may recalculate, and normal driving directions do not account for apparatus clearance.

### Go Live preview

VS Code Live Server can preview `static/index.html` and the other HTML files with their styles, scripts and icons. Restart Live Server after changing the workspace settings. Use the Flask address for sign-in, attachment checks, database access and reports. The preview link assumes port 5000. If your launcher shows a different port, use its address. Keep Live Server restricted to the `static` folder so it does not serve private files.

Map tiles need internet access. If they are unavailable, use GPS or enter coordinates. Camera and GPS access require browser permission and localhost, 127.0.0.1 or HTTPS. The app also accepts file uploads.

## GitHub and private data

The [source repository](https://github.com/lohith4336/smart-fire-and-water-estimation) contains the app, licensed dependencies, vision model, tests, and deployment settings. Run Git commands in the directory containing `app.py`. Keep the virtual environment, training datasets and runtime data out of version control.

Keep your original `database.db`, incident uploads, and `.env` in a private backup. If Git already tracks the database or secret, remove them from the Git index and rotate any exposed signing key. Removing files from the latest commit leaves earlier copies in Git history.

## Manual setup

Use Python 3.12. The Windows launcher checks the per-user Python 3.12 installation, uv, the Windows Python launcher and Python on PATH when creating the virtual environment. On macOS or Linux, run the following in the project folder.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

1. Open `http://localhost:5000/register`.
2. Create a test station with a password of at least 12 characters and choose a location.
3. Open `http://localhost:5000/` to submit a synthetic report. Use GPS, pick a map point, or enter coordinates. You can submit without a photo or video.
4. Open `http://localhost:5000/login` to review the report, change its status and priority, save notes, and export a PDF.

Local state and the local signing key are created in `data/`. The app serves all four HTML pages through Flask. Map tiles use OpenStreetMap. Checking weather shares rounded coordinates with Open-Meteo, and opening directions shares the coordinates with Google Maps.

## Redeploy on Render

Back up current service data before replacing files or changing the disk. Use the persistent disk for any deployment that needs to retain reports.

### New Render Blueprint

Push the source to GitHub and create a **New → Blueprint** on Render from that repository. The included `render.yaml` configures a Starter web service, a 1 GB persistent disk at `/var/data`, and a generated `JWT_SECRET_KEY`. Starter and disk storage are paid Render resources.

### Existing Render web service

For an existing service connected directly to GitHub, set these values in its dashboard. A checked-in Blueprint does not automatically change settings for an independently configured service.

| Setting | Value |
| --- | --- |
| Build command | `pip install -r requirements.txt` |
| Start command | `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 16 --timeout 120 --no-control-socket` |
| Health check path | `/api/health` |
| Persistent disk mount | `/var/data` |
| `DATA_DIR` | `/var/data` |
| `PYTHON_VERSION` | `3.12.14` |
| `JWT_SECRET_KEY` | A new private random value, at least 32 bytes |
| `TRUST_PROXY` | `1` on the Render service, which is behind its managed reverse proxy |

Check [the health endpoint](https://smart-fire-and-water-estimation.onrender.com/api/health) for status `ok` and the first 12 characters of the deployed commit in `version`. The repository includes a Python 3.12 version file and Gunicorn defaults for services using the shorter start command. On Render a missing JWT key is generated privately inside the data directory. Set a durable secret through Render to preserve sessions. One worker with 16 threads allows ten dashboards to stream events, leaving threads for other requests. Further dashboards use polling. Request limits reset on restart. [Render only preserves data on a mounted persistent disk](https://render.com/docs/disks).

## Restore older data privately

1. Back up the old SQLite database before touching it. If the service is running, use a SQLite backup or stop writes before copying. For an existing Render service, back up both the database and the old `static/uploads` disk before changing the mount. The old configuration did not keep the database on its persistent disk.
2. With the target service stopped or writes disabled, place your backed-up `database.db` in `DATA_DIR` before startup. Locally that is `data/database.db`. On a persistent Render deployment it is `/var/data/database.db`. Keep any old media files in the private `DATA_DIR/uploads/` folder with their original names. Old attachments are available as authenticated downloads when their files are present.
3. Start the app to apply the schema updates. Existing reports and their status history are retained. Priority starts as **Unreviewed** because the previous version estimated severity from image colours. The dashboard does not expose those old estimates.
4. Review new and legacy stations and approve the ones you trust. Approval prompts for a fresh station password and invalidates old sessions. Run these commands in the target environment with the same `DATA_DIR` and production variables as the web process.

```bash
python -m flask --app app list-stations
python -m flask --app app approve-station STATION_ID
python -m flask --app app list-orphan-reports
```

If you know which approved station should receive an orphan report, run `python -m flask --app app assign-orphan-report REPORT_ID STATION_ID`. The app preserves records and cannot recover attachments absent from your backups.

Photos are converted to JPEG and stripped of embedded metadata on upload. Videos are stored as supplied in the approved formats and can still contain metadata. Station users can view reports and attachments assigned to their station. Plan who has access to the database and how long to retain incident information before collecting real reports.

## Tests

Run `python -m unittest discover -s tests -v` inside the environment where dependencies are installed. Tests use a temporary database and synthetic attachments.

Optional end-to-end checks use Chrome and Playwright WebKit. With Chrome installed, run `python -m pip install playwright`, `python -m playwright install webkit` and `python tests/browser_smoke.py`. The checks use an isolated local server, synthetic camera and test stations.

The app accepts JPEG, HEIC, HEIF, PNG, WebP and GIF photos up to 15 MB and 24 megapixels after browser resizing, and MP4, WebM, MOV and AVI videos up to 40 MB. Browser playback depends on the codec. Use the attachment download link if a stored video cannot play in the dashboard.

Leaflet 1.9.4, Chart.js 4.5.1 and DM Sans (Latin variable font via Fontsource) are bundled in `static/vendor/` with their upstream licenses. The core interface loads its scripts and font from the local server.
