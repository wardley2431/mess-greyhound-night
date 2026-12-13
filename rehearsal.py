"""Deepdale race rehearsal. Serve in the isolated Compose service. Drive from a laptop."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import math
from pathlib import Path
import tempfile
import threading
import time
from urllib.parse import urlsplit


def serve(host, port):
    import server

    class Rehearsal(server.RaceNightHandler):
        # A separate cookie name also keeps the live admin signed in on the same host.
        session_name = "deepdale_practice"

        def do_POST(self):
            if self.path != "/api/rehearsal":
                return super().do_POST()
            try:
                config = self.read_json()
                count = server.bounded_int(config.get("punters"), "Punters", minimum=1, maximum=200)
                races = server.bounded_int(config.get("races"), "Races", minimum=1, maximum=10)
                state = server.new_event_state(event_name="Rehearsal only", race_count=races,
                                               max_race_stake=2, betting_countdown_seconds=10)
                # Synthetic results exercise settlement without reading the real event's winners.
                for i, video in enumerate(state["videoLibrary"]):
                    video["winningTrap"] = 1 + i % 6
                if not any(server.video_problem(v) is None for v in state["videoLibrary"]):
                    raise server.ApiError("No playable local files. Check static/videos and Git LFS.")
                for i in range(count):
                    server.add_player(state, {"name": f"Test {i + 1}"})
                with server.STATE_LOCK:
                    server.save_state_unlocked(state)
                self.send_json({"rehearsal": True, "players": state["players"]}, cookie=self.login_cookie())
            except (server.ApiError, ValueError) as exc:
                self.send_json({"error": str(exc)}, status=400)

    with tempfile.TemporaryDirectory(prefix="deepdale-practice-") as directory:
        server.DATA_DIR = Path(directory)
        server.STATE_FILE = server.DATA_DIR / "test.json"
        with server.RaceServer((host, port), Rehearsal) as httpd:
            print(f"Rehearsal only on {host}:{port}. Using temporary data.", flush=True)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass


class Run:
    def __init__(self, url):
        self.url = urlsplit(url)
        if self.url.scheme != "http" or not self.url.hostname or self.url.path not in ("", "/"):
            raise ValueError("Give the rehearsal URL, for example http://192.168.1.189:8011")
        self.cookie = ""
        self.times = defaultdict(list)
        self.lock = threading.Lock()
        self.local = threading.local()
        self.connections = []

    def request(self, path, data=None, *, metric="", admin=False):
        start = time.monotonic()
        if not hasattr(self.local, "connection"):
            self.local.connection = http.client.HTTPConnection(self.url.hostname, self.url.port, timeout=15)
            with self.lock:
                self.connections.append(self.local.connection)
        con = self.local.connection
        try:
            headers = {"Content-Type": "application/json"}
            if admin:
                headers["Cookie"] = self.cookie
            if metric == "video":
                if not path.startswith("/videos/"):
                    raise RuntimeError("Expected a local rehearsal recording")
                headers["Range"] = "bytes=0-"
            con.request("GET" if data is None else "POST", path,
                        None if data is None else json.dumps(data), headers)
            response = con.getresponse()
            if metric == "video":
                if response.status != 206:
                    raise RuntimeError(f"Video download failed ({response.status})")
                size = 0
                while chunk := response.read(65536):
                    size += len(chunk)
                if not size or size != int(response.getheader("Content-Length")):
                    raise RuntimeError("Incomplete video")
                result = size
            else:
                body = response.read()
                if path == "/api/rehearsal" and response.status == 404:
                    raise RuntimeError("This is not the isolated rehearsal service. Use port 8011.")
                result = json.loads(body)
                if response.status != 200:
                    raise RuntimeError(f"{path}: {result.get('error', response.status)}")
                if path == "/api/rehearsal":
                    self.cookie = response.getheader("Set-Cookie", "").split(";")[0]
                    if not result.get("rehearsal") or not self.cookie.startswith("deepdale_practice="):
                        raise RuntimeError("Missing rehearsal marker. Stopping.")
            if metric:
                with self.lock:
                    self.times[metric].append(time.monotonic() - start)
            return result
        except (OSError, http.client.HTTPException) as exc:
            raise RuntimeError(f"{metric or 'setup'} failed at {path}: {exc}") from exc

    def admin(self, action, number):
        return self.request(f"/api/races/{action}", {"raceNumber": number}, admin=True, metric="control")

    def report(self):
        ok = True
        for what, times in sorted(self.times.items()):
            p95 = sorted(times)[math.ceil(len(times) * .95) - 1]
            print(f"{what:10} {len(times):5} requests   p95 {p95 * 1000:6.0f} ms   "
                  f"slowest {max(times) * 1000:6.0f} ms")
            if what != "video" and p95 > 1:
                ok = False
        return ok

    def check_result(self, result, number, players):
        race = result["currentRace"]
        expected = Counter((p["id"], 1 + (i + shift) % 6, 1)
                           for i, p in enumerate(players) for shift in (0, 1))
        actual = Counter((b["playerId"], b["trap"], b["stake"]) for b in race["bets"])
        if race["raceNumber"] != number or actual != expected:
            raise RuntimeError("Missing, duplicated or incorrect bets")
        wins = Counter(b["playerId"] for b in race["bets"] if b["trap"] == race["winningTrap"])
        payouts = {p["playerId"]: p["amount"] for p in race["payouts"]}
        if set(wins) != set(payouts) or sum(payouts.values()) + race["unclaimedPool"] != len(players) * 2:
            raise RuntimeError("Payouts do not reconcile")
        if wins and (race["unclaimedPool"] or max(payouts.values()) - min(payouts.values()) > 1):
            raise RuntimeError("Unequal returns for equal stakes")
        balances = {player["id"]: player["balance"] for player in result["players"]}
        for p in players:
            p["balance"] += payouts.get(p["id"], 0) - 2
            if p["balance"] != balances[p["id"]]:
                raise RuntimeError("Incorrect balance")

    def run(self, count, tvs, races):
        # Only the rehearsal subclass implements this route. Never call event/reset.
        players = self.request("/api/rehearsal", {"punters": count, "races": races})["players"]
        users = [{"reference": p["reference"], "pin": p["pin"]} for p in players]
        print(f"Rehearsing {count} phones, {tvs} TVs and one organiser over {races} races", flush=True)
        stop = threading.Event()

        def phone(i):
            time.sleep(i / count * 2)
            data = users[i]
            self.request("/api/login", data, metric="login")
            while not stop.wait(1):
                self.request("/api/punter/state", data, metric="phone")

        def screen(is_admin):
            while not stop.is_set():
                path = "/api/admin/state" if is_admin else "/api/state"
                self.request(path, admin=is_admin, metric="admin" if is_admin else "display")
                stop.wait(1)

        def bet(i, n, shift, when):
            time.sleep(max(0, when - time.monotonic()))
            self.request("/api/punter/bet", {**users[i], "raceNumber": n,
                         "trap": 1 + (i + shift) % 6, "stake": 1}, metric="burst" if shift else "bet")

        with ThreadPoolExecutor(max_workers=count + tvs + 1) as poll, \
                ThreadPoolExecutor(max_workers=count + tvs) as actions:
            tasks = [poll.submit(phone, i) for i in range(count)]
            tasks.extend(poll.submit(screen, i == 0) for i in range(tvs + 1))
            try:
                time.sleep(3)
                for n in range(1, races + 1):
                    for t in tasks:
                        if t.done():
                            t.result()
                    self.admin("start-countdown", n)
                    start = time.monotonic()
                    for shift, delay, spread in [(0, 0, 3), (1, 6, 1)]:
                        jobs = [actions.submit(bet, i, n, shift, start + delay + spread * i / count)
                                for i in range(count)]
                        for job in jobs:
                            job.result()
                    time.sleep(max(0, start + 10.2 - time.monotonic()))
                    race = self.request("/api/state")["currentRace"]
                    if race["status"] != "video":
                        raise RuntimeError("Timer failed to start a recording")
                    streams = [actions.submit(self.request, race["selectedVideo"]["source"], metric="video")
                               for _ in range(tvs)]
                    downloaded = sum(job.result() for job in streams)
                    result = self.admin("record-result", n)
                    self.check_result(result, n, players)
                    print(f"Race {n} reconciled. {count * 2} bets, {downloaded / 1e6:.1f} MB to TVs.", flush=True)
                    if n < races:
                        self.admin("advance", n)
            finally:
                stop.set()
            for t in tasks:
                t.result()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="Rehearsal URL on port 8011, or 'serve' for Docker")
    parser.add_argument("--punters", type=int, default=25)
    parser.add_argument("--tvs", type=int, default=2)
    parser.add_argument("--races", type=int, default=3)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8011)
    args = parser.parse_args()
    if args.target == "serve":
        serve(args.host, args.port)
        return
    if not (1 <= args.punters <= 200 and 1 <= args.tvs <= 8 and 1 <= args.races <= 10):
        parser.error("Use 1-200 punters, 1-8 TVs and 1-10 races")
    run = Run(args.target)
    try:
        run.run(args.punters, args.tvs, args.races)
    except (RuntimeError, OSError, ValueError, http.client.HTTPException, KeyError) as exc:
        run.report()
        raise SystemExit(f"FAIL: {exc}") from exc
    finally:
        for con in run.connections:
            con.close()
    if not run.report():
        raise SystemExit("SLOW: some non-video p95 times exceeded 1 second. Try fewer punters.")
    print("PASS: all bets, payouts and balances verified. Check playback on the real TVs too.")


if __name__ == "__main__":
    main()
