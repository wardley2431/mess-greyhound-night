import copy
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import rehearsal
import server


class ProgrammeTests(unittest.TestCase):
    def test_each_block_draws_without_replacement(self):
        self.assertEqual(len(server.DOGS), 60)
        for n in (1, 7, 10, 11, 12, 20, 21, 30):
            cards = server.build_lineups(n, seed=12)
            self.assertEqual(len(cards), n)
            self.assertEqual(cards, server.build_lineups(n, seed=12))
            for i in range(0, n, 10):
                dogs = [dog for card in cards[i:i + 10] for dog in card]
                self.assertEqual(len({dog["name"].casefold() for dog in dogs}), len(dogs))
                self.assertEqual(len({dog["dogId"] for dog in dogs}), len(dogs))
            if n >= 20:
                self.assertNotEqual(cards[0], cards[10])

    def test_new_event_and_renamed_dog(self):
        state = server.new_event_state(seed=1)
        dog = state["races"][0]["lineup"][0]
        original = dog["name"]
        server.rename_dog(state, {"dogId": dog["dogId"], "name": " Parade   Dash "})
        self.assertEqual(dog["name"], "Parade Dash")
        self.assertEqual(server.DOGS[dog["dogId"] - 1]["name"], original)
        reset = server.reset_event_preserving_videos(state, {
            "name": "Friday", "raceCount": "12", "startingBalance": "50",
            "maxRaceStake": 7, "bettingCountdownSeconds": 45,
        })
        self.assertEqual(len(reset["races"]), 12)
        self.assertEqual(reset["event"]["startingBalance"], 50)
        self.assertEqual(reset["event"]["bettingCountdownSeconds"], 45)
        self.assertEqual(server.race_limit(reset, reset["races"][0]), 7)
        self.assertIn("Parade Dash", [d["name"] for r in reset["races"] for d in r["lineup"]])
        self.assertNotIn("dogs", server.summarized_state(reset))

    def test_locked_names_and_invalid_edits(self):
        state = server.new_event_state(seed=1)
        server.add_player(state, {"name": "Test"})
        race = server.find_race(state)
        dog = race["lineup"][0]
        original = dog["name"]
        server.place_bet(state, {"playerId": state["players"][0]["id"], "trap": 1, "stake": 4})
        server.rename_dog(state, {"dogId": dog["dogId"], "name": "New dog"})
        self.assertEqual(dog["name"], original)
        self.assertEqual(race["bets"][0]["dogName"], original)
        for name in ("", "X" * 33, race["lineup"][1]["name"].swapcase()):
            with self.assertRaises(server.ApiError):
                server.rename_dog(state, {"dogId": dog["dogId"], "name": name})
        for count in (0, 31, 8.3, False):
            with self.assertRaises(server.ApiError):
                server.reset_event_from_payload({"raceCount": count})

    def test_legacy_cards_avoid_repeats_without_changing_booked_races(self):
        state = server.new_event_state(seed=23)
        state.pop("dogs")
        state["schemaVersion"] = 1
        state["event"]["name"] = "Mess Greyhound Night"
        for i in range(5):
            state["races"][i + 5]["lineup"] = copy.deepcopy(state["races"][i]["lineup"])
        server.add_player(state, {"name": "Harry"})
        server.place_bet(state, {"playerId": state["players"][0]["id"], "trap": 4, "stake": 4})
        first = copy.deepcopy(state["races"][0])
        server.migrate_state(state)
        self.assertEqual(state["races"][0], first)
        self.assertEqual(state["players"][0]["balance"], 21)
        self.assertEqual(len({d["name"] for r in state["races"] for d in r["lineup"]}), 60)
        self.assertEqual(state["event"]["name"], server.TRACK_NAME)
        saved = copy.deepcopy(state)
        self.assertEqual(server.migrate_state(state), saved)

    def test_limit_is_local_combined_and_cannot_invalidate_existing_stakes(self):
        state = server.new_event_state(seed=1)
        server.add_player(state, {"name": "Test"})
        p = state["players"][0]
        server.update_race_limit(state, {"raceNumber": 1, "maxRaceStake": 15})
        server.update_race_limit(state, {"raceNumber": 2, "maxRaceStake": 6})
        server.update_event(state, {"maxRaceStake": 8})
        server.place_bet(state, {"playerId": p["id"], "trap": 1, "stake": 8})
        server.place_punter_bet(state, {**p, "trap": 2, "stake": 7})
        with self.assertRaisesRegex(server.ApiError, "Race limit"):
            server.place_punter_bet(state, {**p, "trap": 4, "stake": 1})
        for value in (1, 14, 10001, 15.4):
            with self.assertRaises(server.ApiError):
                server.update_race_limit(state, {"maxRaceStake": value})
        self.assertEqual(server.punter_summary(state, p)["currentRace"]["maxRaceStake"], 15)
        server.close_betting(state, {})
        with self.assertRaises(server.ApiError):
            server.update_race_limit(state, {"maxRaceStake": 30})
        self.assertEqual([r["maxRaceStake"] for r in server.summarized_state(state)["races"][:3]], [15, 6, 8])

    def test_final_stops_countdown_and_rejects_phone_bets(self):
        state = server.new_event_state()
        server.add_player(state, {"name": "Test"})
        race = server.find_race(state)
        server.set_betting_deadline(state, race)
        server.finalise_event(state, {"force": True})
        self.assertIsNone(race["bettingClosesAt"])
        with self.assertRaises(server.ApiError):
            server.place_punter_bet(state, {**state["players"][0], "trap": 1, "stake": 1})


class AdminAccessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        patches = patch.multiple(server, DATA_DIR=folder, STATE_FILE=folder / "test.json",
                                 ADMIN_SESSIONS={}, _phone_snapshot=None)
        patches.start()
        self.addCleanup(patches.stop)

        class Quiet(server.RaceNightHandler):
            def log_message(self, *args):
                pass

        self.app = server.RaceServer(("127.0.0.1", 0), Quiet)
        self.addCleanup(self.app.server_close)
        thread = threading.Thread(target=self.app.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(self.app.shutdown)
        self.cookie = ""

    def call(self, path, payload=None):
        con = http.client.HTTPConnection("127.0.0.1", self.app.server_port, timeout=3)
        try:
            con.request("GET" if payload is None else "POST", path,
                        None if payload is None else json.dumps(payload),
                        {"Content-Type": "application/json", "Cookie": self.cookie})
            result = con.getresponse()
            data = result.read()
            if result.getheader("Set-Cookie"):
                self.assertIn("HttpOnly", result.getheader("Set-Cookie"))
                self.cookie = result.getheader("Set-Cookie").split(";")[0]
            if result.getheader("Content-Type", "").startswith("application/json"):
                data = json.loads(data)
            return result.status, data
        finally:
            con.close()

    def login(self):
        status, data = self.call("/api/login", {"reference": server.ADMIN_REFERENCE, "pin": server.ADMIN_PIN})
        self.assertEqual((status, data["role"]), (200, "admin"))

    def test_anonymous_and_punter_cannot_access_setup(self):
        self.assertNotIn(b"newEventForm", self.call("/")[1])
        self.assertNotIn(b"newEventForm", self.call("/display")[1])
        self.assertEqual(self.call("/admin")[0], 303)
        self.assertEqual(self.call("/admin.html")[0], 404)
        self.assertEqual(self.call("/api/admin/state")[0], 401)
        self.assertEqual(self.call("/api/export/ledger.csv")[0], 401)
        for endpoint in [*server.RaceNightHandler.post_routes, "/api/event/reset"]:
            self.assertEqual(self.call(endpoint, {})[0], 401)
        self.login()
        self.assertIn(b"newEventForm", self.call("/admin")[1])
        player = self.call("/api/players/add", {"name": "Test"})[1]["players"][0]
        old = self.cookie
        self.call("/api/logout", {})
        self.cookie = old
        self.assertEqual(self.call("/api/admin/state")[0], 401)
        self.assertEqual(self.call("/api/login", player)[1]["role"], "punter")
        self.assertEqual(self.call("/api/dogs/rename", {"dogId": 1, "name": "New"})[0], 401)

    def test_stake_cache_and_simultaneous_submissions(self):
        self.login()
        p = self.call("/api/players/add", {"name": "Test"})[1]["players"][0]
        self.assertEqual(self.call("/api/punter/state", p)[1]["currentRace"]["maxRaceStake"], 10)
        self.call("/api/races/limit", {"raceNumber": 1, "maxRaceStake": 4})
        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(lambda trap: self.call("/api/punter/bet", {**p, "trap": trap, "stake": 2})[0],
                                     range(1, 7)))
        self.assertEqual(sorted(statuses), [200, 200, 400, 400, 400, 400])
        status, data = self.call("/api/punter/state", p)
        self.assertEqual((status, data["player"]["balance"], data["currentRace"]["pool"]), (200, 21, 4))
        self.assertNotIn("pin", data["player"])
        self.assertEqual(len(self.call("/api/admin/state")[1]["currentRace"]["bets"]), 2)

    def test_rehearsal_refuses_live_service(self):
        self.login()
        self.call("/api/players/add", {"name": "Keep me"})
        runner = rehearsal.Run(f"http://127.0.0.1:{self.app.server_port}")
        with self.assertRaisesRegex(RuntimeError, "isolated rehearsal"):
            runner.run(1, 1, 1)
        for connection in runner.connections:
            connection.close()
        self.assertEqual(self.call("/api/admin/state")[1]["players"][0]["name"], "Keep me")
