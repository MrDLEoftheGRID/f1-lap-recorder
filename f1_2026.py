"""
Decoders for every packet of the game's UDP format 2026 (EA: "Data Output from F1 25: 2026 Season Pack", v1.2).
All values are little endian and packed.  Each decoder takes the packet body (the bytes after the 29-byte header) and returns plain dicts / lists / numbers,
ready for json.dumps.  The sizes EA lists for each packet are in SIZES; test_recorder.py checks every struct below against them.

Wheel arrays are always in the order RL, RR, FL, FR.
"""
import struct

HEADER = struct.Struct("<HBBBBBQfIIBB")                         # 29 bytes
CARS = 24

# ---- per-car structs of the high-rate packets
MOTION = struct.Struct("<6f6h3h3f")                             # 54: position xyz, velocity xyz, forward/right dir (int16/32767), g-forces (int16/1000), yaw pitch roll
LAPDATA = struct.Struct("<IIHBHBHBHBfffBBBBBBBBBBBBBBBHHBfB")   # 57
CARTEL = struct.Struct("<HfffBbHBBH4H4B4BB4f4B")                # 59
STATUS = struct.Struct("<BBBBBfffHHBBHBBBbfffBffffB")           # 59
DAMAGE = struct.Struct("<4f" + "B" * 30)                        # 46
TEL2 = struct.Struct("<BBHBBHBB")                               # 10
PART = struct.Struct("<BHHHBBB32sBBHBB12B")                     # 60
SETUP = struct.Struct("<BBBBffffBBBBBBBBB4fBf")                 # 50
CLASS = struct.Struct("<BBBBBBBIdBBB8B8B8B")                    # 46
LOBBY = struct.Struct("<BHBB32sBBBHB")                          # 43
LAPHIST = struct.Struct("<IHBHBHBB")                            # 14
STINT = struct.Struct("<BBB")                                   # 3
TYRESET = struct.Struct("<BBBBBBBhB")                           # 10
TTSET = struct.Struct("<BHIIIIBBBBBB")                          # 25
MEX = struct.Struct("<61f")                                     # Motion Ex: 61 floats

# bytes of each packet (header included) as EA lists them
SIZES = {0: 1325, 1: 926, 2: 1399, 3: 45, 4: 1470, 5: 1233, 6: 1448, 7: 1445, 8: 1134, 9: 1062, 10: 1133, 11: 1460, 12: 231, 13: 273, 14: 104, 15: 1231, 16: 269}
NAMES = {0: "motion", 1: "session", 2: "lap data", 3: "event", 4: "participants", 5: "car setups", 6: "car telemetry", 7: "car status", 8: "final classification",
         9: "lobby info", 10: "car damage", 11: "session history", 12: "tyre sets", 13: "motion ex", 14: "time trial", 15: "lap positions", 16: "car telemetry 2"}

MEX_FIELDS = (["susp_pos_" + w for w in ("rl", "rr", "fl", "fr")] + ["susp_vel_" + w for w in ("rl", "rr", "fl", "fr")] + ["susp_acc_" + w for w in ("rl", "rr", "fl", "fr")]
              + ["wheel_speed_" + w for w in ("rl", "rr", "fl", "fr")] + ["slip_ratio_" + w for w in ("rl", "rr", "fl", "fr")] + ["slip_angle_" + w for w in ("rl", "rr", "fl", "fr")]
              + ["lat_force_" + w for w in ("rl", "rr", "fl", "fr")] + ["long_force_" + w for w in ("rl", "rr", "fl", "fr")]
              + ["cog_height", "local_vel_x", "local_vel_y", "local_vel_z", "ang_vel_x", "ang_vel_y", "ang_vel_z", "ang_acc_x", "ang_acc_y", "ang_acc_z", "front_wheels_angle"]
              + ["vert_force_" + w for w in ("rl", "rr", "fl", "fr")] + ["front_aero_height", "rear_aero_height", "front_roll", "rear_roll", "chassis_yaw", "chassis_pitch"]
              + ["camber_" + w for w in ("rl", "rr", "fl", "fr")] + ["camber_gain_" + w for w in ("rl", "rr", "fl", "fr")])
assert HEADER.size == 29 and LAPDATA.size == 57 and MOTION.size == 54 and CARTEL.size == 59 and STATUS.size == 59 and DAMAGE.size == 46 and TEL2.size == 10
assert PART.size == 60 and SETUP.size == 50 and CLASS.size == 46 and LOBBY.size == 43 and LAPHIST.size == 14 and TYRESET.size == 10 and TTSET.size == 25 and MEX.size == 244
assert len(MEX_FIELDS) == 61


def _name(raw):
    return raw.split(b"\0")[0].decode("utf-8", "ignore").strip()[:40]


class _R:
    """Sequential reader over a packet body."""
    def __init__(self, b, p=0): self.b = b; self.p = p
    def u8(self): v = self.b[self.p]; self.p += 1; return v
    def i8(self): v = struct.unpack_from("<b", self.b, self.p)[0]; self.p += 1; return v
    def u16(self): v = struct.unpack_from("<H", self.b, self.p)[0]; self.p += 2; return v
    def u32(self): v = struct.unpack_from("<I", self.b, self.p)[0]; self.p += 4; return v
    def f32(self): v = struct.unpack_from("<f", self.b, self.p)[0]; self.p += 4; return round(v, 4)
    def u8s(self, n): v = list(self.b[self.p:self.p + n]); self.p += n; return v


def lap_ms(minutes, ms): return minutes * 60000 + ms


# ------------------------------------------------------------------------------------------------ one packet each
def decode_session(body):
    r = _R(body); d = {}
    for k in ("weather",): d[k] = r.u8()
    d["track_temp_c"] = r.i8(); d["air_temp_c"] = r.i8(); d["total_laps"] = r.u8(); d["track_length_m"] = r.u16(); d["session_type"] = r.u8(); d["track_id"] = r.i8()
    d["formula"] = r.u8(); d["session_time_left_s"] = r.u16(); d["session_duration_s"] = r.u16(); d["pit_speed_limit"] = r.u8(); d["game_paused"] = r.u8(); d["is_spectating"] = r.u8()
    d["spectator_car"] = r.u8(); d["sli_pro"] = r.u8()
    n = r.u8(); z = [[r.f32(), r.i8()] for _ in range(21)]; d["marshal_zones"] = z[:n]               # [start fraction, flag]
    d["safety_car_status"] = r.u8(); d["network_game"] = r.u8()
    n = r.u8(); fc = []
    for _ in range(64): fc.append([r.u8(), r.u8(), r.u8(), r.i8(), r.i8(), r.i8(), r.i8(), r.u8()])
    d["forecast_fields"] = ["session_type", "time_offset_min", "weather", "track_temp_c", "track_temp_change", "air_temp_c", "air_temp_change", "rain_pct"]; d["forecast"] = fc[:n]
    d["forecast_accuracy"] = r.u8(); d["ai_difficulty"] = r.u8(); d["season_link"] = r.u32(); d["weekend_link"] = r.u32(); d["session_link"] = r.u32()
    for k in ("pit_window_ideal_lap", "pit_window_latest_lap", "pit_rejoin_position", "steering_assist", "braking_assist", "gearbox_assist", "pit_assist", "pit_release_assist",
              "ers_assist", "drs_assist", "dynamic_racing_line", "dynamic_racing_line_type", "game_mode", "rule_set"): d[k] = r.u8()
    d["time_of_day_min"] = r.u32()
    for k in ("session_length", "speed_units_lead", "temp_units_lead", "speed_units_secondary", "temp_units_secondary", "num_safety_cars", "num_virtual_safety_cars", "num_red_flags",
              "equal_car_performance", "recovery_mode", "flashback_limit", "surface_type", "low_fuel_mode", "race_starts", "tyre_temperature", "pit_lane_tyre_sim", "car_damage",
              "car_damage_rate", "collisions", "collisions_off_first_lap_only", "mp_unsafe_pit_release", "mp_off_for_griefing", "corner_cutting", "parc_ferme", "pit_stop_experience",
              "safety_car", "safety_car_experience", "formation_lap", "formation_lap_experience", "red_flags", "affects_licence_solo", "affects_licence_mp"): d[k] = r.u8()
    n = r.u8(); w = r.u8s(12); d["weekend_structure"] = w[:n]
    d["sector2_start_m"] = r.f32(); d["sector3_start_m"] = r.f32()
    d["active_aero_track_status"] = r.u8()
    n = r.u8(); z = [[r.f32(), r.f32()] for _ in range(8)]; d["active_aero_zones_full"] = z[:n]      # [start, end] as fractions of the lap
    n = r.u8(); z = [[r.f32(), r.f32()] for _ in range(8)]; d["active_aero_zones_partial"] = z[:n]
    n = r.u8(); z = [[r.f32(), r.f32()] for _ in range(4)]; d["drs_zones"] = z[:n]
    d["start_reaction_time_s"] = r.f32(); d["abs_assist"] = r.u8(); d["traction_control_assist"] = r.u8(); d["racing_line_hivis"] = r.u8(); d["racing_line_colourblind"] = r.u8()
    d["recurring_rewind_prompt"] = r.u8()
    return d


def decode_event(body):
    """-> (code, details dict). The 4 code bytes come first, then a union interpreted by code."""
    code = body[:4].decode("ascii", "ignore"); b = body[4:]
    def u(fmt, names):
        try: return dict(zip(names, struct.unpack_from("<" + fmt, b)))
        except struct.error: return {}
    table = {"FTLP": ("Bf", ("car", "lap_time_s")), "RTMT": ("BB", ("car", "reason")), "DRSD": ("B", ("reason",)), "TMPT": ("B", ("car",)), "RCWN": ("B", ("car",)),
             "PENA": ("BBBBBBB", ("penalty_type", "infringement_type", "car", "other_car", "time_s", "lap", "places_gained")),
             "SPTP": ("BfBBBf", ("car", "speed_kph", "overall_fastest", "driver_fastest", "fastest_car", "fastest_speed_kph")), "STLG": ("B", ("lights",)), "DTSV": ("B", ("car",)),
             "SGSV": ("Bf", ("car", "stop_time_s")), "FLBK": ("If", ("frame", "session_time_s")), "BUTN": ("I", ("buttons",)), "OVTK": ("BB", ("overtaking_car", "overtaken_car")),
             "SCAR": ("BB", ("type", "event")), "COLL": ("BBB", ("car1", "car2", "severity")), "PMEN": ("B", ("reason",))}
    fmt = table.get(code)
    out = u(*fmt) if fmt else {}
    for k, v in out.items():
        if isinstance(v, float): out[k] = round(v, 4)
    return code, out


def decode_participants(body):
    n = body[0]; cars = []
    for i in range(CARS):
        if len(body) < 1 + PART.size * (i + 1): break
        f = PART.unpack_from(body, 1 + PART.size * i)
        cars.append({"car": i, "ai": f[0], "driver_id": f[1], "network_id": f[2], "team_id": f[3], "my_team": f[4], "race_number": f[5], "nationality": f[6], "name": _name(f[7]),
                     "your_telemetry": f[8], "show_online_names": f[9], "tech_level": f[10], "platform": f[11], "colours": [list(f[13 + 3 * k:16 + 3 * k]) for k in range(min(f[12], 4))]})
    return {"num_active": n, "cars": cars}


def decode_setups(body):
    cars = []; names = ("front_wing", "rear_wing", "on_throttle", "off_throttle", "front_camber", "rear_camber", "front_toe", "rear_toe", "front_susp", "rear_susp", "front_arb", "rear_arb",
                        "front_height", "rear_height", "brake_pressure", "brake_bias", "engine_braking", "psi_rl", "psi_rr", "psi_fl", "psi_fr", "ballast", "fuel_load")
    for i in range(CARS):
        if len(body) < SETUP.size * (i + 1): break
        f = SETUP.unpack_from(body, SETUP.size * i)
        cars.append(dict(zip(names, (round(v, 4) if isinstance(v, float) else v for v in f))))
    nxt = struct.unpack_from("<f", body, SETUP.size * CARS)[0] if len(body) >= SETUP.size * CARS + 4 else None
    return {"cars": cars, "next_front_wing": None if nxt is None else round(nxt, 3)}


def decode_classification(body):
    n = body[0]; out = []
    for i in range(min(n, CARS)):
        f = CLASS.unpack_from(body, 1 + CLASS.size * i)
        out.append({"car": i, "position": f[0], "num_laps": f[1], "grid": f[2], "points": f[3], "pit_stops": f[4], "result_status": f[5], "result_reason": f[6], "best_lap_ms": f[7],
                    "total_race_time_s": round(f[8], 3), "penalties_s": f[9], "num_penalties": f[10], "stints": [[f[12 + j], f[20 + j], f[28 + j]] for j in range(min(f[11], 8))]})
    return {"num_cars": n, "cars": out, "stint_fields": ["actual_compound", "visual_compound", "end_lap"]}


def decode_lobby(body):
    n = body[0]; out = []
    for i in range(min(n, CARS)):
        f = LOBBY.unpack_from(body, 1 + LOBBY.size * i)
        out.append({"slot": i, "ai": f[0], "team_id": f[1], "nationality": f[2], "platform": f[3], "name": _name(f[4]), "car_number": f[5], "your_telemetry": f[6],
                    "show_online_names": f[7], "tech_level": f[8], "ready": f[9]})
    return {"num_players": n, "players": out}


def decode_history(body):
    car, nl, ns, b_lap, b1, b2, b3 = body[:7]; laps = []
    for i in range(min(nl, 100)):
        f = LAPHIST.unpack_from(body, 7 + LAPHIST.size * i)
        laps.append([f[0], lap_ms(f[2], f[1]), lap_ms(f[4], f[3]), lap_ms(f[6], f[5]), f[7]])           # lap ms, s1, s2, s3, valid flags (1 lap, 2 s1, 4 s2, 8 s3)
    st = [list(STINT.unpack_from(body, 7 + LAPHIST.size * 100 + 3 * i)) for i in range(min(ns, 8))]   # end lap (255 = current), actual, visual
    return {"car": car, "num_laps": nl, "best_lap": b_lap, "best_s1_lap": b1, "best_s2_lap": b2, "best_s3_lap": b3,
            "lap_fields": ["lap_ms", "s1_ms", "s2_ms", "s3_ms", "valid_flags"], "laps": laps, "stint_fields": ["end_lap", "actual_compound", "visual_compound"], "stints": st}


def decode_tyresets(body):
    car = body[0]
    sets = [list(TYRESET.unpack_from(body, 1 + TYRESET.size * i)) for i in range(20)]
    return {"car": car, "fitted_idx": body[1 + TYRESET.size * 20], "fields": ["actual", "visual", "wear_pct", "available", "recommended_session", "life_span", "usable_life", "lap_delta_ms", "fitted"], "sets": sets}


def decode_timetrial(body):
    def one(i):
        f = TTSET.unpack_from(body, TTSET.size * i)
        return dict(zip(("car", "team_id", "lap_ms", "s1_ms", "s2_ms", "s3_ms", "traction_control", "gearbox_assist", "abs", "equal_car_performance", "custom_setup", "valid"), f))
    return {"session_best": one(0), "personal_best": one(1), "rival": one(2)}


def decode_lappositions(body):
    n, start = body[0], body[1]
    rows = [list(body[2 + 24 * i: 2 + 24 * (i + 1)]) for i in range(min(n, 50))]
    return {"num_laps": n, "lap_start": start, "positions": rows}                                       # positions[i][car] = place at the start of lap lap_start+i (0 = no record)


def decode_motion_ex(body):
    return [round(v, 4) for v in MEX.unpack_from(body, 0)]


DAMAGE_NAMES = (["tyre_wear_" + w for w in ("rl", "rr", "fl", "fr")] + ["tyre_dmg_" + w for w in ("rl", "rr", "fl", "fr")] + ["brake_dmg_" + w for w in ("rl", "rr", "fl", "fr")]
                + ["tyre_blister_" + w for w in ("rl", "rr", "fl", "fr")]
                + ["wing_fl", "wing_fr", "wing_rear", "floor", "diffuser", "sidepod", "drs_fault", "ers_fault", "gearbox", "engine", "mguh_wear", "es_wear", "ce_wear", "ice_wear",
                   "mguk_wear", "tc_wear", "engine_blown", "engine_seized"])
assert len(DAMAGE_NAMES) == 34 and DAMAGE.size == 46


def decode_damage(t):
    """one CarDamageData tuple (DAMAGE.unpack) -> dict"""
    return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in zip(DAMAGE_NAMES, t)}
