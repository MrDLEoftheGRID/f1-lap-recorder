"""
F1 Lap Recorder: saves every lap you drive in the F1 game to a database file on your own computer (SQLite, one file, no server).

It reads the telemetry the game sends out in UDP format 2026 (F1 25 with the 2026 Season Pack). Older formats are not read.
Nothing leaves your computer.

Run:  python lap_recorder.py                        record until you stop it with Ctrl+C
      python lap_recorder.py laps                   list the recorded laps
      python lap_recorder.py export-laps FILE.csv   all laps as a spreadsheet
      python lap_recorder.py export-trace ID FILE.csv   one lap, 10 samples a second (ID = the first column of "laps")
Settings: recorder.cfg (made at the first run).  Log: lap_recorder.log.  Needs Python 3.8 or newer and nothing else.
Made by Mr. DLE, https://idriveaminivan.com. MIT license.

WHAT IS KEPT
  per session   one summary row, the session's data as packed JSON (track, weather, assists, participants, setups, lap history, tire sets,
                classification, lap positions, time trial, lobby) and the game's events (fastest lap, penalty, collision, overtake, safety car ...)
  level=A       a summary row per lap: lap time, sector times, valid, pit lap
  level=B       A + a trace of the lap, 10 samples a second, about 80 values each: distance, speed, throttle, brake, steering, gear, RPM, temperatures,
                pressures, fuel, ERS, active aero, overtake mode, position on the map, g-forces, tire wear; your own car also gets the Motion Ex data
  level=C       B + every packet of the car at full rate
  cars=me       only your own car;  cars=all: every car on the grid
"""
import argparse, binascii, csv, hashlib, json, os, socket, sqlite3, struct, sys, time, zlib

from f1_2026 import (HEADER, CARS, LAPDATA, MOTION, CARTEL, STATUS, DAMAGE, TEL2, SIZES, NAMES, MEX_FIELDS, decode_session, decode_event, decode_participants, decode_setups,
                     decode_classification, decode_lobby, decode_history, decode_tyresets, decode_timetrial, decode_lappositions, decode_motion_ex, decode_damage)

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "lap_recorder.log"); CFG = os.path.join(HERE, "recorder.cfg")
DEFAULT_CFG = """\
# F1 Lap Recorder settings. level and cars are read again once a minute; the others at the start.
level=B              # A = lap and sector times | B = A + a trace of the lap, 10 samples a second | C = B + every packet at full rate (a few MB a lap)
cars=me              # me = only your own car | all = every car on the grid (22 times the data)
host=0.0.0.0         # 0.0.0.0 = take telemetry from any device on your network (a console) | 127.0.0.1 = only from this computer
port=20777           # the UDP port set in the game. Behind a telemetry forwarder: the port the forwarder sends to
database=laps.db     # the file the laps go to
"""
QUIET = False

COMPOUND_C = {16: "C5", 17: "C4", 18: "C3", 19: "C2", 20: "C1", 21: "C0", 22: "C6", 7: "Inter", 8: "Wet"}   # actual tyre compound codes (F1 modern)
TRACKS = {0: "australia", 2: "china", 3: "bahrain", 4: "spain", 5: "monaco", 6: "canada", 7: "britain", 9: "hungary", 10: "belgium", 11: "italy", 12: "singapore", 13: "japan",
          14: "abu-dhabi", 15: "united-states", 16: "brazil", 17: "austria", 19: "mexico", 20: "azerbaijan", 26: "netherlands", 27: "imola", 29: "saudi-arabia", 30: "miami",
          31: "las-vegas", 32: "qatar", 39: "britain", 40: "austria", 41: "netherlands", 42: "madrid"}      # 39 to 41 are the reverse layouts (track_id tells them apart); other ids are stored by id only
SESSIONS = {1: "Practice 1", 2: "Practice 2", 3: "Practice 3", 4: "Short practice", 5: "Qualifying 1", 6: "Qualifying 2", 7: "Qualifying 3", 8: "Short qualifying", 9: "One-shot qualifying",
            10: "Sprint shootout 1", 11: "Sprint shootout 2", 12: "Sprint shootout 3", 13: "Short sprint shootout", 14: "One-shot sprint shootout", 15: "Race", 16: "Race 2", 17: "Race 3", 18: "Time trial"}
FIELDS = ["t_ms", "dist_m", "lap_ms", "sector", "pos", "driver_status", "pit_status",
          "speed_kph", "throttle_pct", "brake_pct", "steer_pct", "clutch_pct", "gear", "rpm", "drs", "rev_pct",
          "brake_t_rl", "brake_t_rr", "brake_t_fl", "brake_t_fr", "tyre_rl_c", "tyre_rr_c", "tyre_fl_c", "tyre_fr_c", "tyre_in_rl_c", "tyre_in_rr_c", "tyre_in_fl_c", "tyre_in_fr_c",
          "eng_temp_c", "psi_rl", "psi_rr", "psi_fl", "psi_fr", "surf_rl", "surf_rr", "surf_fl", "surf_fr",
          "aero_mode", "aero_avail", "aero_dist_m", "ot_avail", "ot_active", "ot_dist_m", "reg_2026", "wrong_way",
          "fuel_kg", "fuel_laps", "fuel_mix", "brake_bias", "tc", "abs", "pit_limiter", "ers_store_j", "ers_mode", "ers_harv_k_j", "ers_harv_h_j", "ers_deployed_j", "ers_harv_limit_j",
          "ice_w", "mguk_w", "fia_flag",
          "x_dm", "y_dm", "z_dm", "vx", "vy", "vz", "g_lat", "g_long", "g_vert", "yaw", "pitch", "roll", "wear_rl", "wear_rr", "wear_fl", "wear_fr"]
MEXF = ["t_ms"] + MEX_FIELDS
SAMPLE_HZ = 10
RAW_IDS = (0, 2, 6, 7, 10, 16)                                # motion, lap data, car telemetry, car status, car damage, car telemetry 2: what level C keeps for a car (+ motion ex for the player)
BLOB_EVERY = {"session": 60, "participants": 60, "setups": 60, "history": 60, "tyresets": 120, "lap_positions": 60, "timetrial": 30, "lobby": 30, "classification": 0}   # seconds between writes
EVENT_SKIP = ("BUTN",)                                        # button-press status: many a second, not kept


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S  ") + msg
    try:
        with open(LOG, "a", encoding="utf-8") as f: f.write(line + "\n")
    except OSError: pass
    if not QUIET and sys.stdout: print(line, flush=True)


def read_settings():
    """-> dict of recorder.cfg; anything missing or unknown falls back to the default"""
    s = {"level": "B", "cars": "me", "host": "0.0.0.0", "port": 20777, "database": "laps.db"}
    try:
        with open(CFG, encoding="utf-8-sig") as f: lines = f.readlines()
    except OSError: return s
    for raw in lines:
        raw = raw.split("#", 1)[0].strip()
        if "=" not in raw: continue
        k, v = [x.strip() for x in raw.split("=", 1)]; k = k.lower()
        if k == "level" and v.upper() in ("A", "B", "C"): s["level"] = v.upper()
        elif k == "cars" and v.lower() in ("me", "all"): s["cars"] = v.lower()
        elif k == "port" and v.isdigit() and 0 < int(v) < 65536: s["port"] = int(v)
        elif k in ("host", "database") and v: s[k] = v
    return s


def read_cfg():
    s = read_settings(); return s["level"], s["cars"]


def parse(packet):
    """-> (header dict, body bytes) or None when it is not a game packet"""
    if len(packet) < HEADER.size: return None
    f = HEADER.unpack_from(packet)
    if not (2020 <= f[0] <= 2035): return None
    return {"format": f[0], "year": f[1], "major": f[3], "minor": f[4], "packet_id": f[5], "uid": str(f[6]), "time": f[7], "frame": f[8], "player": f[10]}, packet[HEADER.size:]


def _one(t, i, fn=None):
    if t is None: return None
    return fn(t[i]) if fn else t[i]


def _r1(v): return round(v, 1)
def _r2(v): return round(v, 2)
def _r3(v): return round(v, 3)
def _d10(v): return int(v * 10)


class Car:
    """What the recorder knows about one car: the lap detector, the latest readings of every packet and the buffers of the lap being driven."""
    def __init__(self, index):
        self.index = index; self.name = None
        self.prev_lap = None; self.prev_last = None; self.s1 = self.s2 = 0; self.invalid = 0; self.pit = 0
        self.lap = 0; self.dist = 0.0; self.bucket = -1
        self.lapd = self.stat = self.tel2 = self.dmg = self.mot = None            # latest tuple of lap data / car status / car telemetry 2 / car damage (raw tuple) / motion
        self.compound = None; self.age = None; self.fuel = None; self.wear = None
        self.samples = {}; self.mex = {}; self.raw = {}; self.raw_n = {}          # lap number -> list of rows / list of motion-ex rows / bytearray / packet count


class Recorder:
    """Turns the stream of packets into finished laps (and their traces) and into session-level records. feed() returns a list of lap dicts (usually empty); drain() returns the rest."""
    def __init__(self, level=None, cars=None):
        cfg = read_cfg(); self.level = level or cfg[0]; self.cars_mode = cars or cfg[1]; self.fixed = bool(level or cars); self.cfg_time = time.time()
        self.uid = None; self.track = None; self.session = None; self.total = None; self.year = None; self.cars = {}; self.names = {}; self.fmt = None
        self.carry = []; self.size_warned = set(); self.err_seen = set(); self._session_state()

    def _session_state(self):
        self.hdr = {}; self.sdict = None; self.blobs = {}; self.blob_dirty = set(); self.blob_last = {}; self.events = []; self.force = False; self.ended = False
        self.mex = None; self.setups_first = None; self.hist = {}; self.saved = set(); self.final = False; self.tyresets = {}; self.lappos = {}; self.row_sig = None; self.row_time = 0.0

    def _reset(self, uid):
        self.uid = uid; self.cars = {}; self.names = {}; self._session_state()
        if not self.fixed:
            self.level, self.cars_mode = read_cfg(); self.cfg_time = time.time()

    def _car(self, i):
        c = self.cars.get(i)
        if c is None: c = self.cars[i] = Car(i); c.name = self.names.get(i)
        return c

    def _tracked(self, h, n):
        return range(n) if self.cars_mode == "all" else ([h["player"]] if h["player"] < n else [])

    def _keep_raw(self, c, pid, h, chunk):
        if self.level != "C" or not c.lap: return
        buf = c.raw.setdefault(c.lap, bytearray())
        buf += struct.pack("<BfH", pid, h["time"], len(chunk)) + chunk
        c.raw_n[c.lap] = c.raw_n.get(c.lap, 0) + 1

    def _blob(self, kind, obj, force=False):
        self.blobs[kind] = obj; self.blob_dirty.add(kind)
        if force: self.force = True

    def _sample(self, c, h, f):
        """one trace row (FIELDS order) from the car-telemetry tuple f and the latest of the other packets"""
        ld, st, t2, dm, mo = c.lapd, c.stat, c.tel2, c.dmg, c.mot
        r = [int(h["time"] * 1000), _one(ld, 10, int), _one(ld, 1), _one(ld, 17), _one(ld, 13), _one(ld, 25), _one(ld, 15),
             f[0], int(round(f[1] * 100)), int(round(f[3] * 100)), int(round(f[2] * 100)), f[4], f[5], f[6], f[7], f[8]]
        r += list(f[10:14]) + list(f[14:18]) + list(f[18:22]) + [f[22]] + [round(v, 2) for v in f[23:27]] + list(f[27:31])
        r += [_one(t2, i) for i in range(8)]
        r += [_one(st, 5, _r2), _one(st, 7, _r2), _one(st, 2), _one(st, 3), _one(st, 0), _one(st, 1), _one(st, 4), _one(st, 19, int), _one(st, 20), _one(st, 21, int), _one(st, 22, int),
              _one(st, 24, int), _one(st, 23, int), _one(st, 17, int), _one(st, 18, int), _one(st, 16)]
        r += [_one(mo, 0, _d10), _one(mo, 1, _d10), _one(mo, 2, _d10), _one(mo, 3, _r1), _one(mo, 4, _r1), _one(mo, 5, _r1), _one(mo, 12, lambda v: round(v / 1000.0, 3)),
              _one(mo, 13, lambda v: round(v / 1000.0, 3)), _one(mo, 14, lambda v: round(v / 1000.0, 3)), _one(mo, 15, _r3), _one(mo, 16, _r3), _one(mo, 17, _r3)]
        r += [_one(dm, i, _r1) for i in range(4)]
        return r

    def feed(self, packet):
        p = parse(packet)
        if not p: return []
        h, body = p; self.year = h["year"] + 2000 if h["year"] < 100 else h["year"]
        if h["uid"] != self.uid:
            if self.uid is not None: self.carry += self.drain(idle=True)
            self._reset(h["uid"]); self.hdr = {"format": h["format"], "major": h["major"], "minor": h["minor"], "player": h["player"]}
        elif not self.fixed and time.time() - self.cfg_time > 60:
            self.level, self.cars_mode = read_cfg(); self.cfg_time = time.time()
        pid = h["packet_id"]
        if h["format"] != self.fmt:
            self.fmt = h["format"]; log("the game sends UDP format %s%s" % (self.fmt, "" if self.fmt >= 2026 else ": NOT READ. Set the game's UDP Format to 2026 (Settings > Telemetry Settings)"))
        if h["format"] < 2026: return []
        if pid in SIZES and len(packet) != SIZES[pid] and pid not in self.size_warned:
            self.size_warned.add(pid); log("packet %d (%s) is %d bytes, the 2026 spec says %d: reading it as far as it goes" % (pid, NAMES.get(pid, "?"), len(packet), SIZES[pid]))
        self.hdr["player"] = h["player"]
        if pid == 1 and len(body) >= 8:
            self.total, self.track, self.session = body[3], struct.unpack_from("<b", body, 7)[0], body[6]
            if len(body) >= SIZES[1] - HEADER.size: self.sdict = decode_session(body); self._blob("session", self.sdict)
            return []
        if pid == 3 and len(body) >= 4:
            code, det = decode_event(body)
            if code == "SEND": self.ended = True; self.force = True
            if code not in EVENT_SKIP:
                dj = json.dumps(det, separators=(",", ":"), sort_keys=True)
                self.events.append({"kind": "event", "session_uid": self.uid, "session_time_ms": int(h["time"] * 1000), "frame": h["frame"], "code": code, "details": dj,
                                    "uniq": hashlib.md5(("%s|%s|%s" % (code, h["frame"], dj)).encode()).hexdigest()})
            return []
        if pid == 4 and len(body) > 23:
            dec = decode_participants(body)
            for e in dec["cars"]:
                if e["name"]:
                    self.names[e["car"]] = e["name"]
                    if e["car"] in self.cars: self.cars[e["car"]].name = e["name"]
            self._blob("participants", dec)
            return []
        if pid == 5 and len(body) >= SIZES[5] - HEADER.size - 4:
            dec = decode_setups(body)
            if self.setups_first is None and any(c["fuel_load"] for c in dec["cars"]): self.setups_first = dec
            self._blob("setups", {"first": self.setups_first, "last": dec})
            return []
        if pid == 8 and len(body) >= 1 + 46:
            self._blob("classification", decode_classification(body), force=True); self.final = True; return self._last_laps(h)
        if pid == 9 and len(body) >= 1: self._blob("lobby", decode_lobby(body)); return []
        if pid == 11 and len(body) >= 7 + 14 * 100 + 24:
            dec = decode_history(body); self.hist[dec["car"]] = dec; self._blob("history", {str(k): v for k, v in sorted(self.hist.items())}); return self._last_laps(h) if self.final else []
        if pid == 12 and len(body) >= 1 + 10 * 20 + 1:
            dec = decode_tyresets(body); self.tyresets[dec["car"]] = dec; self._blob("tyresets", {str(k): v for k, v in sorted(self.tyresets.items())}); return []
        if pid == 14 and len(body) >= 75: self._blob("timetrial", decode_timetrial(body)); return []
        if pid == 15 and len(body) >= 2 + 24:
            dec = decode_lappositions(body)
            for i, row in enumerate(dec["positions"]): self.lappos[dec["lap_start"] + i] = row
            self._blob("lap_positions", {"lap_index_0_based": True, "positions": [self.lappos[k] for k in sorted(self.lappos)], "first_lap_index": min(self.lappos) if self.lappos else 0}); return []
        if pid == 13 and len(body) >= 244:
            self.mex = decode_motion_ex(body)
            c = self._car(h["player"]) if h["player"] < CARS else None
            if c is not None: self._keep_raw(c, 13, h, body[:244])
            return []
        if pid == 16:
            T = TEL2
            for i in self._tracked(h, len(body) // T.size):
                if len(body) < T.size * (i + 1): continue
                c = self._car(i); c.tel2 = T.unpack_from(body, T.size * i); self._keep_raw(c, 16, h, body[T.size * i: T.size * (i + 1)])
            return []
        if pid == 0:
            M = MOTION
            for i in self._tracked(h, len(body) // M.size):
                if len(body) < M.size * (i + 1): continue
                c = self._car(i); c.mot = M.unpack_from(body, M.size * i)
                self._keep_raw(c, 0, h, body[M.size * i: M.size * (i + 1)])
            return []
        if pid == 6:
            T = CARTEL
            for i in self._tracked(h, len(body) // T.size):
                if len(body) < T.size * (i + 1): continue
                c = self._car(i); f = T.unpack_from(body, T.size * i)
                self._keep_raw(c, 6, h, body[T.size * i: T.size * (i + 1)])
                if self.level in ("B", "C") and c.lap >= 1:
                    bucket = int(h["time"] * SAMPLE_HZ)
                    if bucket != c.bucket:
                        c.bucket = bucket
                        c.samples.setdefault(c.lap, []).append(self._sample(c, h, f))
                        if i == h["player"] and self.mex is not None: c.mex.setdefault(c.lap, []).append([int(h["time"] * 1000)] + self.mex)
            return []
        if pid == 7:
            S = STATUS
            for i in self._tracked(h, len(body) // S.size):
                if len(body) < S.size * (i + 1): continue
                c = self._car(i); f = S.unpack_from(body, S.size * i); c.stat = f; c.fuel, c.compound, c.age = round(f[5], 2), f[13], f[15]
                self._keep_raw(c, 7, h, body[S.size * i: S.size * (i + 1)])
            return []
        if pid == 10 and len(body) >= CARS * 16:
            D = DAMAGE; size = len(body) // CARS
            for i in self._tracked(h, CARS):
                c = self._car(i); c.wear = [round(v, 1) for v in struct.unpack_from("<4f", body, size * i)]
                if len(body) >= D.size * (i + 1): c.dmg = D.unpack_from(body, D.size * i)
                self._keep_raw(c, 10, h, body[size * i: size * (i + 1)])
            return []
        if pid != 2: return []
        out = []
        for i in self._tracked(h, len(body) // LAPDATA.size):
            if len(body) < LAPDATA.size * (i + 1): continue
            c = self._car(i); f = LAPDATA.unpack_from(body, LAPDATA.size * i); c.lapd = f
            self._keep_raw(c, 2, h, body[LAPDATA.size * i: LAPDATA.size * (i + 1)])
            last_ms, s1_ms, s1_min, s2_ms, s2_min = f[0], f[2], f[3], f[4], f[5]
            lap_num, pit_status, sector, cur_invalid = f[14], f[15], f[17], f[18]
            if last_ms > 0 and c.prev_last is not None and last_ms != c.prev_last:
                done = lap_num - 1 if (c.prev_lap is not None and lap_num > c.prev_lap) else lap_num       # at the end of a race the lap counter does not move on
                if done >= 1:
                    s1 = c.s1 or None; s2 = c.s2 or None
                    s3 = last_ms - s1 - s2 if (s1 and s2 and last_ms > s1 + s2) else None
                    out.append(self._lap(h, c, done, last_ms, s1, s2, s3, 0 if c.invalid else 1, 1 if c.pit else 0))
                c.s1 = c.s2 = 0; c.invalid = 0; c.pit = 0
            if c.prev_lap is not None and lap_num < c.prev_lap: c.s1 = c.s2 = 0; c.invalid = 0; c.pit = 0       # session restarted
            if sector >= 1 and (s1_min or s1_ms): c.s1 = s1_min * 60000 + s1_ms
            if sector >= 2 and (s2_min or s2_ms): c.s2 = s2_min * 60000 + s2_ms
            if cur_invalid: c.invalid = 1
            if pit_status: c.pit = 1
            c.prev_lap, c.prev_last = lap_num, last_ms; c.lap, c.dist = lap_num, f[10]
        return out

    def _lap(self, h, c, number, ms, s1, s2, s3, valid, pit):
        lap = {"session_uid": self.uid, "car_index": c.index, "is_player": 1 if c.index == h["player"] else 0, "driver_name": c.name, "game_year": self.year, "track_id": self.track,
               "circuit_slug": TRACKS.get(self.track), "session_type": self.session, "session_name": SESSIONS.get(self.session), "total_laps": self.total, "lap_number": number,
               "lap_time_ms": ms, "s1_ms": s1, "s2_ms": s2, "s3_ms": s3, "is_valid": valid, "pit_lap": pit}
        self.saved.add((c.index, number)); self._attach(c, lap, number)
        return lap

    def _last_laps(self, h):
        """Once the final classification is in: the laps only the session history has. The game does not send the time of a race's last lap in the lap data."""
        out = []
        for i in self._tracked(h, CARS):
            for k, (ms, s1, s2, s3, flags) in enumerate(self.hist[i]["laps"] if i in self.hist else []):
                if ms and (i, k + 1) not in self.saved:
                    c = self._car(i); out.append(self._lap(h, c, k + 1, ms, s1 or None, s2 or None, s3 or None, flags & 1, 1 if c.pit and c.lap == k + 1 else 0))
        return out

    def _attach(self, c, lap, done):
        """Packs the finished lap's trace (level B and C) and raw packets (level C) into the lap dict and frees the buffers of laps that are over."""
        rows = c.samples.pop(done, None); mex = c.mex.pop(done, None)
        if rows and self.level in ("B", "C"):
            meta = {"compound": c.compound, "compound_c": COMPOUND_C.get(c.compound), "tyre_age": c.age, "fuel_kg": c.fuel, "tyre_wear_pct_rl_rr_fl_fr": c.wear, "level": self.level,
                    "damage": decode_damage(c.dmg) if c.dmg else None}
            payload = json.dumps({"v": 2, "hz": SAMPLE_HZ, "fields": FIELDS, "rows": rows, "mex_fields": MEXF if mex else None, "mex_rows": mex or [], "meta": meta}, separators=(",", ":")).encode("utf-8")
            lap["trace_hex"] = binascii.hexlify(zlib.compress(payload, 9)).decode("ascii"); lap["trace_samples"] = len(rows)
            lap["trace_meta"] = json.dumps({k: v for k, v in meta.items() if k != "damage"}, separators=(",", ":"))
        raw = c.raw.pop(done, None)
        if raw and self.level == "C":
            lap["raw_hex"] = binascii.hexlify(zlib.compress(bytes(raw), 6)).decode("ascii"); lap["raw_bytes"] = len(raw); lap["raw_packets"] = c.raw_n.pop(done, 0)
        for k in [k for k in c.samples if k < done]: del c.samples[k]
        for k in [k for k in c.mex if k < done]: del c.mex[k]
        for k in [k for k in c.raw if k < done]: del c.raw[k]; c.raw_n.pop(k, None)

    def _session_row(self):
        s = self.sdict or {}; pl = self.hdr.get("player")
        return {"kind": "session_row", "session_uid": self.uid, "game_year": self.year, "packet_format": self.fmt, "game_major": self.hdr.get("major"), "game_minor": self.hdr.get("minor"),
                "track_id": self.track, "circuit_slug": TRACKS.get(self.track), "session_type": self.session, "session_name": SESSIONS.get(self.session), "formula": s.get("formula"),
                "total_laps": self.total, "track_length_m": s.get("track_length_m"), "weather": s.get("weather"), "air_c": s.get("air_temp_c"), "track_c": s.get("track_temp_c"),
                "game_mode": s.get("game_mode"), "player_car": pl, "player_name": self.names.get(pl), "ended": 1 if self.ended else 0}

    def drain(self, idle=False):
        """the session-level records that are due (session row, changed blobs, new events); idle=True / the end of a session writes everything that is waiting"""
        out = self.carry; self.carry = []
        if self.uid is None: return out
        now = time.time(); force = idle or self.force
        for kind in sorted(self.blob_dirty):
            last = self.blob_last.get(kind)
            if not force and last and now - last[0] < BLOB_EVERY.get(kind, 60): continue
            s = json.dumps(self.blobs[kind], separators=(",", ":")).encode("utf-8"); md = hashlib.md5(s).hexdigest()
            self.blob_dirty.discard(kind); self.blob_last[kind] = (now, md)
            if last and last[1] == md: continue
            rec = {"kind": "blob", "session_uid": self.uid, "name": kind, "hex": binascii.hexlify(zlib.compress(s, 6)).decode("ascii")}
            if kind == "history":                       # per-lap valid flags of the recorded cars, copied onto the lap rows (lap, sector 1, 2, 3)
                rec["flags"] = {str(c): [[i + 1, l[4]] for i, l in enumerate(self.hist[c]["laps"])] for c in self.cars if c in self.hist}
            out.append(rec)
        if (force or now - self.row_time > 60) and self.track is not None:
            row = self._session_row(); sig = json.dumps(row, sort_keys=True); self.row_time = now
            if sig != self.row_sig: self.row_sig = sig; out.append(row)
        if self.events: out += self.events; self.events = []
        if force:
            self.force = False
            if out: out[0] = dict(out[0], force=True)
        return out


COLS = ["session_uid", "car_index", "is_player", "driver_name", "game_year", "track_id", "circuit_slug", "session_type", "session_name", "total_laps", "lap_number", "lap_time_ms", "s1_ms", "s2_ms", "s3_ms", "is_valid", "pit_lap"]
SCOLS = ["session_uid", "game_year", "packet_format", "game_major", "game_minor", "track_id", "circuit_slug", "session_type", "session_name", "formula", "total_laps", "track_length_m", "weather",
         "air_c", "track_c", "game_mode", "player_car", "player_name", "ended"]
SCHEMA = """
CREATE TABLE IF NOT EXISTS laps (lap_id INTEGER PRIMARY KEY, session_uid TEXT NOT NULL, car_index INTEGER NOT NULL, is_player INTEGER NOT NULL, driver_name TEXT, game_year INTEGER, track_id INTEGER,
  circuit_slug TEXT, session_type INTEGER, session_name TEXT, total_laps INTEGER, lap_number INTEGER NOT NULL, lap_time_ms INTEGER NOT NULL, s1_ms INTEGER, s2_ms INTEGER, s3_ms INTEGER,
  is_valid INTEGER NOT NULL, pit_lap INTEGER NOT NULL, s1_valid INTEGER, s2_valid INTEGER, s3_valid INTEGER, recorded_at TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE (session_uid, car_index, lap_number));
CREATE TABLE IF NOT EXISTS lap_trace (session_uid TEXT NOT NULL, car_index INTEGER NOT NULL, lap_number INTEGER NOT NULL, hz INTEGER NOT NULL, samples INTEGER NOT NULL, meta TEXT, data BLOB NOT NULL,
  PRIMARY KEY (session_uid, car_index, lap_number));
CREATE TABLE IF NOT EXISTS lap_raw (session_uid TEXT NOT NULL, car_index INTEGER NOT NULL, lap_number INTEGER NOT NULL, packets INTEGER NOT NULL, raw_bytes INTEGER NOT NULL, data BLOB NOT NULL,
  PRIMARY KEY (session_uid, car_index, lap_number));
CREATE TABLE IF NOT EXISTS sessions (session_uid TEXT PRIMARY KEY, game_year INTEGER, packet_format INTEGER, game_major INTEGER, game_minor INTEGER, track_id INTEGER, circuit_slug TEXT, session_type INTEGER,
  session_name TEXT, formula INTEGER, total_laps INTEGER, track_length_m INTEGER, weather INTEGER, air_c INTEGER, track_c INTEGER, game_mode INTEGER, player_car INTEGER, player_name TEXT,
  ended INTEGER NOT NULL DEFAULT 0, first_seen TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS session_data (session_uid TEXT NOT NULL, kind TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY (session_uid, kind));
CREATE TABLE IF NOT EXISTS events (event_id INTEGER PRIMARY KEY, session_uid TEXT NOT NULL, session_time_ms INTEGER NOT NULL, frame INTEGER, code TEXT NOT NULL, details TEXT, uniq TEXT NOT NULL,
  UNIQUE (session_uid, uniq));
"""


class Store:
    """The database file. Saving the same lap or event twice changes nothing."""
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=30); self.db.executescript(SCHEMA)

    def save(self, recs):
        """one transaction for a mix of records from Recorder: laps (no "kind"), session rows, blobs and events"""
        with self.db:
            for r in recs:
                kind = r.get("kind")
                if kind is None:
                    key = (r["session_uid"], r["car_index"], r["lap_number"])
                    self.db.execute("INSERT OR IGNORE INTO laps (%s) VALUES (%s)" % (",".join(COLS), ",".join("?" * len(COLS))), [r.get(c) for c in COLS])
                    if r.get("trace_hex"): self.db.execute("INSERT OR IGNORE INTO lap_trace VALUES (?,?,?,?,?,?,?)", key + (SAMPLE_HZ, r["trace_samples"], r["trace_meta"], binascii.unhexlify(r["trace_hex"])))
                    if r.get("raw_hex"): self.db.execute("INSERT OR IGNORE INTO lap_raw VALUES (?,?,?,?,?,?)", key + (r["raw_packets"], r["raw_bytes"], binascii.unhexlify(r["raw_hex"])))
                elif kind == "session_row":
                    self.db.execute("INSERT OR IGNORE INTO sessions (session_uid) VALUES (?)", (r["session_uid"],))
                    self.db.execute("UPDATE sessions SET %s WHERE session_uid = ?" % ",".join(c + "=?" for c in SCOLS[1:]), [r.get(c) for c in SCOLS[1:]] + [r["session_uid"]])
                elif kind == "blob":
                    self.db.execute("INSERT OR REPLACE INTO session_data VALUES (?,?,?)", (r["session_uid"], r["name"], binascii.unhexlify(r["hex"])))
                elif kind == "event":
                    self.db.execute("INSERT OR IGNORE INTO events (session_uid,session_time_ms,frame,code,details,uniq) VALUES (?,?,?,?,?,?)", [r[c] for c in ("session_uid", "session_time_ms", "frame", "code", "details", "uniq")])
            for r in recs:                                                    # the game's own valid flags per sector: 2 sector 1, 4 sector 2, 8 sector 3
                for car, flags in (r.get("flags") or {}).items():
                    self.db.executemany("UPDATE laps SET s1_valid=?, s2_valid=?, s3_valid=? WHERE session_uid=? AND car_index=? AND lap_number=?",
                                        [(int(f & 2 > 0), int(f & 4 > 0), int(f & 8 > 0), r["session_uid"], int(car), lap) for lap, f in flags])

    def trace(self, lap_id):
        """the trace of one lap as a dict (fields, rows, mex_fields, mex_rows, meta), or None"""
        r = self.db.execute("SELECT t.data FROM lap_trace t JOIN laps l USING (session_uid, car_index, lap_number) WHERE l.lap_id = ?", (lap_id,)).fetchone()
        return json.loads(zlib.decompress(r[0]).decode("utf-8")) if r else None


def lap_text(ms): return "" if ms is None else "%d:%06.3f" % (ms // 60000, ms % 60000 / 1000.0)


def record(store, host, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    except OSError: pass
    try: s.bind((host, port))
    except OSError as e: sys.exit("Cannot open UDP port %d (%s). Another telemetry program may already hold it: see the README." % (port, e))
    s.settimeout(2)
    level, cars = read_cfg(); log("F1 Lap Recorder starting: UDP %s:%d, level %s, cars %s" % (host, port, level, cars))
    rec = Recorder(); seen = False; quiet = 0; waiting = []; errors = set()
    def keep(recs):
        if not recs and not waiting: return
        waiting.extend(recs)
        try: store.save(waiting)
        except sqlite3.OperationalError as e:                                 # the file is open elsewhere or the disk is full: keep the laps and try again
            if str(e) not in errors: errors.add(str(e)); log("could not write to the database (%s); the laps are kept and tried again" % e)
            return
        for l in waiting:
            if "kind" not in l: log("lap %d at %s%s: %s%s" % (l["lap_number"], l.get("circuit_slug") or "track %s" % l.get("track_id"), "" if l["is_player"] else " (car %d)" % l["car_index"], lap_text(l["lap_time_ms"]), "" if l["is_valid"] else " (not valid)"))
        del waiting[:]
    try:
        while True:
            try: data = s.recv(4096)
            except socket.timeout: data = None
            except ConnectionResetError: continue
            try:
                if data:
                    quiet = 0
                    if not seen: seen = True; log("telemetry is arriving")
                    recs = rec.feed(data) + rec.drain()
                else:
                    quiet += 1; recs = rec.drain(idle=True) if quiet == 15 else []      # 30 quiet seconds: write everything that is waiting
                keep(recs)
            except Exception as e:                                            # a bad packet must never stop the recorder: say it once per kind of error
                key = "%s: %s" % (type(e).__name__, str(e)[:60])
                if key not in errors: errors.add(key); log("error while reading a packet (%s); the recorder goes on" % key)
    except KeyboardInterrupt:
        keep(rec.drain(idle=True)); log("Stopped")
    finally: s.close()


def main():
    global QUIET
    ap = argparse.ArgumentParser(description="Saves the laps you drive in the F1 game to a file on your computer")
    ap.add_argument("--quiet", action="store_true", help="write to lap_recorder.log only"); sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("laps", help="list the recorded laps"); p = sub.add_parser("export-laps", help="all laps as CSV"); p.add_argument("file")
    p = sub.add_parser("export-trace", help="one lap as CSV, 10 samples a second"); p.add_argument("id", type=int); p.add_argument("file")
    a = ap.parse_args(); QUIET = a.quiet
    if not os.path.exists(CFG):
        with open(CFG, "w", encoding="utf-8") as f: f.write(DEFAULT_CFG)
        print("Made the settings file " + CFG)
    st = read_settings(); store = Store(os.path.join(HERE, os.path.expanduser(st["database"])))
    if a.cmd is None: return record(store, st["host"], st["port"])
    if a.cmd == "laps":
        for r in store.db.execute("SELECT lap_id, recorded_at, circuit_slug, track_id, session_name, car_index, is_player, lap_number, lap_time_ms, is_valid FROM laps ORDER BY lap_id"):
            print("%5d  %s  %-14s %-18s lap %-3d %s%s%s" % (r[0], r[1], r[2] or "track %s" % r[3], r[4] or "", r[7], lap_text(r[8]), "" if r[9] else "  not valid", "" if r[6] else "  car %d" % r[5]))
        return
    if a.cmd == "export-laps":
        cur = store.db.execute("SELECT * FROM laps ORDER BY lap_id"); fields = [d[0] for d in cur.description]; rows = cur.fetchall()
    else:
        t = store.trace(a.id)
        if t is None: sys.exit("No trace for lap %d (traces are recorded at level B and C)" % a.id)
        fields, rows = t["fields"], t["rows"]
    with open(a.file, "w", newline="", encoding="utf-8") as f: w = csv.writer(f); w.writerow(fields); w.writerows(rows)
    print("%d rows written to %s" % (len(rows), a.file))


if __name__ == "__main__":
    main()
