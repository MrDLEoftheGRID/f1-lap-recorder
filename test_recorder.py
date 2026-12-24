"""Tests with made-up packets, no game and no network needed:  python test_recorder.py"""
import json, struct, zlib

import lap_recorder
from f1_2026 import CARS, CARTEL, HEADER, LAPDATA, MOTION, SIZES, STATUS
from lap_recorder import FIELDS, Recorder, Store

lap_recorder.log = lambda msg: None


def count(store, table): return store.db.execute("SELECT count(*) FROM " + table).fetchone()[0]


def _hdr(pid, uid=12345, player=0, year=25, t=1.0, fmt=2026, frame=1):
    return HEADER.pack(fmt, year, 1, 0, 1, pid, uid, t, frame, frame, player, 255)


def _lap_packet(uid, lap, last_ms=0, s1=0, s2=0, sector=0, invalid=0, pit=0, cars=24, player=3, t=1.0, dist=0.0, others=(999, 7)):
    body = b""
    for i in range(cars):
        if i == player: f = (last_ms, 0, s1 % 60000, s1 // 60000, s2 % 60000, s2 // 60000, 0, 0, 0, 0, dist, 0.0, 0.0, 1, lap, pit, 0, sector, invalid, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0.0, 0)
        else: f = (others[0], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.0, 0.0, 0.0, 2, others[1], 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0.0, 0)
        body += LAPDATA.pack(*f)
    return _hdr(2, uid, player, t=t) + body + bytes([255, 255])      # + the two time-trial car indexes the real packet ends with


def _tel_packet(uid, speed, player=3, t=1.0, throttle=0.5, cars=24):
    body = b""
    for i in range(cars):
        body += CARTEL.pack(speed if i == player else 100, throttle, 0.1, 0.0, 0, 5, 9000, 1, 50, 0, 400, 400, 400, 400, 90, 91, 92, 93, 100, 100, 100, 100, 95, 23.0, 23.0, 21.0, 21.0, 0, 0, 0, 0)
    return _hdr(6, uid, player, t=t) + body + bytes(3)


def _motion_packet(uid, x, z, player=3, t=1.0, cars=24):
    return _hdr(0, uid, player, t=t) + b"".join(MOTION.pack(x, 0.0, z, 0.0, 0.0, 0.0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.0, 0.0, 0.0) for _ in range(cars))


def _status_packet(uid, fuel, player=3, t=1.0, cars=24):
    return _hdr(7, uid, player, t=t) + b"".join(STATUS.pack(0, 0, 0, 0, 0, fuel, 110.0, 20.0, 12000, 4000, 8, 1, 0, 17, 17, 4, 0, 0.0, 0.0, 2000000.0, 3, 0.0, 0.0, 4000000.0, 1500000.0, 0) for _ in range(cars))


def _damage_packet(uid, wear, player=3, t=1.0, cars=24):
    return _hdr(10, uid, player, t=t) + b"".join(struct.pack("<4f", wear, wear, wear + 1, wear + 1) + bytes(30) for _ in range(cars))


def _tel2_packet(uid, player=3, t=1.0, cars=24):
    return _hdr(16, uid, player, t=t) + b"".join(struct.pack("<BBHBBHBB", 1, 1, 0, 1, 0, 350, 1, 0) for _ in range(cars))


def _session_packet(uid, track=13, session=15, total=5, player=3):
    b = bytearray(SIZES[1] - HEADER.size); b[0] = 2; b[1] = 30; b[2] = 22; b[3] = total; struct.pack_into("<H", b, 4, 5807); b[6] = session; struct.pack_into("<b", b, 7, track)
    return _hdr(1, uid, player) + bytes(b)


def _drive(r, u, lap, start_t, seconds, dist0=0.0, hz=60, speed=200):
    """feeds `seconds` of a lap: lap-data, motion and car-telemetry packets at `hz` per second (status, damage and telemetry 2 once a second)"""
    n = int(seconds * hz)
    for k in range(n):
        t = start_t + k / float(hz); d = dist0 + k * 1.0
        r.feed(_lap_packet(u, lap, 0, t=t, dist=d)); r.feed(_motion_packet(u, 10 + k * 0.1, 20, t=t)); r.feed(_tel_packet(u, speed + (k % 5), t=t))
        if k % hz == 0: r.feed(_status_packet(u, 40.5 - lap, t=t)); r.feed(_damage_packet(u, 5.0 + lap, t=t)); r.feed(_tel2_packet(u, t=t))
    return start_t + n / float(hz)


def run():
    import binascii as _b
    ok = 0
    def check(cond, what):
        nonlocal ok
        print(("PASS  " if cond else "FAIL  ") + what); ok += 1 if cond else 0
        if not cond: raise SystemExit(1)
    def unpack(hexs): return json.loads(zlib.decompress(_b.unhexlify(hexs)).decode("utf-8"))
    r = Recorder("A", "me"); u = 777
    check(r.feed(_session_packet(u)) == [], "a session packet records the track and produces no lap")
    check((r.track, r.session, r.total) == (13, 15, 5), "track 13, session type 15 (Race), 5 laps read from the session packet")
    out = []
    out += r.feed(_lap_packet(u, 1, last_ms=0))                                         # the game starts: lap 1, no last lap yet
    out += r.feed(_lap_packet(u, 1, 0, s1=30123, sector=1))
    out += r.feed(_lap_packet(u, 1, 0, s1=30123, s2=61456, sector=2))
    check(out == [], "no lap is recorded while lap 1 is still being driven")
    done = r.feed(_lap_packet(u, 2, last_ms=92345, s1=30123, s2=61456, sector=0))
    check(len(done) == 1, "crossing the line (lap counter 1 -> 2, last lap 92.345 s) records exactly one lap")
    l = done[0]
    check((l["lap_number"], l["lap_time_ms"], l["s1_ms"], l["s2_ms"], l["s3_ms"]) == (1, 92345, 30123, 61456, 766), "lap 1: 92,345 ms with sectors 30,123 / 61,456 and S3 = the rest (766)")
    check((l["is_valid"], l["pit_lap"], l["circuit_slug"], l["session_name"]) == (1, 0, "japan", "Race"), "valid, not a pit lap, circuit japan (track 13), session Race")
    check((l["car_index"], l["is_player"]) == (3, 1) and "trace_hex" not in l, "level A: the player's car (index 3) only, no trace")
    check(r.feed(_lap_packet(u, 2, last_ms=92345, sector=0)) == [], "the same last-lap time repeated in later packets does not record the lap again")
    r.feed(_lap_packet(u, 2, 92345, s1=29000, sector=1, invalid=1)); r.feed(_lap_packet(u, 2, 92345, s1=29000, s2=60000, sector=2, invalid=1, pit=1))
    d2 = r.feed(_lap_packet(u, 3, last_ms=88000, s1=29000, s2=60000))
    check(len(d2) == 1 and d2[0]["lap_number"] == 2 and d2[0]["is_valid"] == 0 and d2[0]["pit_lap"] == 1, "lap 2 is recorded as invalid and a pit lap (flags seen during that lap)")
    end = r.feed(_lap_packet(u, 3, last_ms=90500, s1=30000, s2=61000, sector=2))
    check(len(end) == 1 and end[0]["lap_number"] == 3, "at the end of a race the lap counter does not move on, and the last lap is still recorded")
    r2 = Recorder("A", "me"); r2.feed(_lap_packet(5, 1, last_ms=111111))
    check(r2.feed(_lap_packet(5, 1, last_ms=111111)) == [], "a stale last-lap time present when the recorder starts is not recorded")
    r3 = Recorder("A", "me"); check(r3.feed(b"not a game packet") == [] and r3.feed(b"") == [], "garbage and empty packets are ignored")
    db = Store(":memory:"); db.save(done + d2); db.save(done)
    check([tuple(x) for x in db.db.execute("SELECT session_uid, lap_number, lap_time_ms, is_valid FROM laps ORDER BY lap_number")] == [("777", 1, 92345, 1), ("777", 2, 88000, 0)] and count(db, "lap_trace") == 0,
          "level A: both laps are in the database, saving one twice adds nothing, and there is no trace")
    # ---- level B: the v2 trace
    rb = Recorder("B", "me"); u = 4242; rb.feed(_session_packet(u)); rb.feed(_lap_packet(u, 1, last_ms=0, t=0.0, dist=0.0))
    t = _drive(rb, u, 1, 0.0, 5.0)
    got = rb.feed(_lap_packet(u, 2, last_ms=95000, s1=30000, s2=60000, t=t))
    check(len(got) == 1 and got[0]["lap_number"] == 1, "level B: the lap is still recorded")
    lap = got[0]
    check(lap.get("trace_hex") and 45 <= lap["trace_samples"] <= 55, "level B: a trace of about 50 samples (5 s at 10 a second) is attached (got %s)" % lap.get("trace_samples"))
    tr = unpack(lap["trace_hex"])
    check(tr["v"] == 2 and tr["fields"] == FIELDS and tr["hz"] == 10 and all(len(x) == len(FIELDS) for x in tr["rows"]), "the v2 trace holds the %d fields at 10 Hz, every row complete" % len(FIELDS))
    F = {n: i for i, n in enumerate(FIELDS)}; row = tr["rows"][10]
    check(200 <= row[F["speed_kph"]] <= 204 and row[F["throttle_pct"]] == 50 and row[F["gear"]] == 5 and row[F["rpm"]] == 9000 and [row[F[k]] for k in ("tyre_rl_c", "tyre_rr_c", "tyre_fl_c", "tyre_fr_c")] == [90, 91, 92, 93],
          "a sample has speed (200-204), throttle 50 %, gear 5, 9000 rpm and the four tyre temperatures")
    check(tr["rows"][5][F["dist_m"]] > tr["rows"][0][F["dist_m"]] and tr["rows"][5][F["x_dm"]] > tr["rows"][0][F["x_dm"]], "lap distance and the map position move forward from sample to sample")
    check((row[F["aero_mode"]], row[F["aero_avail"]], row[F["ot_avail"]], row[F["ot_active"]], row[F["ot_dist_m"]], row[F["reg_2026"]]) == (1, 1, 1, 0, 350, 1),
          "2026 data in the sample: active aero = straight mode and available, overtake available / not active, 350 m to the overtake zone, 2026 regulations flag")
    check(row[F["ers_store_j"]] == 2000000 and row[F["ers_mode"]] == 3 and row[F["fuel_kg"]] == 39.5 and row[F["wear_rl"]] == 6.0 and row[F["wear_fl"]] == 7.0,
          "ERS store 2,000,000 J and deploy mode 3 from the status packet, fuel 39.5 kg, tyre wear 6.0 / 7.0 % from the damage packet")
    check(tr["meta"]["compound"] == 17 and tr["meta"]["compound_c"] == "C4" and tr["meta"]["fuel_kg"] == 39.5 and tr["meta"]["tyre_wear_pct_rl_rr_fl_fr"] == [6.0, 6.0, 7.0, 7.0] and tr["meta"]["damage"]["tyre_wear_fl"] == 7.0,
          "meta: compound 17 = C4, fuel, tyre wear and the full damage record")
    check("raw_hex" not in lap, "level B keeps no raw packets")
    db = Store(":memory:"); db.save([lap]); check(db.trace(1) == tr and count(db, "lap_raw") == 0, "level B: the trace reads back from the database exactly as it was recorded")
    sizeb = len(lap["trace_hex"]) // 2; print("      (a 5 s lap = %d bytes packed; a 90 s lap would be about %d KB)" % (sizeb, sizeb * 18 // 1024))
    # ---- motion ex
    rm = Recorder("B", "me"); u = 4250; rm.feed(_lap_packet(u, 1, last_ms=0, t=0.0, dist=0.0))
    for k in range(61):
        t = k / 60.0; rm.feed(_lap_packet(u, 1, 0, t=t, dist=float(k))); rm.feed(_hdr(13, u, 3, t=t) + struct.pack("<61f", *[float(j) for j in range(61)])); rm.feed(_tel_packet(u, 200, t=t))
    gm = rm.feed(_lap_packet(u, 2, last_ms=95000, t=2.0)); tm = unpack(gm[0]["trace_hex"])
    check(len(tm["mex_rows"]) >= 5 and tm["mex_fields"][0] == "t_ms" and len(tm["mex_rows"][0]) == 62 and tm["mex_rows"][0][1 + tm["mex_fields"].index("wheel_speed_fl") - 1] is not None
          and tm["mex_rows"][0][tm["mex_fields"].index("cog_height")] == 32.0, "Motion Ex: the player's lap carries suspension / wheel / force rows (62 columns, cog_height = float 32 of the packet)")
    # ---- level C: everything for the car
    rc = Recorder("C", "me"); u = 4243; rc.feed(_session_packet(u)); rc.feed(_lap_packet(u, 1, last_ms=0, t=0.0))
    t = _drive(rc, u, 1, 0.0, 2.0); gotc = rc.feed(_lap_packet(u, 2, last_ms=95000, t=t))
    lc = gotc[0]
    check(lc.get("raw_hex") and lc["raw_packets"] > 300, "level C: the raw packets of the car are attached (%s packets)" % lc.get("raw_packets"))
    raw = zlib.decompress(_b.unhexlify(lc["raw_hex"])); pos = 0; ids = {}
    while pos < len(raw):
        pid, tm_, ln = struct.unpack_from("<BfH", raw, pos); pos += 7 + ln; ids[pid] = ids.get(pid, 0) + 1
    check(pos == len(raw) and set(ids) == {0, 2, 6, 7, 10, 16}, "the raw stream reads back cleanly and holds motion, lap data, car telemetry, car status, car damage and car telemetry 2 (%s)" % ids)
    db = Store(":memory:"); db.save([lc]); check(zlib.decompress(db.db.execute("SELECT data FROM lap_raw").fetchone()[0]) == raw, "level C: the raw packets read back from the database unchanged")
    # ---- all cars
    ra = Recorder("B", "all"); u = 4244; ra.feed(_lap_packet(u, 1, last_ms=0, t=0.0, others=(999, 7)))
    got_all = ra.feed(_lap_packet(u, 2, last_ms=95000, t=1.0, others=(88123, 8)))
    check(len(got_all) == 24 and len({g["car_index"] for g in got_all}) == 24 and sum(g["is_player"] for g in got_all) == 1, "cars=all: every car that crossed the line gets its own lap row (24 cars, one of them the player)")
    db = Store(":memory:"); db.save(got_all); check(count(db, "laps") == 24, "the 24 laps are in the database")
    ras = Recorder("B", "me"); ras.feed(_lap_packet(u, 1, last_ms=0, t=0.0, others=(999, 7)))
    check(len(ras.feed(_lap_packet(u, 2, last_ms=95000, t=1.0, others=(88123, 8)))) == 1, "cars=me: only the player's lap is recorded even though other cars finished laps too")
    # ---- sizes: every packet type exactly as long as EA says
    names = _hdr(4, u, 3) + bytes([22]) + b"".join(bytes([0]) + struct.pack("<HHH", 1, 65535, 3) + bytes([0, 44 + i, 0]) + (b"Driver%d" % i).ljust(32, b"\0") + bytes(6) + bytes(12) for i in range(24))
    sizes = [len(_motion_packet(1, 0, 0)), len(_session_packet(1)), len(_lap_packet(1, 1)), 0, len(names), 0, len(_tel_packet(1, 100)), len(_status_packet(1, 10.0)), 0, 0, len(_damage_packet(1, 5.0)), 0, 0, 0, 0, 0, len(_tel2_packet(1))]
    want = [SIZES[i] for i in range(17)]
    check(all(s == w for s, w in zip(sizes, want) if s), "the made-up packets have exactly the sizes EA lists: motion 1325, session 926, lap data 1399, participants 1470, car telemetry 1448, car status 1445, car damage 1133, telemetry 2 269")
    rn = Recorder("B", "all"); rn.feed(names)
    check(rn.names.get(4) == "Driver4", "driver names are read from the participants packet when the game sends it")
    # ---- session-level packets: decoded against offsets worked out by hand from the spec
    rs = Recorder("B", "me"); u = 9001
    b = bytearray(SIZES[1] - 29); b[0] = 3; b[1] = 30; b[2] = 22; b[3] = 58; struct.pack_into("<H", b, 4, 5807); b[6] = 15; struct.pack_into("<b", b, 7, 13); b[8] = 13; struct.pack_into("<H", b, 11, 1800)
    b[18] = 2; struct.pack_into("<f", b, 19, 0.25); b[23] = 3                                            # 2 marshal zones: first at 0.25 with flag 3 (yellow)
    b[126] = 1; struct.pack_into("<BBBbbbbB", b, 127, 15, 10, 3, 28, 2, 20, 1, 40)                          # byte 126 = forecast count (after safety car status + network game); first sample
    b[724] = 1; b[725] = 2; struct.pack_into("<4f", b, 726, 0.1, 0.2, 0.5, 0.6)                             # active aero: status partial, 2 full zones
    b[790] = 1; struct.pack_into("<2f", b, 791, 0.7, 0.8); b[855] = 2; struct.pack_into("<4f", b, 856, 0.1, 0.15, 0.4, 0.45); struct.pack_into("<f", b, 888, 0.25); b[892] = 1; b[893] = 2
    rs.feed(_hdr(1, u, 3) + bytes(b)); sd = rs.sdict
    check((sd["weather"], sd["track_temp_c"], sd["air_temp_c"], sd["total_laps"], sd["track_length_m"], sd["session_type"], sd["track_id"], sd["formula"], sd["session_duration_s"]) == (3, 30, 22, 58, 5807, 15, 13, 13, 1800),
          "session: weather, temperatures, 58 laps, track length 5807 m, race, track 13, formula 13 (F1 26), duration read at the right offsets")
    check(sd["marshal_zones"] == [[0.25, 3], [0.0, 0]] and sd["forecast"][0] == [15, 10, 3, 28, 2, 20, 1, 40], "session: marshal zones and the first weather forecast sample")
    check(sd["active_aero_track_status"] == 1 and sd["active_aero_zones_full"] == [[0.1, 0.2], [0.5, 0.6]] and sd["active_aero_zones_partial"] == [[0.7, 0.8]]
          and sd["drs_zones"] == [[0.1, 0.15], [0.4, 0.45]] and sd["start_reaction_time_s"] == 0.25 and sd["abs_assist"] == 1 and sd["traction_control_assist"] == 2,
          "session: the 2026 active aero zones (full and partial), DRS zones, start reaction time and the new assists")
    # events
    ev = lambda code, det: _hdr(3, u, 3, t=5.0, frame=77) + code + det + bytes(12 - len(det))
    rs.feed(ev(b"FTLP", struct.pack("<Bf", 4, 91.5))); rs.feed(ev(b"COLL", bytes([3, 7, 2]))); rs.feed(ev(b"OVEN", b"")); rs.feed(ev(b"BUTN", struct.pack("<I", 5))); rs.feed(ev(b"PENA", bytes([1, 2, 3, 4, 5, 6, 7])))
    drained = rs.drain(idle=True); evs = [e for e in drained if e.get("kind") == "event"]
    check([e["code"] for e in evs] == ["FTLP", "COLL", "OVEN", "PENA"], "events: fastest lap, collision, overtake-enabled and penalty are kept, the button-press events are not")
    check(json.loads(evs[0]["details"]) == {"car": 4, "lap_time_s": 91.5} and json.loads(evs[1]["details"]) == {"car1": 3, "car2": 7, "severity": 2} and json.loads(evs[3]["details"])["lap"] == 6, "events: the details are decoded (fastest lap car 4 / 91.5 s, collision severity 2, penalty lap 6)")
    # participants / setups / classification / history / tyre sets / time trial / lap positions / lobby
    rs.feed(names); pp = json.loads(zlib.decompress(_b.unhexlify([x for x in rs.drain(idle=True) if x.get("name") == "participants"][0]["hex"])))
    check(pp["num_active"] == 22 and pp["cars"][4]["name"] == "Driver4" and pp["cars"][4]["team_id"] == 3 and pp["cars"][4]["race_number"] == 48 and pp["cars"][4]["platform"] == 0, "participants: name, team and race number per car")
    st = bytearray(b"".join(struct.pack("<BBBBffffBBBBBBBBB4fBf", 11, 5, 50, 55, -3.0, -1.5, 0.1, 0.2, 5, 4, 6, 5, 20, 40, 100, 56, 65, 22.5, 22.5, 20.5, 20.5, 0, 55.0) for _ in range(24))) + struct.pack("<f", 12.0)
    rs.feed(_hdr(5, u, 3) + bytes(st)); sb = json.loads(zlib.decompress(_b.unhexlify([x for x in rs.drain(idle=True) if x.get("name") == "setups"][0]["hex"])))
    check(len(st) + 29 == SIZES[5] and sb["last"]["cars"][0]["front_wing"] == 11 and sb["last"]["cars"][0]["brake_bias"] == 56 and sb["last"]["cars"][0]["fuel_load"] == 55.0 and sb["first"] is not None, "car setups: 1233 bytes, wings, brake bias, fuel load; the first setup of the session is kept as well")
    cl = bytes([2]) + b"".join(struct.pack("<BBBBBBBIdBBB8B8B8B", 1 + i, 58, 3, 25, 1, 3, 2, 91500, 5400.5, 0, 0, 2, 16, 17, 0, 0, 0, 0, 0, 0, 16, 17, 0, 0, 0, 0, 0, 0, 20, 58, 0, 0, 0, 0, 0, 0) for i in range(24))   # actual, visual, end laps
    rs.feed(_hdr(8, u, 3) + cl); out_c = rs.drain(); cc = json.loads(zlib.decompress(_b.unhexlify([x for x in out_c if x.get("name") == "classification"][0]["hex"])))
    check(SIZES[8] == 29 + len(cl) and cc["cars"][0]["position"] == 1 and cc["cars"][0]["points"] == 25 and cc["cars"][0]["best_lap_ms"] == 91500 and cc["cars"][1]["stints"][0] == [16, 16, 20], "final classification: position, points, best lap, tyre stints (written at once, not after a minute)")
    lh = bytes([4, 3, 2, 2, 1, 1, 2]) + b"".join(struct.pack("<IHBHBHBB", 92000 + i, 30000, 0, 31000, 0, 31000 + i, 0, 15) for i in range(3)) + bytes(14 * 97) + struct.pack("<BBB", 20, 16, 16) + struct.pack("<BBB", 255, 17, 17) + bytes(18)
    rs.feed(_hdr(11, u, 3) + lh); hh = json.loads(zlib.decompress(_b.unhexlify([x for x in rs.drain(idle=True) if x.get("name") == "history"][0]["hex"])))["4"]
    check(SIZES[11] == 29 + len(lh) and hh["num_laps"] == 3 and hh["laps"][1] == [92001, 30000, 31000, 31001, 15] and hh["stints"] == [[20, 16, 16], [255, 17, 17]] and hh["best_lap"] == 2, "session history: 1460 bytes, per-lap time / sectors / valid flags and the tyre stints")
    ts = bytes([2]) + b"".join(struct.pack("<BBBBBBBhB", 16 + (i % 3), 16, 30 + i, 1, 0, 20 - i, 25, -150 + i, 1 if i == 3 else 0) for i in range(20)) + bytes([3])
    rs.feed(_hdr(12, u, 3) + ts); tt = json.loads(zlib.decompress(_b.unhexlify([x for x in rs.drain(idle=True) if x.get("name") == "tyresets"][0]["hex"])))["2"]
    check(SIZES[12] == 29 + len(ts) and tt["fitted_idx"] == 3 and tt["sets"][3][8] == 1 and tt["sets"][5][2] == 35, "tyre sets: 231 bytes, wear / laps left / delta per set, which one is fitted")
    tt1 = b"".join(struct.pack("<BHIIIIBBBBBB", 3, 5, 91000 + i, 30000, 31000, 30000 + i, 0, 0, 1, 0, 0, 1) for i in range(3))
    rs.feed(_hdr(14, u, 3) + tt1); tr_ = json.loads(zlib.decompress(_b.unhexlify([x for x in rs.drain(idle=True) if x.get("name") == "timetrial"][0]["hex"])))
    check(SIZES[14] == 29 + len(tt1) and tr_["personal_best"]["lap_ms"] == 91001 and tr_["rival"]["s3_ms"] == 30002 and tr_["session_best"]["valid"] == 1, "time trial: 104 bytes, session best / personal best / rival lap and sectors")
    lp = bytes([2, 0]) + bytes([1 + (i % 24) for i in range(1200)])
    rs.feed(_hdr(15, u, 3) + lp); lpo = json.loads(zlib.decompress(_b.unhexlify([x for x in rs.drain(idle=True) if x.get("name") == "lap_positions"][0]["hex"])))
    check(SIZES[15] == 29 + len(lp) and lpo["positions"][1][:3] == [1, 2, 3] and len(lpo["positions"]) == 2, "lap positions: 1231 bytes, the grid order at the start of each lap")
    lb = bytes([2]) + b"".join(struct.pack("<BHBB32sBBBHB", 0, 3, 7, 3, (b"Player%d" % i).ljust(32, b"\0"), 44, 1, 1, 0, 1) for i in range(24))
    rs.feed(_hdr(9, u, 3) + lb); lo = json.loads(zlib.decompress(_b.unhexlify([x for x in rs.drain(idle=True) if x.get("name") == "lobby"][0]["hex"])))
    check(SIZES[9] == 29 + len(lb) and lo["players"][1]["name"] == "Player1" and lo["players"][0]["ready"] == 1 and lo["players"][0]["platform"] == 3, "lobby info: 1062 bytes, names and ready status")
    mx = _hdr(13, u, 3) + struct.pack("<61f", *[0.5] * 61); check(len(mx) == SIZES[13], "motion ex is 273 bytes")
    # ---- session row and the SQL of every record kind
    rows = [x for x in rs.drain(idle=True)]; rs.sdict = sd; srow = rs._session_row()
    check(srow["track_length_m"] == 5807 and srow["circuit_slug"] == "japan" and srow["session_name"] == "Race" and srow["weather"] == 3, "the session row has the circuit, session type, track length and weather")
    db = Store(":memory:"); db.save(got_all[:4] + [srow, {"kind": "blob", "session_uid": "1", "name": "session", "hex": "ab"}, {"kind": "blob", "session_uid": "4244", "name": "history", "hex": "ac", "flags": {"3": [[1, 7]]}}] + evs)
    db.save([dict(srow, ended=1), {"kind": "blob", "session_uid": "1", "name": "session", "hex": "cd"}] + evs)
    check(db.db.execute("SELECT circuit_slug, ended FROM sessions").fetchall() == [("japan", 1)] and count(db, "session_data") == 2 and count(db, "events") == len(evs), "session rows and data are brought up to date, events are kept once")
    check(db.db.execute("SELECT s1_valid, s2_valid, s3_valid FROM laps WHERE car_index = 3").fetchone() == (1, 1, 0), "the game's valid flags per sector are put on the lap")
    # ---- the last lap of a race: only the session history has its time
    rl = Recorder("B", "me"); u = 4300; rl.feed(_session_packet(u, total=3)); rl.feed(_lap_packet(u, 1, last_ms=0, t=0.0)); rl.feed(_lap_packet(u, 2, last_ms=92000, t=1.0)); rl.feed(_lap_packet(u, 3, last_ms=92001, t=2.0))
    _drive(rl, u, 3, 3.0, 2.0); mine = _hdr(11, u, 3) + bytes([3]) + lh[1:]
    check(rl.feed(mine) == [], "during the race the session history adds no laps")
    last = rl.feed(_hdr(8, u, 3) + cl)
    check([(x["lap_number"], x["lap_time_ms"], x["s3_ms"], x["is_valid"]) for x in last] == [(3, 92002, 31002, 1)] and last[0]["trace_samples"] >= 18, "the last lap has its time, sectors and trace")
    check(rl.feed(mine) == [] and (3, 3) in rl.saved, "after the final classification the last lap is recorded from the session history, once")
    # ---- a new session writes the old one's data first; short and odd packets never crash
    rz = Recorder("B", "me"); rz.feed(_session_packet(1)); rz.feed(_hdr(3, 1, 3) + b"SEND" + bytes(12)); rz.feed(_session_packet(2))
    carried = rz.drain(); check(any(x.get("kind") == "session_row" and x["session_uid"] == "1" and x["ended"] == 1 for x in carried), "the end of a session (SEND) is written at once, flagged ended, and a new session does not lose the old one's data")
    zz = Recorder("B", "me")
    for pid in range(17):
        for n in (0, 5, 30, 200):
            try: zz.feed(_hdr(pid, 3, 3) + bytes(n))
            except Exception as e: check(False, "a packet of type %d with a %d-byte body crashes the reader (%s)" % (pid, n, e))
    check(True, "short or empty packets of every one of the 17 types are survived without an exception")
    old = Recorder("B", "me"); check(old.feed(_hdr(2, 1, 3, fmt=2025) + bytes(1256)) == [] and old.fmt == 2025, "a packet in the 2025 format is ignored (and said so in the log)")
    print("all %d checks passed" % ok)


if __name__ == "__main__":
    run()
