# Deepdale Dog Track

A browser-based control system for a virtual greyhound race night. One organiser runs the admin console, while TVs around the Mess open the display screen.

The app uses only the Python standard library at runtime and stores event data in `data/race-night-state.json`.

## Features

- Shared login at `/`, routing admins to `/admin` and punters to `/punter`.
- Organiser/admin console at `/admin`.
- TV display at `/display`.
- Punter phone login at `/punter`.
- Choose 1–30 races. Six dogs run per race. The 60 names are shuffled without replacement for each block of ten races.
- Player registration with a default 25 Mess Coin starting balance.
- Four-digit PINs generated for each punter.
- Set a default combined stake limit in Mess Coins and override it for an individual race.
- Whole-coin bet entry against traps 1-6.
- Admin-started one-minute betting countdown with automatic betting close.
- Random race video draw as soon as the countdown expires.
- Automatic local video discovery, with winning traps saved between events.
- Video streaming with byte ranges for browser playback on the Pi.
- Tote payout calculation, split proportionally between winning backers.
- Automatic balance updates, race history, leaderboard, and final standings.
- CSV export at `/api/export/ledger.csv`.

## Update an existing Raspberry Pi

Run these commands from the Pi terminal before guests arrive. Rebuilding restarts the service and signs the organiser out. Keep the existing project folder and Docker volume.

```bash
cd ~/mess-greyhound-night
git pull --ff-only
git lfs pull
sudo docker compose up --build -d mess-race-night
sudo docker compose ps
```

Refresh open browsers after updating. Your existing event, bets, balances, results and video choices stay in the same volume. On upgrade, repeated runners from the old 30-dog list are replaced on unused cards. Cards with bets, results or a running countdown keep their existing lineups.

### Running an event

1. Open `http://PI_ADDRESS:8010/admin` and sign in with the organiser credentials. Use **Setup** in the top bar. The app checks the organiser session on the server, including for the CSV export. Sessions expire after 12 hours or a service restart.
2. Under **Dogs**, search by name and save changes individually. Renames carry over between events. A race with bets, a running countdown or a result keeps its published names.
3. Under **Video library**, preview each recording, set its actual winning trap and check the ready count. For no repeated clips, prepare at least one per race.
4. Under **Event**, use **Save settings** to change defaults. To start fresh, export the previous ledger, then choose the name, race count, starting coins, default combined limit and countdown under **Create a race night**. Confirm only when you intend to clear the current players, bets and results.
5. Use **Limits by race** to plan individual limits. In **Race control**, use **Max per punter (MC)** and **Set limit** for the current open race. For example, a 10 MC cap permits 6 MC on trap 2 and 4 MC on trap 5. A cap cannot be reduced below a punter’s total already staked. Future races use their own setting or the default.
6. Add punters and pass out their numbers and PINs. Phones use `http://PI_ADDRESS:8010/`. Start the countdown when ready. The draw runs at zero. After the recording finishes, declare the result and move to the next race. Select **Final Leaderboard** at the end.

### Fire TV

Use `http://PI_ADDRESS:8010/display` in the TV browser. The screen adapts to the visible browser area, with a 2.5% margin. If the TV crops the ticker or edges, open `/display?safe=5` for a 5% margin on each side. Use `?safe=0` to fill the viewport. The accepted range is 0–8. The TV page is designed for landscape. The video keeps its original aspect ratio so black bars may appear.

## Rehearsing before the night

The rehearsal runs a second copy of the app on **8011**. It stores temporary test accounts, reads clips from the same read-only folder and uses synthetic winning traps. It has no live event volume. Start it only on a trusted network, outside the event. Its test endpoint grants organiser access to the disposable event. Each run replaces only that temporary event.

On the Pi, start the test service and check resource usage.

```bash
cd ~/mess-greyhound-night
sudo docker compose --profile rehearsal up --build -d rehearsal
sudo docker stats
```

Press Ctrl+C to exit the stats view. On a laptop on the venue network, run the driver from the updated repository with Python 3.10 or later. Substitute the Pi’s current wired IP address.

```powershell
Set-Location 'G:\GitHub\mess-greyhound-night'
python rehearsal.py http://192.168.1.189:8011 --punters 25 --tvs 2 --races 3
```

Increase to 50, 75 and 100 phones if each step passes. Use `--races 10` to check the full ledger at your proposed peak. The driver supports 1–200 phones, 1–8 simulated TV downloads and 1–10 accelerated races. One simulated organiser and the phones and TV pages refresh every second. Each punter stakes twice, including a burst of bets over one second near the end of the ten-second countdown. The driver fetches each selected clip in full per simulated TV and checks the bets, payouts and individual balances.

**PASS** requires the expected bets and balances, complete downloads, no request failures and a 95th percentile response time of at most one second for every non-video request type. **SLOW** means a latency check failed. **FAIL** indicates an error. The p95 figure is the time within which 95% of those requests completed.

A single laptop cannot reproduce dozens of Wi-Fi radios, and downloading a video does not test decoding. Also play a complete recording on each actual TV using the live app during a practice event. The automated rehearsal may move on before the video finishes playing. Repeat the peak run on the venue network and allow headroom. A conservative starting point is 70% of the highest repeatably passing number of simultaneous phones, subject to the real TV and Wi-Fi checks.

Stop the rehearsal afterwards. This leaves the live service on port 8010 running.

```bash
sudo docker compose --profile rehearsal stop rehearsal
```

## Run Locally

Start the server:

```powershell
.\start.ps1
```

Open the login page:

```text
http://127.0.0.1:8000/
```

Open the TV display:

```text
http://127.0.0.1:8000/display
```

Open the punter phone login:

```text
http://127.0.0.1:8000/punter
```

Optional environment variables:

```text
RACE_HOST=127.0.0.1
RACE_PORT=8000
RACE_ADMIN_NUMBER=0
RACE_ADMIN_PIN=0000
```

## Race Videos

Place local recordings in `static/videos/`. MP4, M4V, WebM, and OGV files appear automatically in the admin **Video Library**, including files added while the server is running.

Select the real winning trap next to each recording once. The app does not infer winners from the filenames or footage. Those settings survive restarts, container rebuilds, and **Create event**. Creating a new event clears players, bets and results.

Only entries marked **Ready** enter the random draw. Missing files, incomplete Git LFS downloads, and recordings without a winning trap are excluded. Countdown cannot start until at least one recording is ready. Removing a local entry keeps it excluded from automatic discovery; use **Add Video** with its source to restore it.

Video files stored on GitHub use Git LFS. After pulling the application on the Pi, download the actual recordings:

```bash
git lfs pull
```

The source link beside each recording opens it directly for checking. Local sources look like:

```text
/videos/race_01.mp4
```

The **Add Video** form also accepts direct HTTP(S) video URLs, or updates the title and winner of an existing local entry without duplicating it. The browser must support the recording's video codec; changing the filename to `.mp4` does not convert the codec.

The TV player autoplays muted, has playback controls, and displays a retry button if playback fails. A retry keeps the same selected recording. For an older race that drew a blank demo entry, configure the real library and click **Draw Video** to recover that race without clearing bets.

Betting can stay open while the organiser takes bets. When the organiser presses **Start Countdown**, the one-minute timer begins; at zero the app closes betting and randomly draws a race video. The app avoids reusing videos until the library has been exhausted.

## Punter Login

The default login page is `/`. Admins log in with the configured admin number and PIN, then the app redirects to `/admin`. By default the admin number is `0` and the admin PIN is `0000`; change them with `RACE_ADMIN_NUMBER` and `RACE_ADMIN_PIN`.

Before guests join, put a private numeric `RACE_ADMIN_PIN` in a local `.env` file beside `docker-compose.yml` and recreate the live service. Use up to 12 digits. Do not commit the file. The server uses HTTP on the local network. Keep the event on a trusted LAN and avoid forwarding either port to the internet.

Each player has a punter number and a generated PIN. The player table does not keep the PIN visible, but the admin sees it briefly when adding a punter or resetting their PIN. Give those two values to the punter so they can log in from their phone at `/punter`.

The admin can reset a player's PIN from the same table. Phone bets are accepted only while the current race is open, and the server checks the punter number, PIN, available balance, selected trap, stake, and the configured per-race maximum before recording the bet. Bets can be spread across dogs, but their combined stake for that race cannot exceed the maximum.

## Tote Payouts

Stakes are deducted as bets are recorded. When the result is declared, the whole race pool is shared between winning bets in proportion to their stakes.

Because Mess Coins are whole numbers, any remainder is distributed one coin at a time to the winning bets with the largest fractional remainder. If nobody backs the winning trap, the race pool is marked as unclaimed.

## Run In Docker

Build and start:

```bash
docker compose up --build -d
```

Then open:

```text
http://localhost:8010/admin
http://localhost:8010/display
```

The Compose setup is suitable for a Raspberry Pi running Docker. It keeps event state in the named Docker volume `race-night-data`, so players, balances, bets, results, and the current race survive container rebuilds.

For local race videos, create `static/videos/` beside `docker-compose.yml` and copy your files into it, or run `git lfs pull` to download tracked recordings. The folder is mounted read-only into the container. Files are discovered automatically; set each winning trap once in the admin Video Library. Configuration is kept in the persistent `race-night-data` volume.

From another device on the same network, replace `localhost` with the Pi address:

```text
http://RASPBERRY_PI_IP:8010/
http://RASPBERRY_PI_IP:8010/display
```

## API

Useful endpoints:

```text
GET  /api/health
GET  /api/state
GET  /api/admin/state
GET  /api/export/ledger.csv
POST /api/login
POST /api/logout
POST /api/dogs/rename
POST /api/races/limit
POST /api/event/update
POST /api/players/add
POST /api/players/reset-pin
POST /api/bets/place
POST /api/punter/login
POST /api/punter/state
POST /api/punter/bet
POST /api/races/start-countdown
POST /api/races/close
POST /api/races/draw-video
POST /api/races/record-result
POST /api/races/advance
POST /api/event/finalise
POST /api/event/reset
```
